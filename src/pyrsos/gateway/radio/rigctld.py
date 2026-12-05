# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio through Hamlib's ``rigctld`` (Guide 4.1; decision 0085).

- ``command`` builds the ``rigctld`` command line for a station's radio.
- ``RigctldClient`` speaks rigctld's extended protocol over TCP, every read
  bounded by a timeout, because some commands never answer.
- ``RigctldProcess`` starts one ``rigctld`` on the loopback address and waits
  until it answers.
- ``RadioLink`` is the connection manager: it keeps ``rigctld`` running,
  checks the radio at an interval and restarts it after a failure, with a
  growing pause, and reports every change of health.
- ``check_connection`` is the setup wizard's connection test. It sends only
  read commands: none that keys the radio or changes a setting.

**Serial lines.** Linux raises RTS and DTR when a serial port opens. Hamlib
drops the PTT line itself and leaves the other lines to its ``rts_state`` and
``dtr_state`` settings, so the command holds every line that is not the PTT line
low: an interface that keys the radio on RTS (a Digirig, say) would otherwise
transmit as soon as the port opens. RTS is left alone where the model uses
hardware handshake, because there it is a flow-control line and Hamlib refuses to
set it.

Hamlib can lower the lines only after the port is open, so an interface keyed by
RTS or DTR can still key the radio for a moment each time rigctld opens the port.
No setting here prevents that; the setup wizard warns the operator before its
connection test (decision 0085).

rigctld listens on 127.0.0.1 only. No command here keys the radio; the transmit
controller that does comes with T5.8.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pyrsos.gateway.radio.hamlib import INSTALL, RIGCTLD

LOOPBACK = "127.0.0.1"
PTT_TYPES = {"cat": "RIG", "rts": "RTS", "dtr": "DTR", "vox": "NONE"}


class RigctldError(Exception):
    """rigctld could not be started, did not answer, or refused a command.
    ``code`` is Hamlib's error number for a refused command (``RPRT -n``)."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class RigctldSettings:
    hamlib_model: int
    device: str  # the serial device rigctld opens
    ptt: str  # cat, rts, dtr or vox
    serial_speed: int | None = None  # None: Hamlib's default for the model
    hardware_handshake: bool = False  # from the model's capabilities
    port: int = 4532
    serial: bool = True  # False for a model Hamlib does not reach over a serial port


def command(settings: RigctldSettings, program: str = RIGCTLD) -> list[str]:
    """The rigctld command line for these settings."""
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
    if not settings.serial:
        return args  # no serial port: no rate and no lines to set
    if settings.serial_speed is not None:
        args += ["-s", str(settings.serial_speed)]
    # Every line that is not the PTT line stays low (see the module docstring).
    if settings.ptt != "dtr":
        args += ["-C", "dtr_state=OFF"]
    if settings.ptt != "rts" and not settings.hardware_handshake:
        args += ["-C", "rts_state=OFF"]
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
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, timeout_s: float
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._timeout_s = timeout_s
        self._lock = asyncio.Lock()
        self.closed = False

    @classmethod
    async def connect(cls, port: int, timeout_s: float = 3.0) -> RigctldClient:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(LOOPBACK, port), timeout_s
            )
        except (OSError, TimeoutError) as e:
            raise RigctldError(f"rigctld on port {port} does not accept connections: {e}") from e
        return cls(reader, writer, timeout_s)

    async def command(self, name: str, *args: str) -> dict[str, str]:
        """Sends ``\\name args`` and returns the answer's ``Key: value`` lines.
        A refusal raises RigctldError with its code; a timeout or a lost
        connection closes the client, because the answers are then out of step."""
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
        args = command(self.settings, self.program)
        try:
            self._process = await self._spawn(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError:
            raise RigctldError(f"{self.program} was not found: {INSTALL}") from None
        except OSError as e:
            raise RigctldError(f"{self.program} cannot be run: {e}") from None
        tries = max(1, int(self.start_timeout_s / 0.1))
        for _ in range(tries):
            if not self.running:
                raise RigctldError(f"rigctld stopped: {await self._last_words()}")
            try:
                return await RigctldClient.connect(self.settings.port, 1.0)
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
        if process is None or process.returncode is not None:
            return
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), 5.0)
        except TimeoutError:
            process.kill()
            await process.wait()


@dataclass(frozen=True, slots=True)
class ConnectionReport:
    ok: bool
    frequency_hz: int | None
    mode: str | None
    passband_hz: int | None
    ptt_keyed: bool | None  # None: the radio cannot report it
    info: str | None
    problems: tuple[str, ...]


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


class RadioLink:
    """The connection manager (Guide 4.1): keeps rigctld running, reads the PTT
    state every ``interval_s`` as a check that the radio answers, and after a
    failure stops rigctld and starts it again after a pause that doubles up to
    ``max_pause_s``. Each change of health is reported once, for the transmit
    controller and the radio events (T5.8)."""

    def __init__(
        self,
        process: RigctldProcess,
        on_health: Health,
        interval_s: float = 2.0,
        first_pause_s: float = 1.0,
        max_pause_s: float = 30.0,
    ) -> None:
        self.process = process
        self.on_health = on_health
        self.interval_s = interval_s
        self.first_pause_s = first_pause_s
        self.max_pause_s = max_pause_s
        self.client: RigctldClient | None = None
        self.healthy: bool | None = None
        self.restarts = 0

    def _report(self, healthy: bool, reason: str | None) -> None:
        if healthy != self.healthy:
            self.healthy = healthy
            self.on_health(healthy, reason)

    async def run(self) -> None:
        """Runs until cancelled; rigctld is stopped on the way out."""
        pause = self.first_pause_s
        try:
            while True:
                try:
                    self.client = await self.process.start()
                    while True:
                        await self.client.command("get_ptt")
                        self._report(True, None)
                        pause = self.first_pause_s
                        await asyncio.sleep(self.interval_s)
                except RigctldError as e:
                    self._report(False, str(e))
                await self._drop()
                self.restarts += 1
                await asyncio.sleep(pause)
                pause = min(pause * 2, self.max_pause_s)
        finally:
            await self._drop()

    async def _drop(self) -> None:
        client, self.client = self.client, None
        if client is not None:
            await client.close()
        await self.process.stop()


__all__ = [
    "LOOPBACK",
    "PTT_TYPES",
    "ConnectionReport",
    "RadioLink",
    "RigctldClient",
    "RigctldError",
    "RigctldProcess",
    "RigctldSettings",
    "check_connection",
    "command",
    "free_port",
]
