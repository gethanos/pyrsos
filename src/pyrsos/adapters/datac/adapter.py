# SPDX-License-Identifier: AGPL-3.0-or-later
"""The modem adapter of the Pyrsos-DATAC profile (Guide 6.4; T7.4; decision 0113).

Between the transport and an ``AudioDevice``: a job's frames become one block and
its sound, and the sound that arrives becomes frames. It listens in every mode of
the profile at once, tells whether the channel is busy, and never keys the radio:
the transmit controller has done that before a job is submitted, so a job is
played at once and reports no PTT event.

Everything runs on one thread, in calls from its owner and its device. While it
transmits it is deaf: what the device hears then is replaced with silence, which
keeps the receivers' time.

The mode of data frames is the rate control's choice for their session
(``rate.py``; decision 0116). It needs ``link_of``, with which the station says
what a frame is; without it data goes in ``data_mode``. The frames of one job
share a burst, and rate items join a robust one where there is room. A robust burst
goes in the shortest mode that holds it (decision 0136).

Where the channel permits only a narrow signal everything goes in the narrow modes,
which every station hears as well (decision 0137).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import TYPE_CHECKING

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.block import (
    BlockError,
    Item,
    Joiner,
    Part,
    RateItem,
    decode_block,
    encode_block,
    item_size,
    parts_of,
    room,
)
from pyrsos.adapters.datac.busy import BusyDetector
from pyrsos.adapters.datac.codec2 import (
    SAMPLE_BYTES,
    SAMPLE_RATE,
    Codec2,
    Codec2Error,
    DatacModem,
    Received,
    silence,
)
from pyrsos.adapters.datac.frontend import DELAY, FrontEnd
from pyrsos.adapters.datac.rate import RateControl
from pyrsos.adapters.datac.receiver import ModeReceiver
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
FRAMES_PER_BURST = 4  # of the longest frames, in the faster mode
# A block is complete this long after the last sound of its burst (decision 0113).
DECODING_MS = 200
SNR_TO_2500_HZ_DB = 10 * math.log10(3_000 / 2_500)  # the modem estimates in 3 kHz
RATE_ITEM_SIZE = 9  # bytes of a block
_PER_MS = SAMPLE_RATE // 1_000


class DatacAdapter(SoundAdapter):
    """A ``ModemAdapter`` over the codec2 library's data modes."""

    def __init__(
        self,
        clock: Clock,
        device: AudioDevice,
        defer: Callable[[Callable[[], None]], None],
        *,
        library: Callable[[], Codec2] = Codec2,
        data_mode: int = profile.ROBUST_MODE,
        link_of: Callable[[bytes], LinkFrame | None] | None = None,
    ) -> None:
        """``defer`` runs a call soon, after the present one has returned: the event
        loop's ``call_soon``, or the simulator's queue."""
        self.data_mode = data_mode
        self.link_of = link_of
        self.rate = RateControl()
        self.narrow = False  # the channel permits only the narrow modes
        capabilities = AdapterCapabilities(
            api_version=1,
            profiles=(profile.PROFILE,),
            mtu=profile.MTU,
            discovery_max=profile.DISCOVERY_MAX,
            modes=tuple(profile.MODES),
            robust_mode=profile.ROBUST_MODE,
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
            frames_per_burst=FRAMES_PER_BURST,
            ack_initial_ms=profile.ACK_INITIAL_MS,
            robust_burst_ms=profile.PTT_ON_MS + profile.MODES[profile.ROBUST_MODE].burst_ms,
        )
        super().__init__(clock, device, defer, capabilities, profile.PTT_ON_MS * _PER_MS)
        self._library = library
        self._modulators: dict[int, DatacModem] = {}
        self._receivers: dict[int, ModeReceiver] = {}
        self._fronts: dict[int, FrontEnd] = {}  # by bandwidth, before the receivers
        self._detector = BusyDetector()
        self._heard = 0  # samples given to the receivers
        self._deaf = False  # the last sound came while transmitting
        self._playing_data: tuple[int, list[LinkFrame]] = (0, [])  # its mode and data frames
        self._reserved: tuple[TxJob, int] | None = None  # the job last asked about, its mode
        self._joiner = Joiner()
        self._overlap = False  # bursts overlapped since the channel was last clear of them
        self._ok = self._failed = 0

    # ------------------------------------------------------------ the contract

    async def open(self, profile_ref: ProfileRef) -> AdapterCapabilities:
        """READY or BUSY follows with the first channel assessment, once the device
        has given enough sound for one."""
        if profile_ref not in self.capabilities.profiles:
            self._emit(HealthEvent(Health.FAILED, ErrorCategory.CONFIG))
            return self.capabilities
        self._is_open = False
        self._release()
        try:
            library = self._library()
            for mode, m in profile.MODES.items():
                self._modulators[mode] = library.modem(m.waveform)
                self._receivers[mode] = ModeReceiver(library, m.waveform)
        except Codec2Error:
            self._release()
            self._emit(HealthEvent(Health.FAILED, ErrorCategory.MODEM))
            return self.capabilities
        self._fronts = _fronts()
        self._detector = BusyDetector(self.narrow)
        self._busy, self._heard, self._deaf = None, 0, False
        self._is_open, self._closed = True, False
        return self.capabilities

    def fits(self, job: TxJob) -> bool:
        """In the narrow modes a frame that no block holds travels alone, in parts."""
        if self.narrow:
            return _fits(profile.NARROW_MODE, job.frames) or _in_parts(job.frames)
        return _fits(self._mode(job), job.frames)

    # ------------------------------------------------------------ transmitting

    @property
    def playing_mode(self) -> int:
        """The mode of the burst on the device, or of the last one."""
        return self._playing_data[0]

    @property
    def block_max(self) -> int:
        """The longest frame that goes in one block of the robust mode in use."""
        mode = profile.NARROW_MODE if self.narrow else profile.ROBUST_MODE
        return min(profile.MTU, room(mode) - 1)

    def permit(self, modes: frozenset[int]) -> None:
        """The modes the channel profile in use permits, by their occupied bandwidth.
        Without the robust mode the narrow ones take over, and the capabilities change
        with it: the owner tells the station."""
        self.rate.permit(modes)
        self.narrow = self._detector.narrow = profile.ROBUST_MODE not in modes
        longest = profile.NARROW_MODE if self.narrow else profile.ROBUST_MODE
        self.capabilities = replace(
            self.capabilities,
            robust_burst_ms=profile.PTT_ON_MS + profile.MODES[longest].burst_ms,
            fragment_max=profile.NARROW_FRAGMENT if self.narrow else None,
        )

    def airtime_ms(self, job: TxJob) -> int:
        """How long the job keeps the radio transmitting, in the mode it would go in
        now. If this job is played next it does go in that mode, whatever is heard
        meanwhile: the watchdog ends the transmission after the time reserved for it."""
        mode = self._burst_mode(job)
        self._reserved = job, mode
        return _on_air_ms(mode, job)

    def estimated_ms(self, job: TxJob) -> int:
        """The same for a job that is only asked about: nothing is reserved for it."""
        return _on_air_ms(self._burst_mode(job), job)

    def audio_hz(self, job: TxJob) -> tuple[int, int]:
        """The band the job occupies above the dial, in the mode it would go in now."""
        return profile.MODES[self._burst_mode(job)].audio_hz

    def _links(self, frames: Iterable[Item]) -> list[LinkFrame]:
        """The frames of this station's sessions. One whose link was lost starts from
        the robust mode again, whatever its frame is."""
        if self.link_of is None:
            return []
        links = [link for f in frames if isinstance(f, bytes) and (link := self.link_of(f))]
        for link in links:
            if link.restart:
                self.rate.restart(link.session_id)
        return links

    def _mode(self, job: TxJob) -> int:
        """The mode of the ladder the job goes in."""
        if job.robust:
            return profile.ROBUST_MODE
        if self.link_of is None:
            return self.data_mode
        # Data of several sessions shares a burst only in a mode all of them have.
        links = self._links(job.frames)
        if len(links) < len(job.frames):
            return profile.ROBUST_MODE
        mode = min(self.rate.mode(link.session_id) for link in links)
        if mode != profile.ROBUST_MODE and _fits(profile.ROBUST_MODE, job.frames):
            return profile.ROBUST_MODE  # shorter and more robust (profile section 4)
        return mode

    def _sound(self, job: TxJob) -> bytes:
        reserved, self._reserved = self._reserved, None
        same = reserved is not None and reserved[0] is job
        mode = reserved[1] if reserved is not None and same else self._burst_mode(job)
        links = self._links(job.frames)
        items: tuple[Item, ...] = job.frames
        if mode in profile.ROBUST_BURSTS:  # there is no choice of a mode in the narrow ones
            for session_id in self._speaks_for(job.frames, links, mode):
                items += self.rate.take_items(session_id)
        blocks = [items]
        if _bursts(mode, job.frames) > 1:
            blocks = [(part,) for part in parts_of(job.frames[0])]
        try:
            sound = [self._modulators[mode].modulate(encode_block(mode, b)) for b in blocks]
        except BlockError:
            raise NoSound(ErrorCategory.CONFIG) from None
        self._playing_data = (mode, [link for link in links if link.data])
        return b"".join(sound)

    def _speaks_for(
        self, frames: tuple[bytes, ...], links: list[LinkFrame], mode: int
    ) -> list[int]:
        """The sessions of these frames, as far as a block of ``mode`` has room for the rate
        items due to their peers. One with nothing due is among them, since a request
        without an answer is given up as its next block goes out."""
        free = room(mode) - sum(map(item_size, frames))
        sessions = []
        for session_id in dict.fromkeys(link.session_id for link in links):
            free -= RATE_ITEM_SIZE * self.rate.due(session_id)
            if free < 0:
                break
            sessions.append(session_id)
        return sessions

    def _burst_mode(self, job: TxJob) -> int:
        """The mode the job's burst goes in, with the rate items that go with it: for the
        robust mode the shortest burst that holds them."""
        if self.narrow:
            fitting = (m for m in profile.NARROW_BURSTS if _fits(m, job.frames))
            return next(fitting, profile.NARROW_MODE)
        mode = self._mode(job)
        if mode != profile.ROBUST_MODE:
            return mode
        said = self._speaks_for(job.frames, self._links(job.frames), mode)
        size = sum(map(item_size, job.frames)) + RATE_ITEM_SIZE * sum(map(self.rate.due, said))
        return next((m for m in profile.ROBUST_BURSTS if size <= room(m)), mode)

    def _sent(self) -> None:
        mode, data = self._playing_data
        for session_id in {link.session_id for link in data}:
            polls = any(link.polls for link in data if link.session_id == session_id)
            self.rate.sent(session_id, _ladder(mode), polls)

    # --------------------------------------------------------------- receiving

    def heard(self, audio: bytes, at_ms: int) -> None:
        """The next piece of sound, without gaps; ``at_ms`` is the clock's time of its
        last sample."""
        if not self._is_open:
            return
        if self._playing is not None:
            audio, self._deaf = silence(len(audio) // SAMPLE_BYTES), True
        elif self._deaf:
            self._deaf = False
            self._detector.resume()
        self._receive(audio, at_ms)
        if not self._deaf:
            self._detector.hear(audio)
            if self._detector.settled:
                self._assess(at_ms)

    def _receive(self, audio: bytes, at_ms: int) -> None:
        self._heard += len(audio) // SAMPLE_BYTES
        ended = []
        self._note_overlap()
        sound = {width: front.hear(audio) for width, front in self._fronts.items()}
        for mode, receiver in self._receivers.items():
            piece = sound[profile.MODES[mode].waveform.bandwidth_hz]
            ended += [(r.end_sample, mode, r) for r in receiver.receive(piece)]
        self._note_overlap(clears=not ended)
        for end, mode, burst in sorted(ended, key=lambda e: e[:2]):
            self._burst(mode, burst, at_ms - (self._heard - end + DELAY) // _PER_MS)

    def missed(self, samples: int, at_ms: int) -> None:
        """The receivers get silence, which keeps their time; the busy detector does not,
        since its noise floor would follow it."""
        if self._is_open:
            self._receive(silence(samples), at_ms)
            self._detector.resume()

    def _note_overlap(self, clears: bool = False) -> None:
        """Two receivers in a burst at once: two stations transmitting, which noise
        and fading do not look like (decision 0116)."""
        bursts = sum(receiver.bursts for receiver in self._receivers.values())
        if bursts > 1:
            self._overlap = True
        elif bursts == 0 and clears:
            self._overlap = False

    def _rate(self, mode: int, items: tuple[Item, ...], snr_db: float) -> None:
        """What a received block means for the modes of the sessions it is about."""
        links = self._links(items)
        sessions = {link.session_id for link in links}
        for session_id in sessions:
            self.rate.heard(session_id)
        for item in items:
            # A rate item counts only next to a frame of its session.
            if isinstance(item, RateItem) and item.session_id in sessions:
                self.rate.item(item)
        for session_id in {link.session_id for link in links if link.data}:
            self.rate.data(session_id, _ladder(mode), snr_db)

    def _burst(self, mode: int, burst: Received, at_ms: int) -> None:
        snr_db = round(burst.snr_db + SNR_TO_2500_HZ_DB, 1)
        try:
            items = None if burst.payload is None else decode_block(mode, burst.payload)
        except BlockError:
            items = None
        if items is None:
            self._failed += 1
            self.rate.failed(_ladder(mode), self._overlap)
            self._emit(RxFailure(mode, at_ms))
        else:
            self._ok += 1
            items = self._joined(items, at_ms)
            self._rate(mode, items, burst.snr_db)
            frames = [item for item in items if isinstance(item, bytes)]
            for frame in frames:
                self._emit(RxFrame(frame, mode, at_ms, snr_db))
            self._delivered.append((at_ms, sum(map(len, frames))))
        self._emit(
            Metrics(
                at_ms,
                snr_db=snr_db,
                decode_ok=self._ok,
                decode_fail=self._failed,
                mode=mode,
                goodput_bps=self._goodput(at_ms),
                measured=False,  # the ratio is the modem's estimate
                bandwidth_hz=profile.MODES[mode].bandwidth_hz,
            )
        )

    def _joined(self, items: tuple[Item, ...], at_ms: int) -> tuple[Item, ...]:
        """With the frame that a last part completes, in place of the parts."""
        part = items[0] if items else None
        if not isinstance(part, Part):
            return items
        frame = self._joiner.take(part, at_ms)
        return () if frame is None else (frame,)

    def _assess(self, at_ms: int) -> None:
        """Busy while there is energy on the channel or a receiver is inside a burst,
        which holds through a fade. The station's own transmission is busy too: what
        was heard before it says nothing about the channel after it."""
        busy = self._detector.busy
        if busy is not None and not busy:
            busy = any(receiver.in_burst for receiver in self._receivers.values())
        if busy is not None:
            self._report(busy, at_ms)

    def retuned(self) -> None:
        """The radio is on another frequency: nothing heard before says anything about
        this one, so the receivers, the noise floor and the assessment start afresh.
        READY or BUSY follows once there is one."""
        if not self._is_open:
            return
        for receiver in self._receivers.values():
            receiver.close()
        library = self._library()
        self._receivers = {
            mode: ModeReceiver(library, m.waveform) for mode, m in profile.MODES.items()
        }
        self._fronts = _fronts()
        self._detector, self._busy, self._heard = BusyDetector(self.narrow), None, 0
        self._overlap, self._joiner = False, Joiner()

    def _release(self) -> None:
        for modulator in self._modulators.values():
            modulator.close()
        for receiver in self._receivers.values():
            receiver.close()
        self._modulators.clear()
        self._receivers.clear()


def _ladder(mode: int) -> int:
    """The mode of rate control's ladder that a burst's mode stands for."""
    return profile.ROBUST_MODE if mode in profile.ROBUST_BURSTS + profile.NARROW_BURSTS else mode


def _in_parts(frames: tuple[bytes, ...]) -> bool:
    return len(frames) == 1 and room(profile.NARROW_MODE) <= len(frames[0]) <= profile.MTU


def _on_air_ms(mode: int, job: TxJob) -> int:
    return profile.PTT_ON_MS + _bursts(mode, job.frames) * profile.MODES[mode].burst_ms


def _bursts(mode: int, frames: tuple[bytes, ...]) -> int:
    """How many bursts of ``mode`` carry these frames."""
    parts = mode == profile.NARROW_MODE and _in_parts(frames)
    return len(parts_of(frames[0])) if parts else 1


def _fits(mode: int, frames: tuple[bytes, ...]) -> bool:
    try:
        encode_block(mode, frames)
    except BlockError:
        return False
    return True


if TYPE_CHECKING:

    def _conforms(adapter: DatacAdapter) -> ModemAdapter:
        return adapter  # mypy proves the adapter implements Guide 6.4


def _fronts() -> dict[int, FrontEnd]:
    return {
        width: FrontEnd(width)
        for width in {mode.waveform.bandwidth_hz for mode in profile.MODES.values()}
    }
