# SPDX-License-Identifier: AGPL-3.0-or-later
"""The real radio's PTT, as the transmit controller drives it (T5.8; decision 0088).

PTT on RTS or DTR is keyed by the gateway on the radio's port, which it owns
(decision 0087); PTT by CAT is keyed through ``rigctld``. The most direct
release is the line going low, at once; for PTT by CAT it is the unkey
command, started at once, and the radio's own time-out timer stays the last
release path (Guide 4).

A command that times out or is cancelled closes its connection to
``rigctld``, because its answer could still arrive and be read as the next
command's. The unkey, the direct release and the readback then open a new
connection to the same ``rigctld`` and go on with it; keying never does, so a
closed connection never leads to a transmission. If ``rigctld`` itself does
not answer, the release fails and is recorded, and the radio's time-out timer
is what remains.

The readback asks the radio, through ``rigctld``. Hamlib answers PTT from
caches: its general one, switched off when the radio is opened, and caches in
some backends that ignore that setting (the Kenwood backend answered from its
own). A read soon after an unkey can therefore give an old state either way:
released while the radio still transmits, or keyed after it has released. So
PTT is not read during a settling period, which a stale keyed state would turn
into a false fault, and is then read several times over a confirmation window;
it counts as released only when every one of those reads says so, which also
catches a cache somewhat longer than the settling period. With PTT on a line,
the line, which the gateway drives and reads itself, must read low at each
read as well. Before the radio was opened for the first time, as when its USB is not
connected, there is no connection and no port: whatever needs one raises, so PTT is then
neither keyed nor ever read as released (decision 0180). VOX is keyed by the audio alone,
so the controller can neither key nor verify it, and it is refused here.
"""

from __future__ import annotations

import asyncio

from pyrsos.gateway.radio.port import Port
from pyrsos.gateway.radio.rigctld import RigctldClient, RigctldError

SETTLE_S = 1.0  # longer than every Hamlib cache seen (500 ms by default)
CONFIRM_S = 0.5  # then read across this window: at 1.0, 1.25 and 1.5 s
CONFIRM_POLL_S = 0.25
LINE_PTT = ("rts", "dtr")
NOT_OPEN = "the radio is not open"


def _transmitting(answer: dict[str, str]) -> bool:
    """rigctld's ``get_ptt`` answer: 0 is receive; 1 to 3 are transmit modes."""
    try:
        return int(answer["PTT"]) != 0
    except (KeyError, ValueError):
        raise RigctldError(f"PTT cannot be read from the answer {answer}") from None


class RadioPtt:
    """``Ptt`` for a real radio, over ``rigctld`` and the gateway's port."""

    def __init__(
        self,
        client: RigctldClient | None,  # None: the radio is not open yet
        ptt: str,
        port: Port | None = None,
        settle_s: float = SETTLE_S,
        confirm_s: float = CONFIRM_S,
        poll_s: float = CONFIRM_POLL_S,
    ) -> None:
        if ptt not in (*LINE_PTT, "cat"):
            raise ValueError(f"PTT by {ptt} cannot be keyed or read back by the gateway")
        if client is not None and ptt in LINE_PTT and port is None:
            raise ValueError(f"PTT on {ptt.upper()} needs the radio's port")
        self._client = client
        self.ptt = ptt
        self._port = port
        self.settle_s = settle_s
        self.confirm_s = confirm_s
        self.poll_s = poll_s
        self.healthy = False  # set by whoever watches the radio's link
        self.keyed = False  # from a key until a readback finds it released
        self.release_error: str | None = None  # the last direct release by CAT that failed
        # what the radio answered to the last tune's frequency, when it refused a
        # frequency it took (decision 0090)
        self.tune_note: str | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    def opened(self, client: RigctldClient, port: Port | None) -> None:
        """The radio is open, for the first time or again: its connection and its port."""
        self._client, self._port = client, port

    async def close(self) -> None:
        self.healthy = False
        if self._client is not None:
            await self._client.close()

    @property
    def client(self) -> RigctldClient:
        if self._client is None:
            raise RigctldError(NOT_OPEN)
        return self._client

    @property
    def port(self) -> Port:
        if self._port is None:
            raise RigctldError(NOT_OPEN)
        return self._port

    def _set_line(self, on: bool) -> None:
        if self.ptt == "rts":
            self.port.set_lines(rts=on)
        else:
            self.port.set_lines(dtr=on)

    async def connection(self) -> RigctldClient:
        """The connection to rigctld for releasing and reading back: a closed one is
        replaced by a new connection to the same rigctld."""
        if self.client.closed:
            if self.client.port is None:
                raise RigctldError("the rigctld connection is closed")
            self._client = await RigctldClient.connect(self.client.port, self.client.timeout_s)
        return self.client

    async def key(self) -> None:
        self.keyed = True  # before the command: it may key the radio and then fail
        if self.ptt in LINE_PTT:
            self._set_line(True)
        else:
            await self.client.command("set_ptt", "1")  # never on a new connection

    async def unkey(self) -> None:
        if self.ptt in LINE_PTT:
            self._set_line(False)
        else:
            await (await self.connection()).command("set_ptt", "0")

    async def where(self) -> int:
        answer = await self.client.command("get_freq")
        try:
            return round(float(answer["Frequency"]))
        except (KeyError, ValueError):
            raise RigctldError(f"the radio's frequency cannot be read from {answer}") from None

    async def dial(self, dial_hz: int) -> None:
        """Sets the dial for a tune and reads it back, or only reads it where it is there
        already: a radio may take a second or two to refuse it. The dial counts as set when
        it reads back so, whatever the radio answered: some radios refuse a
        frequency they then take, as the G90 does (decision 0090). A dial that
        reads otherwise raises, so the tune never starts."""
        self.tune_note = None
        try:
            if await self.where() == dial_hz:
                return
        except RigctldError as e:
            raise RigctldError(f"{e}: no tune") from None
        refused = ""
        try:
            await self.client.command("set_freq", str(dial_hz))
        except RigctldError as e:
            if e.code is None:
                raise  # no answer, or the connection lost: nothing is known
            refused = f"{e}; "
        try:
            dial = await self.where()
        except RigctldError as e:
            raise RigctldError(f"{refused}{e}: no tune") from None
        if dial != dial_hz:
            raise RigctldError(f"{refused}the radio reads {dial} Hz, not {dial_hz} Hz: no tune")
        if refused:
            self.tune_note = f"{refused}the radio reads {dial} Hz, as asked"

    async def tune(self) -> str | None:
        """Starts the radio's tuner by CAT, whatever the PTT method: the radio then
        transmits on its own until its tune ends."""
        self.keyed = True  # before the command: the tune may start and then fail
        try:
            await self.client.command("vfo_op", "TUNE")
        except RigctldError as e:
            if e.code is None:
                raise  # no answer, or the connection lost: nothing is known
            self.tune_note = f"{self.tune_note}; {e}" if self.tune_note else str(e)
            return str(e)
        return None

    def release(self) -> None:
        if self.ptt in LINE_PTT:
            self.port.set_lines(rts=False, dtr=False)
            return
        task = asyncio.get_running_loop().create_task(self._release_by_cat())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _release_by_cat(self) -> None:
        try:
            await (await self.connection()).command("set_ptt", "0")
        except RigctldError as e:
            self.release_error = str(e)
        else:
            self.release_error = None

    def _line_high(self) -> bool:
        if self.ptt not in LINE_PTT:
            return False
        rts, dtr = self.port.read_lines()
        return rts if self.ptt == "rts" else dtr

    async def released(self) -> bool:
        if self._line_high():
            return False
        await asyncio.sleep(self.settle_s)  # no read while a cache may still answer
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.confirm_s
        while True:
            answer = await (await self.connection()).command("get_ptt")
            if self._line_high() or _transmitting(answer):
                return False
            if loop.time() >= deadline:
                break
            await asyncio.sleep(self.poll_s)
        self.keyed = False
        return True


__all__ = ["CONFIRM_POLL_S", "CONFIRM_S", "LINE_PTT", "SETTLE_S", "RadioPtt"]
