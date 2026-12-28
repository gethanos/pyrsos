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
    model = "icom-ic7300"                  # a radio profile (radio/profiles/)
    ptt = "rts"                            # cat, rts, dtr, vox; the profile's when left out
    serial = { id = "/dev/serial/by-id/usb-Silicon_Labs_CP2102_IC-7300-if00", name = "IC-7300" }

    [audio]
    input = { id = "usb-1-2.2", name = "CODEC" }
    output = { id = "usb-1-2.2", name = "CODEC" }

    [tuner]
    kind = "auto"                          # auto, none, builtin, external
    tune_on_new_frequency = false

    [modem]
    kind = "datac"                         # none, datac
    accept_calls = false                   # true: answer every call without asking
    radio_mode = "auto"                    # auto, PKTUSB, USB, keep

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
    record = true                          # sent and heard, beside the store

    [im]
    max_text = 4096

    [api]
    listen = "127.0.0.1"                   # beyond a local network, with tls_cert and tls_key
    port = 8080
    submissions_per_minute = 20
    max_queued = 100

A radio without a profile is written with ``hamlib_model``, its Hamlib model
number, in place of ``model``, and its PTT method stated (decision 0084).
``radio.rts_keys_transmitter = false`` states that the interface on the CAT
port does not key the transmitter on RTS; a model with hardware handshake whose
USB identity does not name the radio is not opened without it (decision 0085).
``radio.serial_speed`` sets the CAT rate; left out, it is the profile's, or
Hamlib's default for the model. The
duty-cycle fraction is the profile's unless ``[limits]`` sets one.

An operator may ask the gateway to start the radio's own tuner (spec 13.2), on a radio
reached through ``rigctld`` whose tuner Hamlib can start, on the frequency he names.
``tuner.kind = "none"`` refuses it, and with ``"builtin"`` the gateway does not start on a
radio without such a tuner (decision 0134). ``tuner.bands``, which older files have, no
longer has an effect.
External tuners and ``tune_on_new_frequency`` are refused (decision 0090).

``modem.kind = "datac"`` runs the Pyrsos-DATAC modem on the sound card of
``[audio]`` (decision 0119), on a radio reached through ``rigctld``. The station
works on the frequency the operator chooses while the gateway runs, and transmits
nowhere else. When he does, the gateway sets the radio's mode for the modem and reads it
back (decision 0132): ``radio_mode = "auto"`` takes the radio's data mode, PKTUSB in
Hamlib's names, or USB for a model without one. ``"USB"`` is for a sound card on a radio
that takes sound from it only there, and ``"keep"`` leaves the mode as it is.

``modem.qsy = true`` lets a session move to another frequency (spec 12, decision 0133);
it is off unless the operator turns it on. ``modem.qsy_ranges``, a list of ``[low, high]``
in Hz, says where another station may ask this one to move: the whole signal must fit in
one range, and the calling frequency must be in the same one. Without ranges, only the
moves that this station's operator asks for are made.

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
from pyrsos.gateway.radio.profiles import (
    PTT_METHODS,
    SERIAL_SPEEDS,
    ProfileError,
    RadioProfile,
    load_profiles,
)


class ConfigError(Exception):
    """The station file cannot be used; ``problems`` lists every reason."""

    def __init__(self, path: Path, problems: list[str]) -> None:
        super().__init__(f"{path}: " + "; ".join(problems))
        self.path = path
        self.problems = problems


@dataclass(frozen=True, slots=True)
class RadioConfig:
    kind: str  # "rigctld" or "sim"
    model: str | None = None  # a radio profile ID for rigctld; free text for sim
    ptt: str = "cat"
    serial: DeviceRef | None = None
    hamlib_model: int | None = None  # the profile's, or the file's for a radio without one
    profile: RadioProfile | None = None
    serial_speed: int | None = None  # the file's, else the profile's; None: Hamlib's default
    # The operator's statement about the interface on the CAT port: False, its RTS
    # does not key the transmitter; None, not stated (decision 0085, point 12).
    rts_keys_transmitter: bool | None = None


@dataclass(frozen=True, slots=True)
class AudioConfig:
    input: DeviceRef | None = None
    output: DeviceRef | None = None


@dataclass(frozen=True, slots=True)
class TunerConfig:
    kind: str = "auto"
    tune_on_new_frequency: bool = False


@dataclass(frozen=True, slots=True)
class ModemConfig:
    kind: str = "none"
    accept_calls: bool = False
    radio_mode: str = "auto"  # what the operator's choice of a frequency sets
    qsy: bool = False  # sessions may move to another frequency (decision 0133)
    qsy_ranges: tuple[tuple[int, int], ...] = ()  # where another station may propose, Hz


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
    record: bool = True  # what the station sends and hears, beside its store (decision 0147)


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
    notes: tuple[str, ...] = ()  # settings that no longer do anything, for the log
    modem: ModemConfig = field(default_factory=ModemConfig)


# section -> allowed keys; every other section or key is an error
_KEYS: dict[str, set[str]] = {
    "station": {"callsign"},
    "radio": {
        "kind",
        "model",
        "hamlib_model",
        "ptt",
        "serial",
        "serial_speed",
        "rts_keys_transmitter",
    },
    "audio": {"input", "output"},
    "tuner": {"kind", "tune_on_new_frequency", "bands"},
    "modem": {"kind", "accept_calls", "radio_mode", "qsy", "qsy_ranges"},
    "limits": {"duty_fraction", "max_key_down_s"},
    "store": {"path"},
    "log": {"path", "json", "max_bytes", "backups", "record"},
    "im": {"max_text"},
    "api": {"listen", "port", "tls_cert", "tls_key", "submissions_per_minute", "max_queued"},
}
_REQUIRED = {"station", "radio", "store"}
PTT = set(PTT_METHODS)
RADIO_MODES = {"auto", "PKTUSB", "USB", "keep"}
# Holds the longest transmission, three narrow bursts, and what the sound card needs around it.
MODEM_KEY_DOWN_S = 17


class _Reader:
    """Collects every problem instead of stopping at the first."""

    def __init__(self, data: Mapping[str, Any], base: Path) -> None:
        self.data = data
        self.base = base
        self.problems: list[str] = []
        self.notes: list[str] = []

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


def load_config(
    path: str | Path, profiles: Mapping[str, RadioProfile] | None = None
) -> GatewayConfig:
    """Reads and checks the whole station file; raises ConfigError listing every
    problem. Nothing is opened: no device, no store, no log file. ``profiles``
    are the radio profiles to resolve ``radio.model`` against, by default the
    ones shipped with the gateway."""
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
    given = r.section("station").get("callsign")
    if given == callsign and not is_canonical(callsign):
        r.problems.append(f"station.callsign {callsign!r} is not a valid wire callsign (spec 4.1)")
    radio = _radio(r, profiles)
    audio = AudioConfig(r.device("audio", "input"), r.device("audio", "output"))
    tuner = _tuner(r, radio)
    duty = r.number("limits", "duty_fraction", float, 0.01, 1.0, 0.5)
    if "duty_fraction" not in r.section("limits") and radio.profile is not None:
        duty = radio.profile.duty_fraction  # spec 13.3: the fraction per radio profile
    limits = LimitsConfig(duty, r.number("limits", "max_key_down_s", int, 1, 600, 30))
    modem = _modem(r, radio, audio, limits)
    store_path = r.path("store", "path", required=True)
    log = LogConfig(
        r.path("log", "path"),
        r.get("log", "json", bool, False),
        r.number("log", "max_bytes", int, 65_536, 1 << 31, 10 * 1024 * 1024),
        r.number("log", "backups", int, 0, 100, 5),
        r.get("log", "record", bool, True),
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
    if (api.tls_cert is None) != (api.tls_key is None):
        r.problems.append("api.tls_cert and api.tls_key go together")
    if r.problems:
        raise ConfigError(source, r.problems)
    assert store_path is not None
    return GatewayConfig(
        callsign,
        radio,
        store_path,
        audio,
        tuner,
        limits,
        log,
        max_text,
        api,
        source,
        tuple(r.notes),
        modem,
    )


def _modem(r: _Reader, radio: RadioConfig, audio: AudioConfig, limits: LimitsConfig) -> ModemConfig:
    """The [modem] section (decision 0119)."""
    kind = r.choice("modem", "kind", {"none", "datac"}, "none")
    accept = r.get("modem", "accept_calls", bool, False)
    mode = r.choice("modem", "radio_mode", RADIO_MODES, "auto")
    qsy = r.get("modem", "qsy", bool, False)
    ranges = _qsy_ranges(r)
    if ranges and not qsy:
        r.problems.append("modem.qsy_ranges has no effect without modem.qsy = true")
    if kind != "none":
        if radio.kind != "rigctld":
            r.problems.append(f'modem.kind "{kind}" needs a radio reached through rigctld')
        if audio.input is None or audio.output is None:
            r.problems.append(
                f'modem.kind "{kind}" needs the radio\'s sound card: audio.input and audio.output'
            )
        if limits.max_key_down_s < MODEM_KEY_DOWN_S:
            r.problems.append(
                f"limits.max_key_down_s must be at least {MODEM_KEY_DOWN_S} with a modem: its"
                " longest transmission would never be sent"
            )
    return ModemConfig(kind, accept, mode, qsy, ranges)


def _qsy_ranges(r: _Reader) -> tuple[tuple[int, int], ...]:
    given = r.section("modem").get("qsy_ranges", [])
    if not isinstance(given, list) or not all(map(_is_range, given)):
        r.problems.append(
            "modem.qsy_ranges must be a list of [low, high] in Hz, such as [[14110000, 14120000]]"
        )
        return ()
    return tuple((low, high) for low, high in given)


def _is_range(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(type(edge) is int for edge in value)
        and 0 < value[0] < value[1]
    )


def _tuner(r: _Reader, radio: RadioConfig) -> TunerConfig:
    """The [tuner] section. The radio's own tuner is started over the radio's CAT link
    (decision 0090); what the gateway cannot do is refused rather than ignored, so
    that no setting looks active and does nothing (decision 0079)."""
    kind = r.choice("tuner", "kind", {"auto", "none", "builtin", "external"}, "auto")
    automatic = r.get("tuner", "tune_on_new_frequency", bool, False)
    if "bands" in r.section("tuner"):
        r.notes.append(
            "tuner.bands has no effect any more: a tune transmits on the frequency the operator"
            " asks for (decision 0119)"
        )
    if kind == "external":
        r.problems.append('tuner.kind "external" is not supported yet: use "auto" or "none"')
    if automatic:
        r.problems.append(
            "tuner.tune_on_new_frequency is not supported: a tune starts only on the"
            " operator's request (decision 0090)"
        )
    if kind == "builtin" and radio.kind != "rigctld":
        r.problems.append('tuner.kind "builtin" needs a radio reached through rigctld')
    return TunerConfig(kind, automatic)


def _radio(r: _Reader, profiles: Mapping[str, RadioProfile] | None) -> RadioConfig:
    """The [radio] section. A rigctld radio names a profile in ``model``, or, for a
    radio without one, its Hamlib model in ``hamlib_model`` (decision 0084)."""
    kind = r.choice("radio", "kind", {"rigctld", "sim"}, "rigctld")
    model: str | None = r.get("radio", "model", str)
    hamlib: int | None = r.get("radio", "hamlib_model", int)
    serial = r.device("radio", "serial")
    table = r.section("radio")
    if kind != "rigctld":
        if hamlib is not None:
            r.problems.append("radio.hamlib_model is only for a rigctld radio")
        return RadioConfig(kind, model, r.choice("radio", "ptt", PTT, "cat"), serial)
    if serial is None:
        r.problems.append("radio.serial is required for a rigctld radio")
    if hamlib is not None and not 1 <= hamlib <= 999_999:
        r.problems.append(f"radio.hamlib_model must be a Hamlib model number, not {hamlib}")
    if model is not None and hamlib is not None:
        r.problems.append(
            "radio.model and radio.hamlib_model: write one, a profile or a Hamlib model"
        )
    if model is None and hamlib is None:
        r.problems.append(
            "radio.model is required for a rigctld radio: a radio profile, "
            "or radio.hamlib_model for a radio without one"
        )
    profile = None
    if model is not None:
        if profiles is None:
            try:
                profiles = load_profiles()
            except ProfileError as e:
                r.problems.append(f"the radio profiles cannot be read: {e}")
                profiles = {}
        profile = profiles.get(model)
        if profile is None and profiles:
            r.problems.append(
                f"radio.model {model!r} is not a radio profile ({', '.join(sorted(profiles))}); "
                "for another radio write radio.hamlib_model and radio.ptt instead"
            )
    if profile is None and hamlib is not None and "ptt" not in table:
        r.problems.append("radio.ptt is required for a radio without a profile")
    ptt = r.choice("radio", "ptt", PTT, "cat" if profile is None else profile.ptt)
    speed: int | None = r.get("radio", "serial_speed", int)
    if speed is not None and speed not in SERIAL_SPEEDS:
        r.problems.append(f"radio.serial_speed must be one of {list(SERIAL_SPEEDS)}, not {speed}")
    rts_keys: bool | None = r.get("radio", "rts_keys_transmitter", bool)
    if profile is not None:
        hamlib = profile.hamlib_model
        speed = profile.serial_speed if speed is None else speed
    return RadioConfig(kind, model, ptt, serial, hamlib, profile, speed, rts_keys)


def loopback(host: str) -> bool:
    """Whether the API listens on this machine only."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"
