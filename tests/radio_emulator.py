# SPDX-License-Identifier: AGPL-3.0-or-later
"""A radio that speaks a little of the Kenwood TS-480's CAT protocol, at the far
end of a pseudo-terminal, so tests can run Hamlib's real rigctld (model 2028)
against it without hardware. It answers what Hamlib asks when it opens the
radio and for frequency, mode and PTT, and records every command it hears."""

from __future__ import annotations

import contextlib
import os
import select
import threading

TS480 = 2028


class KenwoodRadio:
    def __init__(self) -> None:
        self.master, self._slave = os.openpty()
        self.path = os.ttyname(self._slave)  # what the gateway opens as the radio's port
        self.frequency = "00014074000"
        self.mode = "2"  # USB
        self.transmitting = False
        self.stuck = False  # ignores the unkey command, as a radio with a fault would
        self.heard: list[str] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> KenwoodRadio:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(2)
        for fd in (self.master, self._slave):
            with contextlib.suppress(OSError):
                os.close(fd)

    def _answer(self, command: str) -> str | None:
        name, arg = command[:2], command[2:]
        if name == "TX":
            self.transmitting = True
            return None
        if name == "RX":
            if not self.stuck:
                self.transmitting = False
            return None
        if arg:  # a setting: taken without an answer
            if name == "FA":
                self.frequency = arg.zfill(11)
            return None
        tx = "1" if self.transmitting else "0"
        return {
            "PS": "PS1;",
            "ID": "ID020;",
            "AI": "AI0;",
            "FW": "FW0000;",
            "TY": "TY000;",  # firmware type, which Hamlib reads for the description
            "MD": f"MD{self.mode};",
            "FA": f"FA{self.frequency};",
            "FB": f"FB{self.frequency};",
            # frequency, 5 spaces, RIT offset +00000, RIT, XIT, memory 00, TX, mode, ...
            "IF": f"IF{self.frequency}     +00000" + "0" + "0" + "00" + tx + self.mode + "000000 ;",
        }.get(name)

    def _serve(self) -> None:
        buffer = b""
        while not self._stop.is_set():
            ready, _, _ = select.select([self.master], [], [], 0.05)
            if not ready:
                continue
            try:
                buffer += os.read(self.master, 1024)
            except OSError:
                return
            while b";" in buffer:
                raw, _, buffer = buffer.partition(b";")
                command = raw.decode("ascii", errors="replace")
                self.heard.append(command)
                answer = self._answer(command)
                if answer is not None:
                    os.write(self.master, answer.encode("ascii"))


class RecordedLines:
    """RTS and DTR for a pseudo-terminal, which has none: a list of what was done,
    in order, and the state it leaves."""

    def __init__(self, log: list[str] | None = None) -> None:
        self.log = log if log is not None else []
        self.state = (True, True)  # the kernel raises both when a port opens

    def lower(self, fd: int) -> None:
        self.log.append("lower")
        self.state = (False, False)

    def set(self, fd: int, rts: bool | None = None, dtr: bool | None = None) -> None:
        self.log.append(f"set rts={rts} dtr={dtr}")
        self.state = (self.state[0] if rts is None else rts, self.state[1] if dtr is None else dtr)

    def read(self, fd: int) -> tuple[bool, bool]:
        return self.state
