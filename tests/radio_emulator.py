# SPDX-License-Identifier: AGPL-3.0-or-later
"""A radio that speaks a little of the Kenwood TS-480's CAT protocol, at the far
end of a pseudo-terminal, so tests can run Hamlib's real rigctld (model 2028)
against it without hardware. It answers what Hamlib asks when it opens the
radio and for frequency, mode and PTT, starts a tune of ``tune_s`` seconds when
asked, and records every command it hears. With ``rate``, it answers only while
its port is set to that CAT rate, as a radio set to one rate does."""

from __future__ import annotations

import contextlib
import errno
import os
import select
import threading
import time

TS480 = 2028


class KenwoodRadio:
    def __init__(self, rate: int | None = None) -> None:
        # Only the gateway holds the far end, as it holds a radio's port: the
        # emulator keeps the near end alone, and the far end stays openable.
        self.master, slave = os.openpty()
        self.path = os.ttyname(slave)  # what the gateway opens as the radio's port
        os.close(slave)
        self.rate = rate
        self.frequency = "00014074000"
        self.mode = "2"  # USB
        self.fixed = False  # the dial is locked
        self.refused_modes: tuple[str, ...] = ()  # kept in the mode it is in
        self.transmitting = False
        self.stuck = False  # ignores the unkey command, as a radio with a fault would
        self.tune_s = 0.5  # how long a tune transmits; then it ends on its own
        self.tunes = 0
        self.heard: list[str] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> KenwoodRadio:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(2)
        with contextlib.suppress(OSError):
            os.close(self.master)

    def _at_rate(self) -> bool:
        if self.rate is None:
            return True
        import termios  # POSIX only; this module is imported on Windows too

        speed = termios.tcgetattr(self.master)[5]
        return bool(speed == getattr(termios, f"B{self.rate}"))

    def _answer(self, command: str) -> str | None:
        if not self._at_rate():
            return None  # at another rate the radio hears noise, and keeps quiet
        name, arg = command[:2], command[2:]
        if name == "TX":
            self.transmitting = True
            return None
        if name == "RX":
            if not self.stuck:
                self.transmitting = False
            return None
        if name == "AC" and arg.endswith("1") and len(arg) == 3:  # the tuner: start a tune
            self.tunes += 1
            self.transmitting = True
            timer = threading.Timer(self.tune_s, self._tuned)
            timer.daemon = True
            timer.start()
            return None
        if arg:  # a setting: taken without an answer
            if name == "MD" and arg not in self.refused_modes:
                self.mode = arg
            if name == "FA" and not self.fixed:
                self.frequency = arg.zfill(11)
            return None
        tx = "1" if self.transmitting else "0"
        return {
            "PS": "PS1;",
            "ID": "ID020;",
            "AI": "AI0;",
            "FW": "FW0000;",
            "AC": "AC000;",
            "TY": "TY000;",  # firmware type, which Hamlib reads for the description
            "MD": f"MD{self.mode};",
            "FA": f"FA{self.frequency};",
            "FB": f"FB{self.frequency};",
            # frequency, 5 spaces, RIT offset +00000, RIT, XIT, memory 00, TX, mode, ...
            "IF": f"IF{self.frequency}     +00000" + "0" + "0" + "00" + tx + self.mode + "000000 ;",
        }.get(name)

    def _tuned(self) -> None:
        self.transmitting = False  # the radio ends its own tune

    def _serve(self) -> None:
        buffer = b""
        while not self._stop.is_set():
            ready, _, _ = select.select([self.master], [], [], 0.05)
            if not ready:
                continue
            try:
                buffer += os.read(self.master, 1024)
            except OSError as e:
                if e.errno != errno.EIO:
                    return
                time.sleep(0.05)  # nothing holds the far end: the port is closed
                continue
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


def held_here(path: str) -> int:
    """How many of this process's file descriptors are open on ``path`` (Linux)."""
    held = 0
    for fd in os.listdir("/proc/self/fd"):
        with contextlib.suppress(OSError):  # the listing's own descriptor is gone
            held += os.readlink(f"/proc/self/fd/{fd}") == path
    return held


def running(pid: int) -> bool:
    """The process exists and has not ended: a zombie has ended (Linux)."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as f:
            stat = f.read()
    except OSError:
        return False
    return stat[stat.rindex(")") + 2] != "Z"


def children(name: str) -> list[int]:
    """This process's children called ``name`` that are still running (Linux)."""
    me, found = os.getpid(), []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        with contextlib.suppress(OSError):
            with open(f"/proc/{entry}/stat", encoding="ascii", errors="replace") as f:
                stat = f.read()
            comm = stat[stat.index("(") + 1 : stat.rindex(")")]
            state, ppid = stat[stat.rindex(")") + 2 :].split()[:2]
            if comm == name and int(ppid) == me and state != "Z":
                found.append(int(entry))
    return found
