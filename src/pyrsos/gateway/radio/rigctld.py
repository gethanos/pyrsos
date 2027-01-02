# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio through Hamlib's ``rigctld`` (Guide 4.1; decisions 0085 and 0087).

- ``command`` builds the ``rigctld`` command line for a station's radio.
- ``RigctldClient`` speaks rigctld's extended protocol over TCP, every read
  bounded by a timeout, because some commands never answer.
- ``RigctldProcess`` starts one ``rigctld`` on the loopback address and waits
  until it answers. The system ends it when the process that started it dies,
  however that process ends, so a gateway that is killed leaves no ``rigctld``
  behind (decision 0089, point 10; on Windows 0153, on macOS 0182). It runs in a session of its
  own, so that Ctrl-C in the gateway's terminal ends only the gateway, which still
  needs it to unkey a radio with PTT by CAT.
- ``OwnedRadio`` opens the radio's serial port as the gateway owns it, relays
  it to a pseudo-terminal, on Windows to a TCP address, starts ``rigctld`` on
  that and switches off
  Hamlib's PTT cache (a setting of ``rigctld``, not of the radio), so that PTT
  is read back from the radio (decision 0088).
- ``check_connection`` is the setup wizard's connection test. It sends only
  read commands: none that keys the radio or changes a setting.

**The port and its lines belong to the gateway** (``port.py``). ``rigctld``
opens only the pseudo-terminal the relay offers, so its own opening, its pause
before setting the lines and its clearing of ``HUPCL`` touch nothing real, and
the command sets no lines. PTT on RTS or DTR is keyed by the gateway on the real
port; ``rigctld`` is still told PTT by CAT (``-P RIG``) for every method except
VOX, because the backend's own reading of the radio's transmit state is then
the PTT readback, while with ``-P NONE`` Hamlib answers only from its cache.

rigctld listens on 127.0.0.1 only. No command here keys the radio: keying is
``ptt.py``'s, under the transmit controller, and the connection manager is
``station.py``'s (T5.8).
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import os
import shutil
import signal
import socket
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

from pyrsos.gateway.radio import hamlib
from pyrsos.gateway.radio.hamlib import INSTALL, RIGCTLD
from pyrsos.gateway.radio.port import (
    Lines,
    Port,
    PortAbsent,
    PortError,
    PortRelay,
    Relay,
    SerialPort,
)

LOOPBACK = "127.0.0.1"

_PR_SET_PDEATHSIG = 1  # prctl(2)
_NO_WINDOW = 0x0800_0000  # Windows: no console, so no Ctrl-C from the gateway's either
_prctl = ctypes.CDLL(None, use_errno=True).prctl if sys.platform == "linux" else None


# macOS has no such signal. There a shell starts rigctld and waits for it, with a pipe from
# the gateway as its input: when the gateway ends, however it does, the pipe closes, and the
# shell's second half ends rigctld. SIGTERM to the shell ends rigctld first, and the shell
# ends with its status. All of them are in a session of their own, so that none is left when
# the gateway stops rigctld, even if something killed the shell alone.
_WATCHED = sys.platform == "darwin"
_WATCH = """
exec 3<&0
"$@" </dev/null 3<&- & radio=$!
(read -r _ <&3; kill -9 "$radio") & watch=$!
trap 'kill "$radio"' TERM
wait "$radio"; status=$?
while kill -0 "$radio" 2>/dev/null; do wait "$radio"; status=$?; done
kill "$watch" 2>/dev/null
exit "$status"
"""


def _watched(args: list[str]) -> list[str]:
    if shutil.which(args[0]) is None:
        raise FileNotFoundError(args[0])  # the shell would only say so
    return ["/bin/sh", "-c", _WATCH, "rigctld", *args]


def _ends_with(parent: int) -> Callable[[], None] | None:
    """What the new process runs before ``rigctld``: on Linux, asks the kernel
    for SIGTERM when its parent dies, and ends at once if the parent died
    before the request was made. Resolved before the fork, so that the child
    runs only a system call and a comparison. The kernel watches the thread
    that started the process: here the event loop's, which lives as long as
    the gateway."""
    prctl = _prctl
    if prctl is None:
        return None

    def ask() -> None:
        prctl(_PR_SET_PDEATHSIG, signal.SIGTERM)
        if os.getppid() != parent:
            os._exit(1)

    return ask


# Hamlib's backends wait about a second per try and retry three times, so rigctld
# can take about four seconds to report a radio that does not answer; the client
# waits longer than that before it gives up on an answer.
COMMAND_TIMEOUT_S = 10.0
STOP_S = 5.0  # for rigctld to end when it is asked to
# rigctld's PTT type per station PTT method: lines are keyed by the gateway, and
# PTT by CAT gives rigctld the backend's own readback of the transmit state.
PTT_TYPES = {"cat": "RIG", "rts": "RIG", "dtr": "RIG", "vox": "NONE"}


class RigctldError(Exception):
    """rigctld could not be started, did not answer, or refused a command.
    ``code`` is Hamlib's error number for a refused command (``RPRT -n``)."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class RadioAbsent(RigctldError):
    """The radio's port is not there: its USB is not connected."""


@dataclass(frozen=True, slots=True)
class RigctldSettings:
    hamlib_model: int
    device: str  # what rigctld opens: the relay's pseudo-terminal, for a serial model
    ptt: str  # the station's PTT method: cat, rts, dtr or vox
    serial_speed: int | None = None  # None: Hamlib's default for the model
    port: int = 4532
    serial: bool = True  # False for a model Hamlib does not reach over a serial port


def command(settings: RigctldSettings, program: str = RIGCTLD) -> list[str]:
    """The rigctld command line for these settings. No lines are set: the
    pseudo-terminal has none, and the real port's belong to the gateway."""
    args = [
        program,
        "-m",
        str(settings.hamlib_model),
        "-r",
        settings.device,
        "-P",
        PTT_TYPES[settings.ptt],
        "-T",
        LOOPBACK,
        "-t",
        str(settings.port),
    ]
    if settings.serial and settings.serial_speed is not None:
        args += ["-s", str(settings.serial_speed)]
    return args


def free_port() -> int:
    """A TCP port free on the loopback address at the moment of asking."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((LOOPBACK, 0))
        port: int = s.getsockname()[1]
        return port


class RigctldClient:
    """One connection to rigctld, extended protocol: every answer ends with
    ``RPRT n``, and n is 0 or a negative Hamlib error number."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        timeout_s: float,
        port: int | None = None,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._timeout_s = timeout_s
        self._lock = asyncio.Lock()
        self.closed = False
        self.port = port  # rigctld's, so a closed connection can be replaced
        self.timeout_s = timeout_s

    @classmethod
    async def connect(
        cls, port: int, timeout_s: float = COMMAND_TIMEOUT_S, connect_timeout_s: float = 1.0
    ) -> RigctldClient:
        """A connection to rigctld; ``timeout_s`` bounds each command's answer."""
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(LOOPBACK, port), connect_timeout_s
            )
        except (OSError, TimeoutError) as e:
            raise RigctldError(f"rigctld on port {port} does not accept connections: {e}") from e
        return cls(reader, writer, timeout_s, port)

    async def command(self, name: str, *args: str) -> dict[str, str]:
        """Sends ``\\name args`` and returns the answer's ``Key: value`` lines.
        A refusal raises RigctldError with its code; a timeout, a lost connection
        or a cancelled command closes the client, because the answers are then
        out of step."""
        async with self._lock:
            if self.closed:
                raise RigctldError("the rigctld connection is closed")
            line = " ".join(["+\\" + name, *args]) + "\n"
            values: dict[str, str] = {}
            try:
                self._writer.write(line.encode("ascii"))
                await asyncio.wait_for(self._writer.drain(), self._timeout_s)
                while True:
                    raw = await asyncio.wait_for(self._reader.readline(), self._timeout_s)
                    if not raw:
                        raise ConnectionError("rigctld closed the connection")
                    text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if text.startswith("RPRT"):
                        code = int(text.split()[1])
                        break
                    key, sep, value = text.partition(":")
                    if sep and key.strip() != name:
                        values[key.strip()] = value.strip()
            except (TimeoutError, OSError, ConnectionError, ValueError, IndexError) as e:
                await self.close()
                reason = "did not answer in time" if isinstance(e, TimeoutError) else str(e)
                raise RigctldError(f"rigctld {name}: {reason}") from e
            except BaseException:
                # Cancelled while the answer was still due: it would be read as the
                # next command's, so the connection is closed, without waiting.
                self.closed = True
                self._writer.close()
                raise
            if code != 0:
                raise RigctldError(f"rigctld {name} was refused (Hamlib error {code})", code)
            return values

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._writer.close()
        with contextlib.suppress(OSError, ConnectionError):
            await self._writer.wait_closed()


Spawn = Callable[..., Awaitable[asyncio.subprocess.Process]]


class RigctldProcess:
    """One rigctld process for one radio, on the loopback address."""

    def __init__(
        self,
        settings: RigctldSettings,
        program: str = RIGCTLD,
        start_timeout_s: float = 10.0,
        spawn: Spawn = asyncio.create_subprocess_exec,
    ) -> None:
        self.settings = settings
        self.program = program
        self.start_timeout_s = start_timeout_s
        self._spawn = spawn
        self._process: asyncio.subprocess.Process | None = None

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.returncode is None

    async def start(self) -> RigctldClient:
        """Starts rigctld and returns a connection once it answers; raises
        RigctldError, with rigctld's own last words when it stopped."""
        args = command(self.settings, hamlib.program(self.program))
        try:
            self._process = await self._spawn(
                *(_watched(args) if _WATCHED else args),
                stdin=asyncio.subprocess.PIPE if _WATCHED else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                preexec_fn=_ends_with(os.getpid()),
                start_new_session=True,
                creationflags=_NO_WINDOW if sys.platform == "win32" else 0,
            )
            if sys.platform == "win32":
                from pyrsos.gateway.radio.windows_job import ends_with_this_one

                ends_with_this_one(self._process.pid)
        except FileNotFoundError:
            raise RigctldError(f"{self.program} was not found: {INSTALL}") from None
        except OSError as e:
            raise RigctldError(f"{self.program} cannot be run: {e}") from None
        tries = max(1, int(self.start_timeout_s / 0.1))
        for _ in range(tries):
            if not self.running:
                raise RigctldError(f"rigctld stopped: {await self._last_words()}")
            try:
                return await RigctldClient.connect(self.settings.port, connect_timeout_s=1.0)
            except RigctldError:
                await asyncio.sleep(0.1)
        await self.stop()
        raise RigctldError(f"rigctld did not answer within {self.start_timeout_s:g} s")

    async def _last_words(self) -> str:
        process = self._process
        if process is None or process.stderr is None:
            return "no reason given"
        with contextlib.suppress(TimeoutError, OSError):
            text = (await asyncio.wait_for(process.stderr.read(), 2.0)).decode(errors="replace")
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            if lines:
                return lines[-1]
        return f"exit status {process.returncode}"

    async def stop(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if process.returncode is not None:
            self._end_all(process)
            return
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), STOP_S)
        except TimeoutError:
            self._end_all(process)
            await process.wait()

    def _end_all(self, process: asyncio.subprocess.Process) -> None:
        """Ends what is left at once. On macOS that may be rigctld without its shell; it holds
        the pipe of its last words, and waiting for the process would wait for it too."""
        with contextlib.suppress(OSError):  # as a rule nothing is left
            if process.stdin is None:
                process.kill()
            else:
                process.stdin.close()
                os.killpg(process.pid, signal.SIGKILL)


@dataclass(frozen=True, slots=True)
class RadioSettings:
    """The station's radio as the gateway reaches it."""

    hamlib_model: int
    device: str  # the radio's serial port, as the station file names it
    ptt: str  # cat, rts, dtr or vox
    serial_speed: int | None  # the CAT rate; required for a serial model
    hardware_handshake: bool = False  # from the model's capabilities
    serial: bool = True  # False for a model Hamlib does not reach over a serial port
    device_name: str | None = None  # finds the port where Windows has renumbered it


def _port_and_relay(
    s: RadioSettings, speed: int, lines: Lines | None, on_lost: Callable[[str], None] | None
) -> tuple[Port, PortRelay]:
    if sys.platform == "win32":
        from pyrsos.gateway.radio.windows_port import ComPort, TcpRelay

        com = ComPort(s.device, speed, s.hardware_handshake, lines, s.device_name)
        return com, TcpRelay(com, on_lost)
    port = SerialPort(s.device, speed, s.hardware_handshake, lines)
    return port, Relay(port, on_lost)


class OwnedRadio:
    """The radio's port owned by the gateway, relayed to ``rigctld`` (decision 0087).

    ``start`` opens the port with its lines low (on Linux with ``HUPCL`` set), starts
    the relay and then ``rigctld`` on the relay; if it fails or is
    cancelled it stops what it started. ``stop`` undoes it in the opposite order,
    and closing the port lowers its lines. A model that is
    not reached over a serial port gets ``rigctld`` alone."""

    def __init__(
        self,
        settings: RadioSettings,
        on_lost: Callable[[str], None] | None = None,
        lines: Lines | None = None,
        program: str = RIGCTLD,
    ) -> None:
        self.settings = settings
        self.on_lost = on_lost
        self._lines = lines
        self._program = program
        self.port: Port | None = None
        self.relay: PortRelay | None = None
        self.process: RigctldProcess | None = None
        self._device = settings.device  # what rigctld opens: the relay's, for a serial port

    async def start(self) -> RigctldClient:
        try:
            self.open()
            return await self.start_rigctld()
        except BaseException:
            # A failure or a cancellation: what was started is stopped, the port
            # closed (its lines drop) and rigctld ended, before it goes on.
            await self.stop()
            raise

    def present(self) -> bool:
        """Whether the radio's port is there, asked without opening it."""
        s = self.settings
        return not s.serial or _port_and_relay(s, s.serial_speed or 0, None, None)[0].present()

    def open(self) -> None:
        """Opens the radio's port with its lines low and ``HUPCL`` set, and starts
        the relay rigctld will use; raises RigctldError, or RadioAbsent when the port is
        not there, leaving nothing open. A
        model not reached over a serial port has nothing to open."""
        s = self.settings
        if not s.serial:
            return
        if s.serial_speed is None:
            raise RigctldError("the CAT rate is needed to open the radio's port")
        port, relay = _port_and_relay(s, s.serial_speed, self._lines, self.on_lost)
        try:
            port.open()
            self._device = relay.start()
        except PortError as e:
            port.close()
            kind = RadioAbsent if isinstance(e, PortAbsent) else RigctldError
            raise kind(str(e)) from None
        self.port, self.relay = port, relay

    async def at_rate(self, speed: int) -> RigctldClient:
        """The radio at another CAT rate: ``rigctld`` is stopped, the open port
        set to ``speed`` and ``rigctld`` started again on the relay, which held
        its far end. The port stays open, so its lines do not move; finding a
        radio's rate never opens the port again (decision 0094). Raises
        RigctldError, leaving the port open for the next rate."""
        if self.port is None or self.relay is None:
            raise RigctldError("the radio's port is not open")
        process, self.process = self.process, None
        if process is not None:
            await process.stop()
        try:
            self.port.set_speed(speed)
        except PortError as e:
            raise RigctldError(str(e)) from None
        self.settings = replace(self.settings, serial_speed=speed)
        return await self.start_rigctld()

    async def start_rigctld(self) -> RigctldClient:
        """``rigctld`` on the open port's relay, or on the device itself for a
        model not reached over a serial port; stopped again if it fails."""
        s = self.settings
        process = RigctldProcess(
            RigctldSettings(
                s.hamlib_model, self._device, s.ptt, s.serial_speed, free_port(), s.serial
            ),
            program=self._program,
        )
        self.process = process
        try:
            client = await process.start()
        except BaseException:
            self.process = None
            await process.stop()
            raise
        # PTT is read back from the radio, never from Hamlib's cache (decision
        # 0088). A Hamlib without the setting refuses it; the readback's
        # settling period is longer than its default cache.
        try:
            await client.command("set_cache", "0")
        except RigctldError as e:
            if e.code is None:  # no answer: the connection is gone
                await client.close()
                raise
        return client

    async def stop(self) -> None:
        process, self.process = self.process, None
        if process is not None:
            await process.stop()
        relay, self.relay = self.relay, None
        if relay is not None:
            relay.stop()
        port, self.port = self.port, None
        if port is not None:
            port.close()


@dataclass(frozen=True, slots=True)
class ConnectionReport:
    ok: bool
    frequency_hz: int | None
    mode: str | None
    passband_hz: int | None
    ptt_keyed: bool | None  # None: the radio cannot report it
    info: str | None
    problems: tuple[str, ...]
    serial_speed: int | None = None  # the CAT rate the radio answered at, where it was found


async def check_connection(client: RigctldClient) -> ConnectionReport:
    """The setup wizard's connection test, read commands only. It passes only when
    the frequency answers and the PTT state can be read and reads released: a
    radio that cannot report its PTT state fails, because the transmit controller
    will need that readback (T5.8). The mode and the radio's own description are
    shown where given."""
    problems: list[str] = []
    frequency = mode = passband = keyed = info = None
    try:
        frequency = int(float((await client.command("get_freq"))["Frequency"]))
    except (RigctldError, KeyError, ValueError) as e:
        problems.append(f"the radio does not report its frequency: {e}")
    if not client.closed:
        with contextlib.suppress(RigctldError, KeyError, ValueError):
            answer = await client.command("get_mode")
            mode = answer["Mode"]
            passband = int(answer["Passband"])
    if not client.closed:
        try:
            keyed = (await client.command("get_ptt"))["PTT"] not in ("0", "")
        except (RigctldError, KeyError) as e:
            problems.append(f"the PTT state cannot be read: {e}")
        if keyed:
            problems.append("PTT reads keyed: release it on the radio before going on")
    if not client.closed:
        with contextlib.suppress(RigctldError, KeyError):
            text = (await client.command("get_info"))["Info"]
            # Hamlib answers "None" for a radio that gives no description.
            info = text if text not in ("", "None") else None
    return ConnectionReport(
        frequency is not None and keyed is False and not problems,
        frequency,
        mode,
        passband,
        keyed,
        info,
        tuple(problems),
    )


Health = Callable[[bool, str | None], None]  # healthy, and the reason when not


__all__ = [
    "LOOPBACK",
    "PTT_TYPES",
    "ConnectionReport",
    "OwnedRadio",
    "RigctldClient",
    "RigctldError",
    "RigctldProcess",
    "RigctldSettings",
    "RadioSettings",
    "check_connection",
    "command",
    "free_port",
]
