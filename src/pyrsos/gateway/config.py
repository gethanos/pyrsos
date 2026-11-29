# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station file: one declarative TOML file owned by the gateway (Guide 4.1;
decisions 0018 and 0052; T5.4).

The whole file is read and checked before anything else happens: a file that
cannot be read in full, has an unknown section or key, a missing value or a
value out of range stops the gateway before it opens any radio, audio device or
store, and every problem is reported at once, not only the first.

    [station]
    callsign = "SV1TEU"

    [radio]
    kind = "rigctld"                       # or "sim"
    model = "Icom IC-7300"
    ptt = "cat"                            # cat, rts, dtr, vox
    serial = { id = "/dev/serial/by-id/usb-Silicon_Labs_CP2102_IC-7300-if00", name = "IC-7300" }

    [audio]
    input = { id = "usb-0000:00:14.0-2", name = "USB Audio CODEC" }
    output = { id = "usb-0000:00:14.0-2", name = "USB Audio CODEC" }

    [tuner]
    kind = "none"                          # none, builtin, external
    tune_on_new_frequency = false

    [limits]
    duty_fraction = 0.5
    max_key_down_s = 30

    [store]
    path = "/var/lib/pyrsos/gateway.sqlite3"

    [log]
    path = "/var/log/pyrsos/gateway.log"
    json = false
    max_bytes = 10485760
    backups = 5

    [im]
    max_text = 4096

    [api]
    listen = "127.0.0.1"                   # anything else needs tls_cert and tls_key
    port = 8080
    submissions_per_minute = 20
    max_queued = 100

Relative paths are taken from the directory of the station file. On Windows, a path
that starts with / but names no drive is taken on the station file's drive, as
Windows itself reads it; forward slashes work on every platform.
"""

from __future__ import annotations

import ipaddress
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pyrsos.codec.callsign import is_canonical
from pyrsos.gateway.devices import DeviceRef


class ConfigError(Exception):
    """The station file cannot be used; ``problems`` lists every reason."""

    def __init__(self, path: Path, problems: list[str]) -> None:
        super().__init__(f"{path}: " + "; ".join(problems))
        self.path = path
        self.problems = problems


@dataclass(frozen=True, slots=True)
class RadioConfig:
    kind: str  # "rigctld" or "sim"
    model: str | None = None
    ptt: str = "cat"
    serial: DeviceRef | None = None


@dataclass(frozen=True, slots=True)
class AudioConfig:
    input: DeviceRef | None = None
    output: DeviceRef | None = None


@dataclass(frozen=True, slots=True)
class TunerConfig:
    kind: str = "none"
    tune_on_new_frequency: bool = False


@dataclass(frozen=True, slots=True)
class LimitsConfig:
    duty_fraction: float = 0.5
    max_key_down_s: int = 30


@dataclass(frozen=True, slots=True)
class LogConfig:
    path: Path | None = None
    json: bool = False
    max_bytes: int = 10 * 1024 * 1024
    backups: int = 5


@dataclass(frozen=True, slots=True)
class ApiConfig:
    listen: str = "127.0.0.1"  # spec 13.2: localhost unless configured otherwise
    port: int = 8080
    tls_cert: Path | None = None
    tls_key: Path | None = None
    submissions_per_minute: int = 20  # per client (spec 13.2)
    max_queued: int = 100  # open messages per client (spec 13.2)


@dataclass(frozen=True, slots=True)
class GatewayConfig:
    callsign: str
    radio: RadioConfig
    store_path: Path
    audio: AudioConfig = field(default_factory=AudioConfig)
    tuner: TunerConfig = field(default_factory=TunerConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    log: LogConfig = field(default_factory=LogConfig)
    im_max_text: int = 4096
    api: ApiConfig = field(default_factory=ApiConfig)
    source: Path | None = None


# section -> allowed keys; every other section or key is an error
_KEYS: dict[str, set[str]] = {
    "station": {"callsign"},
    "radio": {"kind", "model", "ptt", "serial"},
    "audio": {"input", "output"},
    "tuner": {"kind", "tune_on_new_frequency"},
    "limits": {"duty_fraction", "max_key_down_s"},
    "store": {"path"},
    "log": {"path", "json", "max_bytes", "backups"},
    "im": {"max_text"},
    "api": {"listen", "port", "tls_cert", "tls_key", "submissions_per_minute", "max_queued"},
}
_REQUIRED = {"station", "radio", "store"}


class _Reader:
    """Collects every problem instead of stopping at the first."""

    def __init__(self, data: Mapping[str, Any], base: Path) -> None:
        self.data = data
        self.base = base
        self.problems: list[str] = []

    def section(self, name: str) -> Mapping[str, Any]:
        value = self.data.get(name, {})
        if not isinstance(value, Mapping):
            self.problems.append(f"[{name}] must be a table")
            return {}
        return value

    def get(
        self, section: str, key: str, kind: type, default: Any = None, required: bool = False
    ) -> Any:
        table = self.section(section)
        if key not in table:
            if required:
                self.problems.append(f"{section}.{key} is missing")
            return default
        value = table[key]
        if kind is float and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            self.problems.append(f"{section}.{key} must be {kind.__name__}, not {value!r}")
            return default
        return value

    def choice(self, section: str, key: str, options: set[str], default: str) -> str:
        value: str = self.get(section, key, str, default)
        if value not in options:
            self.problems.append(f"{section}.{key} must be one of {sorted(options)}, not {value!r}")
        return value

    def number(
        self, section: str, key: str, kind: type, low: float, high: float, default: Any
    ) -> Any:
        value = self.get(section, key, kind, default)
        if not low <= value <= high:
            self.problems.append(f"{section}.{key} must be {low} to {high}, not {value}")
        return value

    def path(self, section: str, key: str, required: bool = False) -> Path | None:
        value = self.get(section, key, str, None, required)
        if value is None:
            return None
        path = Path(value).expanduser()
        return path if path.is_absolute() else self.base / path

    def device(self, section: str, key: str) -> DeviceRef | None:
        value = self.section(section).get(key)
        if value is None:
            return None
        if not isinstance(value, Mapping) or set(value) - {"id", "name"} or "id" not in value:
            self.problems.append(f"{section}.{key} must be {{ id = ..., name = ... }}")
            return None
        if not all(isinstance(v, str) and v for v in value.values()):
            self.problems.append(f"{section}.{key}: id and name must be non-empty text")
            return None
        return DeviceRef(value["id"], value.get("name"))


def load_config(path: str | Path) -> GatewayConfig:
    """Reads and checks the whole station file; raises ConfigError listing every
    problem. Nothing is opened: no device, no store, no log file."""
    source = Path(path)
    try:
        data = tomllib.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(source, [f"cannot be read in full: {e}"]) from None
    r = _Reader(data, source.parent.resolve())
    for name in sorted(set(data) - set(_KEYS)):
        r.problems.append(f"unknown section [{name}]")
    for name in sorted(_REQUIRED - set(data)):
        r.problems.append(f"section [{name}] is missing")
    for name, keys in _KEYS.items():
        table = data.get(name)
        if isinstance(table, Mapping):
            for key in sorted(set(table) - keys):
                r.problems.append(f"unknown key {name}.{key}")

    callsign: str = r.get("station", "callsign", str, "", required=True)
    if callsign and not is_canonical(callsign):
        r.problems.append(f"station.callsign {callsign!r} is not a valid wire callsign (spec 4.1)")
    kind = r.choice("radio", "kind", {"rigctld", "sim"}, "rigctld")
    radio = RadioConfig(
        kind,
        r.get("radio", "model", str),
        r.choice("radio", "ptt", {"cat", "rts", "dtr", "vox"}, "cat"),
        r.device("radio", "serial"),
    )
    if kind == "rigctld" and radio.serial is None:
        r.problems.append("radio.serial is required for a rigctld radio")
    if kind == "rigctld" and radio.model is None:
        r.problems.append("radio.model is required for a rigctld radio")
    audio = AudioConfig(r.device("audio", "input"), r.device("audio", "output"))
    tuner = TunerConfig(
        r.choice("tuner", "kind", {"none", "builtin", "external"}, "none"),
        r.get("tuner", "tune_on_new_frequency", bool, False),
    )
    # The schema is ready, but tuner control comes with station setup (T5.8). Until
    # then a tuner setting would look active and do nothing, so it is refused
    # rather than ignored (decision 0079).
    if tuner.kind != "none" or tuner.tune_on_new_frequency:
        r.problems.append(
            "tuner control is not available yet (station setup, T5.8): "
            'use tuner.kind = "none" and tuner.tune_on_new_frequency = false'
        )
    limits = LimitsConfig(
        r.number("limits", "duty_fraction", float, 0.01, 1.0, 0.5),
        r.number("limits", "max_key_down_s", int, 1, 600, 30),
    )
    store_path = r.path("store", "path", required=True)
    log = LogConfig(
        r.path("log", "path"),
        r.get("log", "json", bool, False),
        r.number("log", "max_bytes", int, 65_536, 1 << 31, 10 * 1024 * 1024),
        r.number("log", "backups", int, 0, 100, 5),
    )
    max_text = r.number("im", "max_text", int, 1, 4096, 4096)
    api = ApiConfig(
        r.get("api", "listen", str, "127.0.0.1"),
        r.number("api", "port", int, 1, 65535, 8080),
        r.path("api", "tls_cert"),
        r.path("api", "tls_key"),
        r.number("api", "submissions_per_minute", int, 1, 600, 20),
        r.number("api", "max_queued", int, 1, 10_000, 100),
    )
    if not _loopback(api.listen) and (api.tls_cert is None or api.tls_key is None):
        # Spec 13.2: remote access needs explicit configuration, TLS and authentication.
        r.problems.append(
            f"api.listen {api.listen!r} is not local: api.tls_cert and api.tls_key are required"
        )
    if r.problems:
        raise ConfigError(source, r.problems)
    assert store_path is not None
    return GatewayConfig(
        callsign, radio, store_path, audio, tuner, limits, log, max_text, api, source
    )


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"
