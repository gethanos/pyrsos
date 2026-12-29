# SPDX-License-Identifier: AGPL-3.0-or-later
"""A sound card as the modem's ``AudioDevice`` (T7.8; decision 0119).

One thread moves the sound to and from the card, so that a busy event loop does not
break it; everything it finds goes to the event loop, where the modem runs.
Playback never stops: it is silence between bursts, so that a card that is gone is
noticed before a burst needs it.

**Where a burst is** follows from the card's position: the frames written less
those it has not played yet. The burst has started when the position reaches its
first sample, and ended when it has passed the last one by the device's
uncertainty; the times given are those of the samples themselves.

**What goes wrong.** The device is lost when a call fails and it cannot be prepared
again, when a burst's position stands still for ``STALL_MS``, or when nothing is
captured for ``SILENT_MS``, or when the event loop falls that far behind it. The
event loop watches for the stalls, because the thread may hang in the driver. A
lost device says so once and does nothing more. A burst during which playback runs
dry is broken: it fails, and the device goes on. Sound that was not read in time is
reported as missed.

**Levels** (decision 0132). ``gain`` makes the modem's sound quieter, for a card without
a volume of its own, and ``heard_level`` says how loud the captured sound was in the last
moments, apart from the station's own bursts.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Protocol

import numpy as np

from pyrsos.codec.clock import Clock
from pyrsos.gateway.levels import Heard, dbfs
from pyrsos.gateway.sound.convert import MODEM_RATE, Resampler
from pyrsos.gateway.sound.stream import SoundError, Stream
from pyrsos.recent import LINES, Recent

UNCERTAINTY_MS = 20  # provisional until T7.10
POLL_S = 0.010
PIECE_MS = 50  # what the modem hears at a time
CONVERTED = 400  # samples of a burst at a time
STALL_MS = 200  # longer than the sound kept ahead of the card
SILENT_MS = 1_000
WATCH_S = 0.05
LEVEL_PIECES = 40  # of PIECE_MS each: what a level is measured over
GAP_MS = 5  # less than this after an overrun is no gap
LOCK_S = 0.05  # the thread holds the lock for less, unless it hangs in the driver


class Listener(Protocol):
    """What the device gives its sound to: the modem adapter."""

    def heard(self, audio: bytes, at_ms: int) -> None: ...
    def missed(self, samples: int, at_ms: int) -> None: ...
    def burst_failed(self) -> None: ...
    def device_lost(self) -> None: ...


class _Burst:
    """What is played, at the card's rate. It is converted as the card takes it, so that a
    long burst starts as soon as a short one (decision 0140)."""

    def __init__(
        self,
        audio: bytes,
        lead_samples: int,
        rate: int,  # the card's
        gain: float,
        on_start: Callable[[int], None],
        on_end: Callable[[int], None],
    ) -> None:
        self.on_start, self.on_end = on_start, on_end
        self.lead = lead_samples * rate // MODEM_RATE  # frames of silence before the first sample
        samples = np.frombuffer(audio, np.int16)
        self.samples = len(samples)  # of the modem's
        self.first: int | None = None  # the position of its first frame
        self.started = False
        self._up = Resampler(MODEM_RATE, rate)
        self._gain = gain
        # The filter's own delay is made up for at the front and played out at the end.
        self._late = round(self._up.delay * rate / MODEM_RATE)
        self._left = np.concatenate([samples, np.zeros(2 * round(self._up.delay), np.int16)])
        self._ready = np.zeros(self.lead, np.int16)

    def next(self, frames: int) -> np.ndarray:
        """The next frames, at most so many; none once all were taken."""
        while len(self._ready) < frames and len(self._left):
            sound = self._up.convert(self._left[:CONVERTED])
            self._left = self._left[CONVERTED:]
            late, self._late = self._late, max(0, self._late - len(sound))
            sound = sound[late:]
            if self._gain != 1.0:
                sound = np.rint(sound * self._gain).astype(np.int16)
            self._ready = np.concatenate([self._ready, sound])
        return self._ready[:frames]

    def taken(self, frames: int) -> None:
        self._ready = self._ready[frames:]

    @property
    def over(self) -> bool:
        return not len(self._ready) and not len(self._left)


class SoundDevice:
    """``AudioDevice`` on two streams of a card, which it closes in the end."""

    uncertainty_ms = UNCERTAINTY_MS
    measured = False

    def __init__(
        self,
        clock: Clock,
        playback: Stream,
        capture: Stream,
        on_lost: Callable[[str], None],
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> None:
        self.clock = clock
        self.playback = playback
        self.capture = capture
        self.on_lost = on_lost
        self.loop = loop if loop is not None else asyncio.get_running_loop()
        self.listener: Listener | None = None
        self.notes: list[str] = Recent(LINES)  # what went wrong without losing the device
        self.gain = 1.0
        self._loudness: deque[tuple[float, float]] = deque(maxlen=LEVEL_PIECES)
        self._out, self._in = playback.format, capture.format
        self._to_modem = Resampler(self._in.rate, MODEM_RATE)
        self._lock = threading.Lock()  # the playback stream and the burst on it
        self._burst: _Burst | None = None
        self._dropping = False  # what waits in the card is to be thrown away
        self._written = 0  # frames ever written, so the position never goes back
        self._position = 0
        self._captured: list[np.ndarray] = []
        self._captured_frames = 0
        self._last_capture: int | None = None  # the time of the last frame read
        self._overran = False  # captured sound was lost since the last piece
        self._running = False  # the thread goes on, and the modem hears it
        self._closed = False  # the streams, by the thread
        self._thread: threading.Thread | None = None
        self._watch: asyncio.TimerHandle | None = None
        now = clock.monotonic_ms()
        self._moved_at = now  # when the playback position last moved
        self._heard_at = now  # when something was last captured

    # ------------------------------------------------------------------ life

    def open(self) -> None:
        """Starts the sound. The listener must be set. Raises SoundError, with the card
        closed, when it does not start."""
        try:
            self.begin()
        except SoundError:
            self._running = False
            self._close_streams()
            raise
        self._thread = threading.Thread(target=self._run, name="sound", daemon=True)
        self._thread.start()
        self._watch = self.loop.call_later(WATCH_S, self._supervise)

    def begin(self) -> None:
        self._running = True
        self._moved_at = self._heard_at = self.clock.monotonic_ms()
        self.capture.start()

    async def close(self) -> None:
        """Stops the sound and closes the card."""
        self._running = False
        if self._watch is not None:
            self._watch.cancel()
        if self._thread is None:  # it was never started, so nothing else closes the card
            self._close_streams()
        else:  # one that hangs in the driver closes the card if it returns
            await asyncio.to_thread(self._thread.join, 1.0)

    def _run(self) -> None:
        reason: str | None = None
        while self._running and reason is None:
            try:
                self.service()
            except SoundError as e:
                reason = str(e)
            except Exception as e:  # whatever it is, the card must not stay open unsaid
                reason = f"the sound stopped: {e!r}"
            else:
                time.sleep(POLL_S)
        if reason is not None:
            self._tell(self._lose, reason)  # before the card is closed, which may take time
        self._close_streams()

    def _close_streams(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self.playback.close()
        self.capture.close()

    def _tell(self, call: Callable[..., None], *arguments: object) -> None:
        with contextlib.suppress(RuntimeError):  # the event loop has closed: nobody listens
            self.loop.call_soon_threadsafe(call, *arguments)

    def _lose(self, reason: str) -> None:
        """On the event loop, once: the thread's word or the watch's, not both."""
        if not self._running:
            return
        self._running = False
        if self._watch is not None:
            self._watch.cancel()
        if self.listener is not None:
            self.listener.device_lost()
        self.on_lost(reason)

    def _supervise(self) -> None:
        reason = self.stalled()
        if reason is not None:
            self._lose(reason)
        elif self._running:
            self._watch = self.loop.call_later(WATCH_S, self._supervise)

    def stalled(self) -> str | None:
        now = self.clock.monotonic_ms()
        if self._burst is not None and now - self._moved_at > STALL_MS:
            return f"the sound card stopped playing for {STALL_MS} ms during a transmission"
        if now - self._heard_at > SILENT_MS:
            return f"nothing was captured from the sound card for {SILENT_MS} ms"
        return None

    # ------------------------------------------------------- the modem's calls

    def play(
        self,
        audio: bytes,
        lead_samples: int,
        started: Callable[[int], None],
        ended: Callable[[int], None],
    ) -> None:
        burst = _Burst(audio, lead_samples, self._out.rate, self.gain, started, ended)
        self._moved_at = self.clock.monotonic_ms()
        self._burst = burst

    def heard_level(self) -> Heard | None:
        """None: nothing was captured yet."""
        pieces = tuple(self._loudness)
        if not pieces:
            return None
        power = sum(p for _, p in pieces) / len(pieces)
        return Heard(dbfs(max(peak for peak, _ in pieces)), dbfs(power**0.5))

    def hear_anew(self) -> None:
        """What was heard so far no longer counts: the card's volume was changed."""
        self._loudness.clear()

    def stop(self) -> int:
        burst, self._burst = self._burst, None
        if burst is None:
            return 0
        if self._lock.acquire(timeout=LOCK_S):
            try:
                if not self._closed:
                    self._look()
                    if self.playback.drop_waits:  # the event loop must not: PTT is due
                        self._dropping = True
                    else:
                        self._drop()
            except SoundError as e:
                self.notes.append(str(e))  # the thread meets it too, and decides
            finally:
                self._lock.release()
        if burst.first is None:
            return 0
        played = (self._position - burst.first - burst.lead) * MODEM_RATE // self._out.rate
        return min(burst.samples, max(0, played))

    def _drop(self) -> None:
        self._dropping = False
        self.playback.drop()
        self.playback.prepare()
        self._written = self._position  # what waited is thrown away

    # ------------------------------------------------------------- the thread's

    def service(self) -> None:
        """One round: playback filled, the burst followed, capture read. Raises
        SoundError when the device is lost."""
        with self._lock:
            try:
                if self._dropping:
                    self._drop()
                self._fill()
                self._look()
            except SoundError as e:
                self._recover(self.playback, e)
                self._written = self._position
                if self._burst is not None:
                    self._burst = None
                    self._tell(self._failed)
        try:
            self._read()
        except SoundError as e:
            self._recover(self.capture, e)
            self.capture.start()
            self._captured, self._captured_frames, self._overran = [], 0, True

    def _recover(self, stream: Stream, error: SoundError) -> None:
        if not error.ran_dry:
            raise error
        self.notes.append(str(error))
        stream.prepare()

    def _failed(self) -> None:
        if self.listener is not None and self._running:
            self.listener.burst_failed()

    def _fill(self) -> None:
        room = self.playback.available()
        while room > 0:
            burst = self._burst
            if burst is not None and not burst.over:
                if burst.first is None:
                    burst.first = self._written
                piece = burst.next(room)
            else:
                burst, piece = None, np.zeros(room, np.int16)
            taken = self.playback.write(np.repeat(piece, self._out.channels).tobytes())
            if burst is not None:
                burst.taken(taken)
            self._written += taken
            room -= taken
            if taken == 0:
                break

    def _look(self) -> None:
        """Where playback is now, and what that means for the burst."""
        now, position = self.clock.monotonic_ms(), self._written - self.playback.delay()
        if position > self._position:
            self._position, self._moved_at = position, now
        burst, rate = self._burst, self._out.rate
        if burst is None or burst.first is None:
            return
        past = self._position - burst.first - burst.lead  # the first sample
        if past >= 0 and not burst.started:
            burst.started = True
            self._tell(burst.on_start, now - past * 1_000 // rate)
        past -= burst.samples * rate // MODEM_RATE  # the end of the last one
        if past >= UNCERTAINTY_MS * rate // 1_000 and burst.over:
            self._burst = None
            self._tell(burst.on_end, now - past * 1_000 // rate)

    def _read(self) -> None:
        room = self.capture.available()
        if room <= 0:
            return
        sound = np.frombuffer(self.capture.read(room), np.int16)
        frames = sound[:: self._in.channels]  # the left channel of a stereo card
        if not len(frames):
            return
        now, rate = self.clock.monotonic_ms(), self._in.rate
        self._heard_at = now
        at = now - self.capture.delay() * 1_000 // rate
        self._captured.append(frames)
        self._captured_frames += len(frames)
        if self._captured_frames * 1_000 < PIECE_MS * rate:
            return
        raw = np.concatenate(self._captured)
        if self._burst is None:
            loud = np.abs(raw.astype(np.float64))
            self._loudness.append((float(loud.max()), float(np.mean(loud**2))))
        piece = self._to_modem.convert(raw)
        gap = 0
        if self._last_capture is not None and self._overran:
            gap = at - self._last_capture - self._captured_frames * 1_000 // rate
        self._captured, self._captured_frames, self._overran = [], 0, False
        self._last_capture = at
        self._tell(self._hear, piece.tobytes(), at, gap if gap > GAP_MS else 0)

    def _hear(self, audio: bytes, at_ms: int, gap_ms: int) -> None:
        if self.listener is None or not self._running:
            return
        if self.clock.monotonic_ms() - at_ms > SILENT_MS:
            self._lose(f"the gateway is more than {SILENT_MS} ms behind the sound card")
            return
        if gap_ms:
            before = at_ms - len(audio) // 2 * 1_000 // MODEM_RATE
            self.listener.missed(gap_ms * MODEM_RATE // 1_000, before)
        self.listener.heard(audio, at_ms)
