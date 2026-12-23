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
share a burst, and rate items join a robust one where there is room.
"""

from __future__ import annotations

import asyncio
import math
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Protocol

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.block import (
    BlockError,
    Item,
    RateItem,
    decode_block,
    encode_block,
    item_size,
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
from pyrsos.adapters.datac.rate import RateControl
from pyrsos.adapters.datac.receiver import ModeReceiver
from pyrsos.link_api import (
    AdapterCapabilities,
    AdapterEvent,
    Clock,
    ErrorCategory,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    LinkFrame,
    Metrics,
    ModemAdapter,
    ProfileRef,
    QueueFull,
    RxFailure,
    RxFrame,
    TimingDecl,
    TxJob,
)

S = JobState
MAX_QUEUE = 8
FRAMES_PER_BURST = 4  # of the longest frames, in the faster mode
# A block is complete this long after the last sound of its burst (decision 0113).
DECODING_MS = 200
SNR_TO_2500_HZ_DB = 10 * math.log10(3_000 / 2_500)  # the modem estimates in 3 kHz
GOODPUT_OVER_MS = 60_000
RATE_ITEM_SIZE = 9  # bytes of a block
_PER_MS = SAMPLE_RATE // 1_000


class AudioDevice(Protocol):
    """The sound to and from the radio, as the adapter needs it. Its owner calls the
    adapter's ``heard`` with every piece of sound, and ``device_lost`` when it fails."""

    @property
    def uncertainty_ms(self) -> int:
        """How far the times it gives may be from the sound at the radio."""

    @property
    def measured(self) -> bool:
        """Whether that uncertainty was measured (spec 3.6)."""

    def play(
        self,
        audio: bytes,
        lead_samples: int,
        started: Callable[[int], None],
        ended: Callable[[int], None],
    ) -> None:
        """Plays ``lead_samples`` of silence and then ``audio``. Calls ``started``
        and ``ended`` with the adapter clock's time of its first and last sample."""

    def stop(self) -> int:
        """Stops playing at once, without a further call to ``started`` or
        ``ended``; returns how many samples of the audio had been played."""


@dataclass(frozen=True, slots=True)
class _Waiting:
    job_id: int
    job: TxJob


class DatacAdapter:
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
        self.clock = clock
        self.device = device
        self.defer = defer
        self.data_mode = data_mode
        self.link_of = link_of
        self.rate = RateControl()
        self.listener: Callable[[AdapterEvent], None] | None = None  # instead of events()
        self.capabilities = AdapterCapabilities(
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
        self._library = library
        self._is_open = False
        self._closed = False
        self._modulators: dict[int, DatacModem] = {}
        self._receivers: dict[int, ModeReceiver] = {}
        self._detector = BusyDetector()
        self._busy: bool | None = None  # as last reported
        self._heard = 0  # samples given to the receivers
        self._deaf = False  # the last sound came while transmitting
        self._next_id = 1
        self._queue: deque[_Waiting] = deque()
        self._playing: int | None = None  # the job on the device
        self._playing_data: tuple[int, list[LinkFrame]] = (0, [])  # its mode and data frames
        self._overlap = False  # bursts overlapped since the channel was last clear of them
        self._ok = self._failed = 0
        self._delivered: deque[tuple[int, int]] = deque()  # (time, bytes of frames)
        self._pending: deque[AdapterEvent] = deque()
        self._wakeup: asyncio.Event | None = None

    # ------------------------------------------------------------ the contract

    async def open(self, profile_ref: ProfileRef) -> AdapterCapabilities:
        """READY or BUSY follows with the first channel assessment, once the device
        has given enough sound for one."""
        if profile_ref not in self.capabilities.profiles:
            self._emit(HealthEvent(Health.FAILED, ErrorCategory.CONFIG))
            return self.capabilities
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
        self._detector, self._busy, self._heard, self._deaf = BusyDetector(), None, 0, False
        self._is_open, self._closed = True, False
        return self.capabilities

    async def close(self) -> None:
        for job_id in self._drop_jobs():
            self._job(job_id, S.CANCELLED, bytes_on_air=False)
        self._release()
        self._closed = True
        self._notify()

    async def submit(self, job: TxJob) -> int:
        if not self._is_open:
            raise RuntimeError("the modem is not open")
        if self.queue_depth() >= self.capabilities.max_queue:
            raise QueueFull
        job_id, self._next_id = self._next_id, self._next_id + 1
        self._queue.append(_Waiting(job_id, job))
        self.defer(self._next)  # no event before submit() has returned (Guide 6.4)
        return job_id

    async def cancel(self, job_id: int) -> None:
        """A waiting job is never sent; one on the air falls silent at once."""
        if job_id == self._playing:
            self._stop()
            self.defer(self._next)
            return
        for waiting in self._queue:
            if waiting.job_id == job_id:
                self._queue.remove(waiting)
                self._job(job_id, S.CANCELLED, bytes_on_air=False)
                return

    def fits(self, job: TxJob) -> bool:
        return _fits(self._mode(job), job.frames)

    def queue_depth(self) -> int:
        return len(self._queue)

    def events(self) -> AsyncIterator[AdapterEvent]:
        return self._events()

    async def _events(self) -> AsyncIterator[AdapterEvent]:
        while True:
            while self._pending:
                yield self._pending.popleft()
            if self._closed:
                return
            self._wakeup = asyncio.Event()
            await self._wakeup.wait()

    # ------------------------------------------------------------ transmitting

    @property
    def playing_mode(self) -> int:
        """The mode of the burst on the device, or of the last one."""
        return self._playing_data[0]

    def permit(self, modes: frozenset[int]) -> None:
        """The modes the channel profile in use permits, by their occupied bandwidth.
        The robust mode always is one."""
        self.rate.permit(modes)

    def airtime_ms(self, job: TxJob) -> int:
        """How long the job keeps the radio transmitting, in the mode it would go in
        now."""
        return profile.PTT_ON_MS + profile.MODES[self._mode(job)].burst_ms

    def audio_hz(self, job: TxJob) -> tuple[int, int]:
        """The band the job occupies above the dial, in the mode it would go in now."""
        return profile.MODES[self._mode(job)].audio_hz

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

    def _next(self) -> None:
        if self._playing is not None or not self._queue:
            return
        waiting = self._queue.popleft()
        job_id, job = waiting.job_id, waiting.job
        self._job(job_id, S.ACCEPTED)
        mode = self._mode(job)
        try:
            block = encode_block(mode, job.frames)
        except BlockError:
            self._job(job_id, S.FAILED, error=ErrorCategory.CONFIG)
            self.defer(self._next)
            return
        links = self._links(job.frames)
        if mode == profile.ROBUST_MODE:
            block = self._with_rate_items(job.frames, links) or block
        self._job(job_id, S.QUEUED)
        self._playing = job_id
        self._playing_data = (mode, [link for link in links if link.data])
        self._report(True, self.clock.monotonic_ms())
        self.device.play(
            self._modulators[mode].modulate(block),
            profile.PTT_ON_MS * _PER_MS,
            partial(self._started, job_id),
            partial(self._ended, job_id),
        )

    def _with_rate_items(self, frames: tuple[bytes, ...], links: list[LinkFrame]) -> bytes | None:
        """The robust block with what there is to say to these sessions' peers, as far
        as there is room; None if nothing."""
        items: tuple[Item, ...] = frames
        free = room(profile.ROBUST_MODE) - sum(map(item_size, frames))
        for session_id in dict.fromkeys(link.session_id for link in links):
            if free < 2 * RATE_ITEM_SIZE:  # both kinds may be due at once
                break
            said = self.rate.take_items(session_id)
            items += said
            free -= sum(map(item_size, said))
        return None if items is frames else encode_block(profile.ROBUST_MODE, items)

    def _started(self, job_id: int, at_ms: int) -> None:
        if job_id == self._playing:
            self._job(job_id, S.TX_STARTED, at_ms)

    def _ended(self, job_id: int, at_ms: int) -> None:
        if job_id != self._playing:
            return
        self._playing = None
        mode, data = self._playing_data
        for session_id in {link.session_id for link in data}:
            polls = any(link.polls for link in data if link.session_id == session_id)
            self.rate.sent(session_id, mode, polls)
        self._job(job_id, S.TX_COMPLETED, at_ms)
        self._job(job_id, S.COMPLETED, at_ms)
        self._next()

    def _stop(self) -> None:
        """Ends the job on the device as cancelled."""
        job_id, self._playing = self._playing, None
        if job_id is not None:
            self._job(job_id, S.CANCELLED, bytes_on_air=self.device.stop() > 0)

    def _drop_jobs(self) -> list[int]:
        """Stops what plays and empties the queue; returns the jobs never started."""
        self._stop()
        waiting = [w.job_id for w in self._queue]
        self._queue.clear()
        return waiting

    # --------------------------------------------------------------- receiving

    def heard(self, audio: bytes, at_ms: int) -> None:
        """The next piece of sound, without gaps; ``at_ms`` is the clock's time of its
        last sample."""
        if not self._is_open:
            return
        self._heard += len(audio) // SAMPLE_BYTES
        if self._playing is not None:
            audio, self._deaf = silence(len(audio) // SAMPLE_BYTES), True
        elif self._deaf:
            self._deaf = False
            self._detector.resume()
        ended = []
        self._note_overlap()
        for mode, receiver in self._receivers.items():
            ended += [(r.end_sample, mode, r) for r in receiver.receive(audio)]
        self._note_overlap(clears=not ended)
        for end, mode, burst in sorted(ended, key=lambda e: e[:2]):
            self._burst(mode, burst, at_ms - (self._heard - end) // _PER_MS)
        if not self._deaf:
            self._detector.hear(audio)
            if self._detector.settled:
                self._assess(at_ms)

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
            self.rate.data(session_id, mode, snr_db)

    def _burst(self, mode: int, burst: Received, at_ms: int) -> None:
        snr_db = round(burst.snr_db + SNR_TO_2500_HZ_DB, 1)
        try:
            items = None if burst.payload is None else decode_block(mode, burst.payload)
        except BlockError:
            items = None
        if items is None:
            self._failed += 1
            self.rate.failed(mode, self._overlap)
            self._emit(RxFailure(mode, at_ms))
        else:
            self._ok += 1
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

    def _goodput(self, now_ms: int) -> float:
        """The bits of Pyrsos frames received in the last minute, for each second."""
        while self._delivered and self._delivered[0][0] <= now_ms - GOODPUT_OVER_MS:
            self._delivered.popleft()
        return sum(size for _, size in self._delivered) * 8_000 / GOODPUT_OVER_MS

    def _assess(self, at_ms: int) -> None:
        """Busy while there is energy on the channel or a receiver is inside a burst,
        which holds through a fade. The station's own transmission is busy too: what
        was heard before it says nothing about the channel after it."""
        busy = self._detector.busy
        if busy is not None and not busy:
            busy = any(receiver.in_burst for receiver in self._receivers.values())
        if busy is not None:
            self._report(busy, at_ms)

    def _report(self, busy: bool, at_ms: int) -> None:
        """Every change, and nothing else (spec 3.5 item 6)."""
        if busy != self._busy:
            self._busy = busy
            self._emit(HealthEvent(Health.BUSY if busy else Health.READY, at_ms=at_ms))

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
        self._detector, self._busy, self._heard = BusyDetector(), None, 0
        self._overlap = False

    # ---------------------------------------------------------------- failures

    def device_lost(self) -> None:
        """The sound device failed: every job fails, and nothing works until ``open``."""
        if not self._is_open:
            return
        playing, self._playing = self._playing, None
        failed = ([] if playing is None else [playing]) + [w.job_id for w in self._queue]
        self._queue.clear()
        self._release()
        for job_id in failed:
            self._job(job_id, S.FAILED, error=ErrorCategory.DEVICE)
        self._emit(HealthEvent(Health.FAILED, ErrorCategory.DEVICE))

    def _release(self) -> None:
        self._is_open = False
        for modulator in self._modulators.values():
            modulator.close()
        for receiver in self._receivers.values():
            receiver.close()
        self._modulators.clear()
        self._receivers.clear()

    # ----------------------------------------------------------------- helpers

    def _job(
        self,
        job_id: int,
        state: JobState,
        at_ms: int | None = None,
        *,
        error: ErrorCategory | None = None,
        bytes_on_air: bool | None = None,
    ) -> None:
        at_ms = self.clock.monotonic_ms() if at_ms is None else at_ms
        self._emit(JobEvent(job_id, state, at_ms, error, bytes_on_air))

    def _emit(self, event: AdapterEvent) -> None:
        if self.listener is not None:
            self.listener(event)
            return
        self._pending.append(event)
        self._notify()

    def _notify(self) -> None:
        if self._wakeup is not None:
            self._wakeup.set()


def _fits(mode: int, frames: tuple[bytes, ...]) -> bool:
    try:
        encode_block(mode, frames)
    except BlockError:
        return False
    return True


if TYPE_CHECKING:

    def _conforms(adapter: DatacAdapter) -> ModemAdapter:
        return adapter  # mypy proves the adapter implements Guide 6.4
