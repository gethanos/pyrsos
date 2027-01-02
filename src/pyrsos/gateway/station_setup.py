# SPDX-License-Identifier: AGPL-3.0-or-later
"""Station setup, shared by its front ends (Guide 4.1; decisions 0084, 0085,
0090 and 0094).

This module holds what setting up a station decides: the choices, their
defaults and checks, the confirmations asked before the radio's port is opened,
the connection test and the station file. The terminal wizard (``setup.py``)
and the setup endpoints of setup mode (``api/setup_mode.py``) are front ends on
it: each keeps only how it asks and shows, so a step added here is asked by both, and
the same choices write the same file.

A value that is not acceptable raises ``InvalidChoice``, which a front end
shows and asks again; ``SetupError`` stops setup with nothing written.
"""

from __future__ import annotations

import glob
import json
import os
import secrets
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path

from pyrsos.codec import valid_locator
from pyrsos.codec.callsign import is_canonical
from pyrsos.gateway.config import ConfigError, GatewayConfig, load_config
from pyrsos.gateway.radio.discovery import Discovery, RadioCandidate, SerialPort, SoundCard
from pyrsos.gateway.radio.hamlib import Hamlib, HamlibError, HamlibModel, ModelList, SerialCaps
from pyrsos.gateway.radio.port import Lines, PortError
from pyrsos.gateway.radio.profiles import PTT_METHODS, SERIAL_SPEEDS, RadioProfile
from pyrsos.gateway.radio.rigctld import (
    ConnectionReport,
    OwnedRadio,
    RadioSettings,
    RigctldClient,
    RigctldError,
    check_connection,
)

# No radio was tried with Pyrsos here: the operator confirms that before it transmits
# (decision 0182).
UNTESTED = sys.platform == "darwin"
STORE_NAME = "gateway.sqlite3"  # the store beside the station file, unless --store names another

PTT_CAT_NOTE = (
    "With PTT by CAT, the radio may stay in transmit if the gateway stops while it transmits:"
    " the gateway cannot guarantee that CAT PTT is released, and the radio's own transmit"
    " time-out timer, if it has one, may be what remains. If your interface keys the radio on"
    " RTS or DTR, choose that."
)
HUB_NOTE = (
    "The card was paired because it shares a USB hub with the radio's serial port. On some"
    " computers, a Raspberry Pi among them, every USB port shares one hub: check that this is"
    " the radio's sound card."
)
NO_CARD_NOTE = (
    "No sound card chosen: the station controls the radio and sends no messages. Run setup again"
    " once the radio's sound card is connected."
)
VOX_NOTE = (
    "With VOX the gateway cannot check that the radio stopped transmitting, so the modem stays off:"
    " choose PTT by CAT, RTS or DTR for messages."
)
NO_PROFILE_CHECKLIST = (
    "Turn on the radio's transmit time-out timer, if it has one: it ends a transmission even if"
    " the computer stops working"
)


class SetupError(Exception):
    """Setup stops; nothing was written."""


class InvalidChoice(ValueError):
    """A value setup cannot take; the front end says why and asks again."""


@dataclass
class Choices:
    callsign: str = ""
    locator: str | None = None  # where the station is, if the operator tells (decision 0171)
    device: str = ""
    device_name: str | None = None
    hamlib_model: int = 0
    profile: RadioProfile | None = None
    ptt: str = "cat"
    serial_speed: int | None = None
    audio: SoundCard | None = None
    modem: bool = False  # Pyrsos-DATAC on that sound card (decision 0132)
    checklist: list[str] = field(default_factory=list)
    caps: SerialCaps = field(default_factory=lambda: SerialCaps(True))
    own_usb: bool = False  # the USB identity names the radio: its own port, not an interface
    rts_keys_transmitter: bool | None = None  # the operator's statement (decision 0085)
    connected: bool = False  # the connection test passed


# ------------------------------------------------------------- the radio and its port


def radio_label(r: RadioCandidate, profiles: Mapping[str, RadioProfile]) -> str:
    what = r.usb.product_name or f"USB {r.usb.vendor}:{r.usb.product}"
    names = [profiles[m].name for m in r.models if m in profiles]
    audio = f", sound card {r.audio.name}" if r.audio else ", no sound card paired"
    return f"{what} at USB {r.usb.path}" + (f" ({', '.join(names)})" if names else "") + audio


def set_port(c: Choices, port: SerialPort) -> str | None:
    """The radio's CAT port; a note when its name may change."""
    c.device, c.device_name = port.id, port.name
    if not port.stable:
        return f"{port.id} has no stable name and may change when plugged in again."
    return None


def set_device(c: Choices, device: str) -> None:
    """A serial device given by hand."""
    if not device.strip():
        raise InvalidChoice("no serial device given")
    c.device, c.device_name = device.strip(), None


# ------------------------------------------------------------------------ the model


def suggested_profiles(
    candidate: RadioCandidate | None, profiles: Mapping[str, RadioProfile]
) -> list[RadioProfile]:
    return [profiles[m] for m in (candidate.models if candidate else ()) if m in profiles]


def profile_label(p: RadioProfile) -> str:
    return f"{p.name} ({'verified' if p.verified else 'unverified'} profile)"


def profile_state(p: RadioProfile) -> str:
    if p.verified:
        return f"verified by {', '.join(p.verified_by)} (docs/radios/{p.id}.md)"
    return "not yet verified on real hardware: its values are defaults"


def profiles_for_model(number: int, profiles: Mapping[str, RadioProfile]) -> list[RadioProfile]:
    return [p for p in profiles.values() if p.hamlib_model == number]


def set_model(
    c: Choices,
    models: ModelList,
    candidate: RadioCandidate | None,
    profile: RadioProfile | None = None,
    model: HamlibModel | None = None,
) -> None:
    """The radio's model: a profile, or a model of the installed Hamlib without
    one. Sets the model's checklist."""
    if profile is not None:
        if models.find(profile.hamlib_model) is None:
            raise SetupError(
                f"the installed Hamlib does not know model {profile.hamlib_model} "
                f"({profile.name}): update Hamlib"
            )
        c.profile, c.hamlib_model = profile, profile.hamlib_model
        c.own_usb = (
            candidate is not None
            and profile.id in candidate.models
            and profile.usb is not None
            and profile.usb.names_radio
        )
        c.checklist = list(profile.checklist)
        return
    if model is None:
        raise InvalidChoice("no model chosen")
    c.profile, c.hamlib_model, c.own_usb = None, model.number, False
    c.checklist = [NO_PROFILE_CHECKLIST]


# ------------------------------------------------------- PTT, CAT rate and sound card


def default_ptt(c: Choices, given: str | None = None) -> str:
    return given or (c.profile.ptt if c.profile else "cat")


def set_ptt(c: Choices, ptt: str) -> str | None:
    """The PTT method; with PTT by CAT, the note station setup gives (Guide 4,
    PTT release paths: a hardware PTT line is preferred)."""
    if ptt not in PTT_METHODS:
        raise InvalidChoice(f"One of {', '.join(PTT_METHODS)}.")
    c.ptt = ptt
    return PTT_CAT_NOTE if ptt == "cat" else None


def load_caps(c: Choices, hamlib: Hamlib) -> SerialCaps:
    try:
        c.caps = hamlib.caps(c.hamlib_model)
    except HamlibError as e:
        raise SetupError(str(e)) from None
    return c.caps


def default_rate(c: Choices, given: int | None = None) -> int | None:
    """The CAT rate to suggest; None for a model not reached over a serial port."""
    if not c.caps.serial:
        return None
    return given or (c.profile.serial_speed if c.profile else None) or c.caps.rate_max


def set_rate(c: Choices, rate: int | None) -> None:
    if not c.caps.serial:
        c.serial_speed = None
        return
    if rate not in SERIAL_SPEEDS:
        raise InvalidChoice(f"One of {', '.join(map(str, SERIAL_SPEEDS))}.")
    c.serial_speed = rate  # the connection test shows whether the radio is set to it


def paired_card(candidate: RadioCandidate | None) -> tuple[SoundCard | None, str | None]:
    """The sound card discovery paired with the radio, and a note when it was
    paired through a shared hub rather than the radio's own USB device."""
    if candidate is None or candidate.audio is None:
        return None, None
    card = candidate.audio
    return card, (HUB_NOTE if card.usb.path != candidate.usb.path else None)


def modem_missing() -> str | None:
    """What this computer lacks for the modem, and how to get it; None: nothing."""
    try:
        from pyrsos.adapters.datac.codec2 import Codec2, Codec2Error
    except ImportError:
        return "The modem needs one more part of Pyrsos: uv sync --extra gateway --extra modem"
    try:
        Codec2()
    except Codec2Error:
        return (
            "Pyrsos has no modem library for this computer yet. With a C compiler, build it with "
            "sh native/modem/build.sh ~/pyrsos-modem.so and set PYRSOS_CODEC2 to that file"
        )
    return None


def set_sound_card(
    c: Choices, card: SoundCard | None, missing: Callable[[], str | None] = modem_missing
) -> str | None:
    """The radio's sound card, and the modem on it: it is not a question, since the
    station has one modem to run (decision 0132). A note when there is none."""
    c.audio, c.modem = card, False
    if card is None:
        return NO_CARD_NOTE
    if not (card.playback and card.capture):
        return f"The sound card {card.name} cannot both play and capture, so the modem stays off."
    if c.ptt == "vox":
        return VOX_NOTE
    note = missing()
    if note is not None:
        return f"{note}. Then run setup again; until then the station sends no messages."
    c.modem = True
    return None


def check_callsign(text: str) -> str:
    callsign = text.strip().upper()
    if not is_canonical(callsign):
        raise InvalidChoice("Letters, digits and / only, as on the air.")
    return callsign


# --------------------------------------------- before the port opens, and the test


@dataclass(frozen=True)
class Confirmation:
    """A statement the operator must make before the gateway does something it
    cannot make safe on its own; it has no default. ``question`` is the terminal
    wizard's, ``statement`` the browser's checkbox, ``why`` the reason, one line."""

    key: str
    question: str
    statement: str
    why: str


LOAD_CONFIRMATION = Confirmation(
    "load_connected",
    "Is an antenna or a dummy load connected",
    "Antenna or dummy load connected",
    "The radio may transmit for a moment when the gateway connects to it.",
)
RTS_CONFIRMATION = Confirmation(
    "rts_does_not_key",
    "Is this a cable that does not key the radio on RTS",
    "This cable does not key the radio on RTS",
    "This model holds RTS high while its port is open: a cable that keys on RTS would"
    " transmit the whole time.",
)
DUMMY_LOAD_CONFIRMATION = Confirmation(
    "dummy_load",
    "Is a dummy load connected to the radio's antenna socket",
    "Dummy load connected, radio power set low",
    "The radio will transmit. Set its power low and connect a dummy load.",
)
"""The PTT test's own statement (decision 0089). Its carrier lasts seconds, so it
goes into a dummy load, never on the air through an antenna; the statement
before the port opens does not stand for it."""


def confirmations(c: Choices) -> list[Confirmation]:
    """What the operator must state before the port opens, in order (decisions
    0085, 0094). Opening a port raises RTS and DTR until the gateway lowers them:
    that keys the radio for a moment when PTT is on one of those lines, and may
    when the port is an interface's rather than the radio's own, since the
    gateway cannot see how an interface is wired. On macOS no driver was tried, so there any
    port may (decision 0182). A model with hardware
    handshake holds RTS high the whole time the port is open. A radio on its own
    USB port with PTT by CAT needs no statement."""
    needed = []
    if c.caps.hardware_handshake and not c.own_usb:
        needed.append(RTS_CONFIRMATION)
    if c.ptt in ("rts", "dtr") or not c.own_usb or UNTESTED:
        needed.append(LOAD_CONFIRMATION)
    return needed


def safe_to_open(c: Choices, answers: Mapping[str, bool]) -> bool:
    """True when every confirmation was answered yes; then the interface
    statement, where it was asked, goes into the station file for the gateway
    (decision 0085). The gateway checks this before it opens the port, whatever
    a front end showed."""
    needed = confirmations(c)
    if not all(answers.get(x.key) is True for x in needed):
        return False
    if RTS_CONFIRMATION in needed:
        c.rts_keys_transmitter = False
    return True


def radio_settings(c: Choices) -> RadioSettings:
    return RadioSettings(
        c.hamlib_model,
        c.device,
        c.ptt,
        c.serial_speed,
        c.caps.hardware_handshake,
        c.caps.serial,
        c.device_name,
    )


def candidate_rates(c: Choices) -> list[int]:
    """The CAT rates to try for a radio whose rate the operator did not give:
    the profile's, or Hamlib's, first, then every other rate the model takes,
    fastest first."""
    first = default_rate(c)
    if first is None:
        return []
    low, high = c.caps.rate_min or 0, c.caps.rate_max or max(SERIAL_SPEEDS)
    rest = sorted((r for r in SERIAL_SPEEDS if low <= r <= high and r != first), reverse=True)
    return [first, *rest]


async def connection_test(
    settings: RadioSettings, lines: Lines | None = None, rates: Sequence[int] = ()
) -> ConnectionReport:
    """Opens the radio's port as the gateway owns it, relays it to rigctld, runs
    the connection test and closes everything again (decision 0087).

    With ``rates``, the radio's CAT rate is found: the port is opened once at the
    first, and the test runs at each in turn, only the open port's rate changing,
    until the radio answers; the report names that rate (decision 0094). Opening
    a port can key a radio for a moment, so it is never opened again for a rate."""
    first = rates[0] if rates else settings.serial_speed
    radio = OwnedRadio(replace(settings, serial_speed=first), lines=lines)
    starts: list[tuple[int | None, Callable[[], Awaitable[RigctldClient]]]] = [
        (first, radio.start_rigctld),
        *((rate, partial(radio.at_rate, rate)) for rate in rates[1:]),
    ]
    try:
        try:
            radio.open()
        except RigctldError as e:
            return _failed(str(e))
        report = _failed("the connection test did not run")
        for rate, start in starts:
            try:
                client = await start()
            except RigctldError as e:
                report = _failed(str(e))
                continue
            try:
                report = await _checked(radio, client)
            finally:
                await client.close()
            if report.frequency_hz is not None:  # it answers at this rate, passed or not
                return replace(report, serial_speed=rate)
        if len(starts) > 1:
            listed = ", ".join(map(str, rates))
            return _failed(f"the radio did not answer at any CAT rate it takes ({listed} bps)")
        return report
    finally:
        await radio.stop()


def _failed(problem: str) -> ConnectionReport:
    return ConnectionReport(False, None, None, None, None, None, (problem,))


async def _checked(radio: OwnedRadio, client: RigctldClient) -> ConnectionReport:
    """The connection test on a started radio; with PTT on a line, the line must
    also read low on the port."""
    settings = radio.settings
    report = await check_connection(client)
    if settings.ptt in ("rts", "dtr") and radio.port is not None:
        try:
            rts, dtr = radio.port.read_lines()
        except PortError as e:
            return replace(report, ok=False, problems=(*report.problems, str(e)))
        if (rts, dtr)[0 if settings.ptt == "rts" else 1]:
            problem = f"the {settings.ptt.upper()} line reads high on the port"
            return replace(report, ok=False, problems=(*report.problems, problem))
    return report


def connection_hint(c: Choices, rate_found: bool = False) -> str:
    """What to check when the radio does not answer, in one line: the radio by
    name, its port, and the CAT rate only where the operator gave it, since
    otherwise the gateway tried every rate the model takes."""
    name = c.profile.name if c.profile is not None else "radio"
    rate = "" if rate_found or not c.serial_speed else f", set to {c.serial_speed} bps"
    return f"Check that the {name} is on and its CAT cable is in {c.device}{rate}."


def report_lines(report: ConnectionReport) -> list[str]:
    """What a passed connection test tells the operator."""
    mode = f", {report.mode}" if report.mode else ""
    lines = [f"The radio answers: {report.frequency_hz} Hz{mode}, PTT released."]
    if report.info:
        lines.append(f"It describes itself as: {report.info}")
    return lines


def check_locator(text: str) -> str | None:
    """A Maidenhead locator as the beacons carry it; None for an empty text."""
    locator = text.strip().upper()
    if locator and not valid_locator(locator):
        raise InvalidChoice("This is not a locator, such as KN10 or KN10AB.")
    return locator or None


# ------------------------------------------------------------- all choices at once


def resolve(
    hamlib: Hamlib,
    profiles: Mapping[str, RadioProfile],
    found: Discovery,
    *,
    device: str,
    callsign: str,
    ptt: str,
    locator: str = "",
    usb_path: str | None = None,
    profile: str | None = None,
    hamlib_model: int | None = None,
    serial_speed: int | None = None,
    audio: str | None = None,
    missing: Callable[[], str | None] = modem_missing,
) -> tuple[Choices, list[str]]:
    """The choices a front end gives all at once, as setup in the browser does,
    through the same steps the terminal wizard asks one by one; the notes those
    steps give. ``serial_speed`` None takes the default rate; ``audio`` names a
    sound card found by discovery, None none; ``missing`` says what this computer
    lacks for the modem."""
    try:
        models = hamlib.models()
    except HamlibError as e:
        raise SetupError(str(e)) from None
    c, notes = Choices(), []
    candidate = None
    if usb_path is not None:
        candidate = next((r for r in found.radios if r.usb.path == usb_path), None)
        if candidate is None:
            raise InvalidChoice(f"no radio or interface found at USB {usb_path}")
        port = next((p for p in candidate.serial if p.id == device), None)
        if port is None:
            raise InvalidChoice(f"{device} is not a serial port of the radio at USB {usb_path}")
        note = set_port(c, port)
        if note:
            notes.append(note)
    else:
        set_device(c, device)
    if (profile is None) == (hamlib_model is None):
        raise InvalidChoice("choose a radio profile or a Hamlib model, one of them")
    if profile is not None:
        chosen = profiles.get(profile)
        if chosen is None:
            raise InvalidChoice(f"{profile!r} is not a radio profile")
        set_model(c, models, candidate, chosen)
    else:
        assert hamlib_model is not None
        model = models.find(hamlib_model)
        if model is None:
            raise InvalidChoice(f"the installed Hamlib has no model {hamlib_model}")
        set_model(c, models, candidate, model=model)
    note = set_ptt(c, ptt)
    if note:
        notes.append(note)
    load_caps(c, hamlib)
    set_rate(c, serial_speed or default_rate(c))
    card = None
    if audio is not None:
        card = next((x for x in found.audio if x.id == audio), None)
        if card is None:
            raise InvalidChoice(f"no sound card {audio!r} was found")
        paired, note = paired_card(candidate)
        if card is paired and note:
            notes.append(note)
    note = set_sound_card(c, card, missing)
    if note:
        notes.append(note)
    c.callsign, c.locator = check_callsign(callsign), check_locator(locator)
    return c, notes


# ------------------------------------------------------------------- the station file


DEFAULT_PORT = 8080  # the API's port when the station file names none


def station_toml(c: Choices, store: str, port: int = DEFAULT_PORT) -> str:
    """The station file for these choices; ``port`` is the API's, written only
    when it is not the default, as setup in the browser keeps the port it ran on
    (decision 0094). Strings are written as TOML basic strings, whose escapes
    JSON's are a subset of."""

    def q(text: str) -> str:
        return json.dumps(text, ensure_ascii=False)

    lines = [
        "# Written by Pyrsos station setup (Guide 4.1). Edit freely;",
        "# the gateway checks the whole file before it opens anything.",
        "",
        "[station]",
        f"callsign = {q(c.callsign)}",
        "",
        "[radio]",
        'kind = "rigctld"',
    ]
    if c.profile is not None:
        lines.append(f"model = {q(c.profile.id)}  # {c.profile.name}")
    else:
        lines.append(f"hamlib_model = {c.hamlib_model}")
    lines.append(f"ptt = {q(c.ptt)}")
    if c.serial_speed is not None and (
        c.profile is None or c.serial_speed != c.profile.serial_speed
    ):
        lines.append(f"serial_speed = {c.serial_speed}")
    if c.rts_keys_transmitter is False:
        lines.append("rts_keys_transmitter = false  # stated by the operator in setup")
    serial = f"id = {q(c.device)}" + (
        "" if c.device_name is None else f", name = {q(c.device_name)}"
    )
    lines.append(f"serial = {{ {serial} }}")
    if c.audio is not None:
        card = f"{{ id = {q(c.audio.id)}, name = {q(c.audio.name)} }}"
        lines += ["", "[audio]", f"input = {card}", f"output = {card}"]
    if c.modem:
        lines += ["", "[modem]", 'kind = "datac"  # Pyrsos-DATAC on this sound card']
    if port != DEFAULT_PORT:
        lines += ["", "[api]", f"port = {port}"]
    lines += ["", "[store]", f"path = {q(store)}", ""]
    return "\n".join(lines)


# -------------------------------------------- creating the station file (decision 0094)

TEMPORARY = ".setup-tmp"  # the suffix of a station file being saved


class StationFileExists(SetupError):
    """A station file exists where setup would save one; it is left as it is."""


def _temporary(path: Path) -> Path:
    return path.with_name(f".{path.name}.{secrets.token_hex(6)}{TEMPORARY}")


def remove_stale_temporaries(path: Path) -> list[Path]:
    """Removes what a save killed part-way left beside ``path``; returns them."""
    stale = list(path.parent.glob(f".{glob.escape(path.name)}.*{TEMPORARY}"))
    for leftover in stale:
        leftover.unlink(missing_ok=True)
    return stale


def _sync_folder(folder: Path) -> None:
    """Flushes the folder's entries to disk where the system can (Linux and
    macOS); Windows does not open a folder as a file."""
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass  # a file system that cannot flush a folder
    finally:
        os.close(fd)


def create_station_file(
    path: Path, text: str, profiles: Mapping[str, RadioProfile], replace_it: bool = False
) -> GatewayConfig:
    """Creates the station file ``path`` with ``text`` and reads it back exactly
    as the gateway reads it. The text goes to a temporary file beside it, flushed
    to disk, and the station file is created from that with a hard link, which
    the system refuses where the name exists; a rename would replace a file that
    exists. The temporary file is removed either way, so a complete file is in
    place, or none. A file that does not read back is removed. With ``replace_it``, a
    file that exists stays until the new one was read back, and is then replaced in one
    step."""
    temporary = _temporary(path)
    try:
        with temporary.open("x", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if replace_it:
            _read_back(temporary, profiles)
            try:
                os.replace(temporary, path)
            except OSError as e:
                raise SetupError(f"{path} cannot be replaced: {e}") from None
            _sync_folder(path.parent)
            return _read_back(path, profiles)
        try:
            os.link(temporary, path)
        except FileExistsError:
            raise StationFileExists(f"{path} exists: it was left as it is") from None
        except OSError as e:
            raise SetupError(f"{path} cannot be created: {e}") from None
    finally:
        temporary.unlink(missing_ok=True)
    _sync_folder(path.parent)
    return _read_back(path, profiles)


def _read_back(path: Path, profiles: Mapping[str, RadioProfile]) -> GatewayConfig:
    try:
        return load_config(path, profiles)
    except ConfigError as e:  # a setup bug: say so plainly
        path.unlink(missing_ok=True)
        raise SetupError(f"the station file did not read back and was removed: {e}") from e
