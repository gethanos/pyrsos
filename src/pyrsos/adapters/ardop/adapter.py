# SPDX-License-Identifier: AGPL-3.0-or-later
"""A modem adapter over ARDOP frames, for the tests (decision 0121; spec 3.5, 3.6).

A job's frame becomes the data of one ARDOP burst, and every burst heard becomes a
frame or a failure. ARDOP's connections and its program are not used, only the modem
in them. The library it uses has no PTT, sound device or host interface.

Everything runs on one thread, in calls from its owner and its device. While it
transmits it is deaf: the modem hears silence, which keeps its time.

There is one mode, so there is no rate control. ARDOP estimates no signal-to-noise
ratio for a data frame, so none is reported.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from pyrsos.adapters.ardop import profile
from pyrsos.adapters.ardop.modem import (
    SAMPLE_BYTES,
    SAMPLE_RATE,
    ArdopError,
    ArdopModem,
    Received,
)
from pyrsos.adapters.sound import AudioDevice, NoSound, SoundAdapter
from pyrsos.link_api import (
    AdapterCapabilities,
    Clock,
    ErrorCategory,
    Health,
    HealthEvent,
    LinkFrame,
    Metrics,
    ModemAdapter,
    ProfileRef,
    RxFailure,
    RxFrame,
    TimingDecl,
    TxJob,
)

MAX_QUEUE = 8
# A frame is complete at most this long after the last sound of its burst: the modem
# works on 100 ms of sound at a time. 102 ms was the most measured.
DECODING_MS = 150
# How long the modem has to listen before its silence means a clear channel: it
# reports a signal within 560 ms where there is no fading.
LISTEN_MS = 600
_PER_MS = SAMPLE_RATE // 1_000


class ArdopAdapter(SoundAdapter):
    """A ``ModemAdapter`` over the ARDOP modem."""

    def __init__(
        self,
        clock: Clock,
        device: AudioDevice,
        defer: Callable[[Callable[[], None]], None],
        *,
        modem: Callable[[], ArdopModem] = ArdopModem,
    ) -> None:
        """``defer`` runs a call soon, after the present one has returned: the event
        loop's ``call_soon``, or the simulator's queue."""
        self.link_of: Callable[[bytes], LinkFrame | None] | None = None  # for rate control: unused
        self.playing_mode = profile.MODE
        capabilities = AdapterCapabilities(
            api_version=1,
            profiles=(profile.PROFILE,),
            mtu=profile.MTU,
            discovery_max=profile.DISCOVERY_MAX,
            modes=(profile.MODE,),
            robust_mode=profile.MODE,
            link_arq="none",
            soft_combining=False,
            max_queue=MAX_QUEUE,
            timing=TimingDecl(
                tx_event="waveform_end",
                rx_event="frame_decoded",
                tx_uncertainty_ms=device.uncertainty_ms,
                rx_uncertainty_ms=DECODING_MS + device.uncertainty_ms,
                measured=device.measured,
            ),
            frames_per_burst=1,
            ack_initial_ms=profile.ACK_INITIAL_MS,
            robust_burst_ms=profile.PTT_ON_MS + profile.BURST_MS,
        )
        super().__init__(clock, device, defer, capabilities, profile.PTT_ON_MS * _PER_MS)
        self._load = modem
        self._modem: ArdopModem | None = None  # loaded once, and kept
        self._listened_ms = 0  # since the last own transmission
        self._ok = self._failed = 0

    # ------------------------------------------------------------ the contract

    async def open(self, profile_ref: ProfileRef) -> AdapterCapabilities:
        """READY or BUSY follows with the first channel assessment, once the device
        has given enough sound for one."""
        if profile_ref not in self.capabilities.profiles:
            self._emit(HealthEvent(Health.FAILED, ErrorCategory.CONFIG))
            return self.capabilities
        self._is_open = False
        try:
            if self._modem is None:
                self._modem = self._load()
            else:
                self._modem.reset()
        except ArdopError:
            self._emit(HealthEvent(Health.FAILED, ErrorCategory.MODEM))
            return self.capabilities
        self._busy, self._listened_ms = None, 0
        self._is_open, self._closed = True, False
        return self.capabilities

    def fits(self, job: TxJob) -> bool:
        return len(job.frames) == 1 and 1 <= len(job.frames[0]) <= profile.MTU

    # ------------------------------------------------------------ transmitting

    def permit(self, modes: frozenset[int]) -> None:
        """The robust mode always is permitted, and there is no other."""

    def airtime_ms(self, job: TxJob) -> int:
        """How long the job keeps the radio transmitting."""
        return profile.PTT_ON_MS + profile.BURST_MS

    def estimated_ms(self, job: TxJob) -> int:
        return self.airtime_ms(job)  # it has one mode, so nothing is reserved

    def audio_hz(self, job: TxJob) -> tuple[int, int]:
        """The band the job occupies above the dial."""
        return profile.AUDIO_HZ

    def _sound(self, job: TxJob) -> bytes:
        if self._modem is None or not self.fits(job):
            raise NoSound(ErrorCategory.CONFIG)
        try:
            return self._modem.modulate(job.frames[0])
        except ArdopError:
            raise NoSound(ErrorCategory.MODEM) from None

    # --------------------------------------------------------------- receiving

    def heard(self, audio: bytes, at_ms: int) -> None:
        """The next piece of sound, without gaps; ``at_ms`` is the clock's time of its
        last sample."""
        if self._modem is None or not self._is_open:
            return
        if self._playing is not None:
            audio, self._listened_ms = bytes(len(audio)), 0
        else:
            self._listened_ms += len(audio) // SAMPLE_BYTES // _PER_MS
        for burst in self._modem.receive(audio):
            self._burst(burst, at_ms)
        if self._playing is None:
            self._assess(at_ms)

    def missed(self, samples: int, at_ms: int) -> None:
        """The modem gets silence, which keeps its time."""
        if self._modem is not None and self._is_open:
            for burst in self._modem.receive(bytes(samples * SAMPLE_BYTES)):
                self._burst(burst, at_ms)

    def _burst(self, burst: Received, at_ms: int) -> None:
        if burst.payload is None:
            self._failed += 1
            self._emit(RxFailure(profile.MODE, at_ms))
        else:
            self._ok += 1
            self._emit(RxFrame(burst.payload, profile.MODE, at_ms, None))
            self._delivered.append((at_ms, len(burst.payload)))
        self._emit(
            Metrics(
                at_ms,
                decode_ok=self._ok,
                decode_fail=self._failed,
                mode=profile.MODE,
                goodput_bps=self._goodput(at_ms),
                bandwidth_hz=profile.BANDWIDTH_HZ,
            )
        )

    def _assess(self, at_ms: int) -> None:
        """Busy while the modem's detector says so or a frame is being received. The
        station's own transmission is busy too, until the modem has listened."""
        if self._modem is None:
            return
        if self._modem.busy or self._modem.in_burst:
            self._report(True, at_ms)
        elif self._listened_ms >= LISTEN_MS:
            self._report(False, at_ms)

    def retuned(self) -> None:
        """The radio is on another frequency: the modem starts afresh, and READY or BUSY
        follows once it has listened there."""
        if self._modem is not None and self._is_open:
            self._modem.reset()
            self._busy, self._listened_ms = None, 0


if TYPE_CHECKING:

    def _conforms(adapter: ArdopAdapter) -> ModemAdapter:
        return adapter  # mypy proves the adapter implements Guide 6.4
