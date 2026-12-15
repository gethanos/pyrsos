# SPDX-License-Identifier: AGPL-3.0-or-later
"""The setup wizard: writes the station's first station file (Guide 4.1;
decisions 0084 and 0085).

    python -m pyrsos.gateway.setup [STATION_FILE] [options]

The gateway does not start without a valid station file, so the first one is
written here, on the station, before the gateway runs. The wizard:

1. reads the installed Hamlib: its version and every model it supports;
2. lists the radios it finds on USB, each with its serial ports, the sound card
   paired with it and the profiles its USB identity suggests;
3. asks for the radio and its CAT port, then the model: a suggested profile, or
   any model of the installed Hamlib, found by searching; a model with a Pyrsos
   profile is offered the profile, saying whether it is verified on real
   hardware, and the operator decides;
4. asks for the PTT method, the CAT rate and the sound card, each defaulting to
   the profile's or to what discovery found;
5. warns that opening the serial port can key some interfaces briefly, and,
   for a model with hardware handshake whose USB identity does not name the radio,
   that an interface keying on RTS would transmit while the port is open; the
   operator must type the confirmations, and declining leaves the port closed;
   then runs the connection test, which sends only read commands;
6. shows the radio's checklist, writes the file and reads it back exactly as the
   gateway will.

Every suggestion is confirmed by the operator; ``--yes`` accepts each default,
for scripted installs, and stops where a value has no default, as the safety
confirmations have none (``--load-connected`` states the antenna or load).

The connection test sends no PTT command. Opening the serial port can still key
some interfaces briefly, as step 5 says. Once the file is written and the
connection test passed, the wizard offers the PTT test (``ptt_test.py``), which
keys the radio into a dummy load through the transmit controller; its default
is no. Level calibration comes with the first modem (M7).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from pyrsos.codec.callsign import is_canonical
from pyrsos.gateway.config import ConfigError, GatewayConfig, load_config
from pyrsos.gateway.radio.discovery import Discovery, RadioCandidate, SoundCard, discover
from pyrsos.gateway.radio.hamlib import Hamlib, HamlibError, HamlibModel, ModelList, SerialCaps
from pyrsos.gateway.radio.port import Lines, PortError
from pyrsos.gateway.radio.profiles import (
    PTT_METHODS,
    SERIAL_SPEEDS,
    RadioProfile,
    load_profiles,
)
from pyrsos.gateway.radio.rigctld import (
    ConnectionReport,
    OwnedRadio,
    RadioSettings,
    RigctldError,
    check_connection,
)

STORE_NAME = "gateway.sqlite3"  # the store beside the station file, unless --store names another


class SetupError(Exception):
    """The wizard stops; nothing was written."""


class Ui(Protocol):
    def say(self, text: str = "") -> None: ...

    def ask(self, question: str, default: str | None = None) -> str: ...


class Terminal:
    """Questions on the terminal; with ``yes`` every default is taken."""

    def __init__(self, yes: bool = False) -> None:
        self.yes = yes

    def say(self, text: str = "") -> None:
        print(text)

    def ask(self, question: str, default: str | None = None) -> str:
        shown = f"{question} [{default}]: " if default else f"{question}: "
        if self.yes:
            if default is None:
                raise SetupError(f"{question}: no default to accept with --yes")
            print(shown + default)
            return default
        try:
            answer = input(shown).strip()
        except EOFError:
            raise SetupError("no answer: input ended") from None
        return answer or (default or "")


def choose(ui: Ui, question: str, options: Sequence[str], default: int = 1) -> int:
    """A numbered choice; returns the 0-based index."""
    for number, option in enumerate(options, 1):
        ui.say(f"  {number}. {option}")
    while True:
        answer = ui.ask(question, str(default))
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return int(answer) - 1
        ui.say(f"  Answer with a number from 1 to {len(options)}.")


def yes_no(ui: Ui, question: str, default: bool | None) -> bool:
    """A yes or no; with ``default`` None the operator must type the answer,
    and ``--yes`` cannot give it."""
    shown = None if default is None else ("y" if default else "n")
    while True:
        answer = ui.ask(f"{question} (y/n)", shown).lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False


@dataclass
class Choices:
    callsign: str = ""
    device: str = ""
    device_name: str | None = None
    hamlib_model: int = 0
    profile: RadioProfile | None = None
    ptt: str = "cat"
    serial_speed: int | None = None
    audio: SoundCard | None = None
    checklist: list[str] = field(default_factory=list)
    caps: SerialCaps = field(default_factory=lambda: SerialCaps(True))
    own_usb: bool = False  # the USB identity names the radio: its own port, not an interface
    rts_keys_transmitter: bool | None = None  # the operator's statement (decision 0085)
    connected: bool = False  # the connection test passed


def station_toml(c: Choices, store: str) -> str:
    """The station file for these choices. Strings are written as TOML basic
    strings, whose escapes JSON's are a subset of."""

    def q(text: str) -> str:
        return json.dumps(text, ensure_ascii=False)

    lines = [
        "# Written by python -m pyrsos.gateway.setup (Guide 4.1). Edit freely;",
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
    lines += ["", "[store]", f"path = {q(store)}", ""]
    return "\n".join(lines)


Tester = Callable[[RadioSettings], Coroutine[Any, Any, ConnectionReport]]
PttTester = Callable[..., Coroutine[Any, Any, bool]]


async def connection_test(settings: RadioSettings, lines: Lines | None = None) -> ConnectionReport:
    """Opens the radio's port as the gateway owns it, relays it to rigctld, runs
    the connection test and closes everything again (decision 0087). With PTT
    on a line, the line must also read low on the port."""
    radio = OwnedRadio(settings, lines=lines)
    try:
        client = await radio.start()
    except RigctldError as e:
        return ConnectionReport(False, None, None, None, None, None, (str(e),))
    try:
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
    finally:
        await client.close()
        await radio.stop()


@dataclass
class Wizard:
    ui: Ui
    hamlib: Hamlib = field(default_factory=Hamlib)
    profiles: Mapping[str, RadioProfile] = field(default_factory=load_profiles)
    find_devices: Callable[[], Discovery] | None = None
    tester: Tester = connection_test
    ptt_tester: PttTester | None = None  # the PTT test; ptt_test.ptt_test when None

    def run(self, path: Path, args: argparse.Namespace) -> Choices:
        """Asks, tests and writes ``path``; raises SetupError, writing nothing."""
        ui = self.ui
        if path.exists() and not args.force:
            raise SetupError(f"{path} exists: give another file or --force to replace it")
        try:
            version = self.hamlib.version()
            models = self.hamlib.models()
        except HamlibError as e:
            raise SetupError(str(e)) from None
        ui.say(f"Hamlib {version}: {len(models.models)} radio models.")
        if models.unread:
            ui.say(f"  {len(models.unread)} lines of rigctl -l could not be read and are left out.")
        c = Choices()
        candidate = self._radio(args)
        self._port(c, candidate, args)
        self._model(c, candidate, models, args)
        self._ptt_and_rate(c, args)
        self._audio(c, candidate)
        c.callsign = self._callsign(args)
        self._test(c, args)
        if c.checklist:
            ui.say("")
            ui.say("On the radio:")
            for line in c.checklist:
                ui.say(f"  - {line}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(station_toml(c, args.store), encoding="utf-8")
        try:
            config = load_config(path, self.profiles)
        except ConfigError as e:  # a wizard bug: say so plainly
            raise SetupError(f"the station file written does not read back: {e}") from e
        ui.say("")
        ui.say(f"Wrote {path}.")
        self._ptt_test(c, config, path, args)
        return c

    def _ptt_test(self, c: Choices, config: GatewayConfig, path: Path, args: Any) -> None:
        """Offers the PTT test, once the connection test passed. The default is no,
        so a scripted install never keys the radio."""
        ui = self.ui
        later = f"python -m pyrsos.gateway.ptt_test {path}"
        if not c.connected or c.ptt not in ("cat", "rts", "dtr"):
            return
        ui.say("")
        if not yes_no(ui, "Run the PTT test now: transmit into a dummy load for 2 s", False):
            ui.say(f"The PTT test can be run later: {later}")
            return
        tester = self.ptt_tester
        if tester is None:
            from pyrsos.gateway.ptt_test import ptt_test  # it uses this module's prompts

            tester = ptt_test
        try:
            released = asyncio.run(
                tester(config, ui, 2, args.load_connected, self.hamlib, self.find_devices)
            )
        except SetupError as e:  # the station file is written: the test only stopped
            ui.say(f"PTT test stopped: {e}")
            return
        if not released:
            ui.say(f"Check the radio and the cable, then run the PTT test again: {later}")

    # ------------------------------------------------------------------ steps

    def _radio(self, args: argparse.Namespace) -> RadioCandidate | None:
        ui = self.ui
        if args.serial:
            return None
        found = (self.find_devices or (lambda: discover(self.profiles)))()
        if not found.radios:
            ui.say("No USB serial port found. Write the radio's serial device by hand.")
            return None
        options = []
        for r in found.radios:
            what = r.usb.product_name or f"USB {r.usb.vendor}:{r.usb.product}"
            names = [self.profiles[m].name for m in r.models if m in self.profiles]
            audio = f", sound card {r.audio.name}" if r.audio else ", no sound card paired"
            options.append(
                f"{what} at USB {r.usb.path}" + (f" ({', '.join(names)})" if names else "") + audio
            )
        ui.say("Radios and interfaces found:")
        return found.radios[choose(ui, "Which one is the radio", options)]

    def _port(self, c: Choices, candidate: RadioCandidate | None, args: argparse.Namespace) -> None:
        if candidate is None:
            c.device = args.serial or self.ui.ask("Serial device of the radio's CAT port")
            if not c.device:
                raise SetupError("no serial device given")
            return
        ports = candidate.serial
        port = ports[0]
        if len(ports) > 1:
            self.ui.say("The radio has more than one serial port; CAT uses one of them:")
            port = ports[
                choose(
                    self.ui,
                    "Which port is the CAT port",
                    [f"{p.id} (interface {p.interface})" for p in ports],
                )
            ]
        if not port.stable:
            self.ui.say(f"  {port.id} has no stable name and may change when plugged in again.")
        c.device, c.device_name = port.id, port.name

    def _model(
        self,
        c: Choices,
        candidate: RadioCandidate | None,
        models: ModelList,
        args: argparse.Namespace,
    ) -> None:
        ui = self.ui
        model: HamlibModel | None = None
        profile: RadioProfile | None = None
        if args.model:
            profile = self.profiles.get(args.model)
            if profile is None:
                raise SetupError(f"--model {args.model!r} is not a radio profile")
        elif args.hamlib_model:
            model = models.find(args.hamlib_model)
            if model is None:
                raise SetupError(f"the installed Hamlib has no model {args.hamlib_model}")
        else:
            suggested = [
                self.profiles[m]
                for m in (candidate.models if candidate else ())
                if m in self.profiles
            ]
            options = [
                f"{p.name} ({'verified' if p.verified else 'unverified'} profile)"
                for p in suggested
            ]
            options.append("Another radio: search the installed Hamlib's models")
            index = len(suggested)  # nothing suggested: straight to the search
            if suggested:
                ui.say("Radio model:")
                index = choose(ui, "Which model", options)
            if index < len(suggested):
                profile = suggested[index]
            else:
                model = self._search(models)
        if model is not None:
            matching = [p for p in self.profiles.values() if p.hamlib_model == model.number]
            for p in matching:
                state = (
                    f"verified by {', '.join(p.verified_by)} (docs/radios/{p.id}.md)"
                    if p.verified
                    else "not yet verified on real hardware: its values are defaults"
                )
                if yes_no(ui, f"Pyrsos has a profile for the {p.name}, {state}. Use it", True):
                    profile = p
                    break
        if profile is not None:
            known = models.find(profile.hamlib_model)
            if known is None:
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
        else:
            assert model is not None
            c.hamlib_model = model.number
            c.checklist = [
                "Enable the radio's transmit time-out timer if it has one: the last PTT "
                "release path that needs no software"
            ]
        ui.say(
            f"Hamlib model {c.hamlib_model}"
            + (f", profile {profile.id}" if profile else ", no profile")
        )

    def _search(self, models: ModelList) -> HamlibModel:
        ui = self.ui
        while True:
            text = ui.ask("Search models (for example: yaesu ft-891)")
            found = models.search(text)
            if not found:
                ui.say("  No model matches.")
                continue
            shown = found[:20]
            if len(found) > len(shown):
                ui.say(f"  {len(found)} models match; the first 20:")
            index = choose(
                ui, "Which model", [f"{m.label} (Hamlib {m.number}, {m.status})" for m in shown]
            )
            return shown[index]

    def _ptt_and_rate(self, c: Choices, args: argparse.Namespace) -> None:
        ui = self.ui
        default = args.ptt or (c.profile.ptt if c.profile else "cat")
        while True:
            ptt = ui.ask(f"PTT method ({', '.join(PTT_METHODS)})", default)
            if ptt in PTT_METHODS:
                c.ptt = ptt
                break
            ui.say(f"  One of {', '.join(PTT_METHODS)}.")
        if c.ptt == "cat":
            # Guide 4, PTT release paths: a hardware PTT line is preferred, and
            # station setup says so where the station keys by CAT.
            ui.say(
                "  With PTT by CAT, the radio may stay in transmit if the gateway stops while"
                " it transmits: the gateway cannot guarantee that CAT PTT is released, and the"
                " radio's own transmit time-out timer, if it has one, may be what remains."
                " If your interface keys the radio on RTS or DTR, choose that."
            )
        try:
            caps = c.caps = self.hamlib.caps(c.hamlib_model)
        except HamlibError as e:
            raise SetupError(str(e)) from None
        if not caps.serial:
            return
        rate = args.serial_speed or (c.profile.serial_speed if c.profile else None) or caps.rate_max
        while True:
            answer = ui.ask("CAT rate in bps, the same as set on the radio", str(rate))
            if answer.isdigit() and int(answer) in SERIAL_SPEEDS:
                c.serial_speed = int(answer)
                break
            ui.say(f"  One of {', '.join(map(str, SERIAL_SPEEDS))}.")
        if c.profile is None or c.profile.serial_speed is None:
            c.checklist.insert(0, f"Set the radio's CAT rate to {c.serial_speed} bps")

    def _audio(self, c: Choices, candidate: RadioCandidate | None) -> None:
        if candidate is not None and candidate.audio is not None:
            card = candidate.audio
            if card.usb.path != candidate.usb.path:
                self.ui.say(
                    "  The card was paired because it shares a USB hub with the radio's serial"
                    " port. On some computers, a Raspberry Pi among them, every USB port shares"
                    " one hub: check that this is the radio's sound card."
                )
            if yes_no(self.ui, f"Use the sound card paired with it, {card.name} ({card.id})", True):
                c.audio = card
                return
        self.ui.say(
            "No sound card set: write [audio] in the station file when the modem comes (M7)."
        )

    def _callsign(self, args: argparse.Namespace) -> str:
        while True:
            callsign = (args.callsign or self.ui.ask("Your callsign")).strip().upper()
            if is_canonical(callsign):
                return callsign
            if args.callsign:
                raise SetupError(f"--callsign {args.callsign!r} is not a valid callsign (spec 4.1)")
            self.ui.say("  Letters, digits and / only, as on the air.")

    def _test(self, c: Choices, args: argparse.Namespace) -> None:
        ui = self.ui
        if args.no_test:
            ui.say("Connection test skipped (--no-test).")
            return
        if not self._safe_to_open(c, args):
            ui.say("Connection test not run: the serial port was not opened.")
            if not yes_no(ui, "Write the station file without a connection test", False):
                raise SetupError("stopped before the connection test; nothing was written")
            return
        settings = RadioSettings(
            c.hamlib_model,
            c.device,
            c.ptt,
            c.serial_speed,
            c.caps.hardware_handshake,
            c.caps.serial,
        )
        ui.say("Connection test (read commands only; no command keys the radio)...")
        report = asyncio.run(self.tester(settings))
        if report.ok:
            c.connected = True
            mode = f", {report.mode}" if report.mode else ""
            ui.say(f"  The radio answers: {report.frequency_hz} Hz{mode}, PTT released.")
            if report.info:
                ui.say(f"  It describes itself as: {report.info}")
            return
        for problem in report.problems:
            ui.say(f"  {problem}")
        rate = f", that the radio's CAT rate is {c.serial_speed} bps" if c.serial_speed else ""
        ui.say(f"  Check that the radio is on, the cable and {c.device}{rate}, and the model.")
        if not yes_no(ui, "The connection test failed. Write the station file anyway", False):
            raise SetupError("stopped after the connection test failed; nothing was written")

    def _safe_to_open(self, c: Choices, args: argparse.Namespace) -> bool:
        """The confirmations asked before anything opens the serial port; False
        when the operator declines one, and then the port stays closed."""
        ui = self.ui
        ui.say("")
        ui.say("Before the connection test:")
        ui.say(
            "  Opening the serial port raises its RTS and DTR lines until the gateway lowers"
            " them, at once; on some stations even that moment clicks the transmit relay or"
            " keys the radio briefly. No setting here can prevent that."
        )
        ui.say(
            "  Connect an antenna or a dummy load, so that a key-up never goes into an open"
            " antenna socket. That protects the radio; it does not prevent the key-up. Without"
            " one, go on only if you accept a short key-up."
        )
        if c.caps.hardware_handshake and not c.own_usb:
            ui.say(
                "  This model uses hardware handshake: RTS is a flow-control line and stays"
                " high while the port is open, and Hamlib cannot hold it low."
            )
            ui.say(
                "  Pyrsos cannot tell from the USB identity that this is the radio's own port"
                " (a generic bridge chip, a port given by hand or a model found by search), so"
                " it may be an interface. An interface that keys the transmitter on RTS would"
                " transmit for as long as the port is open."
            )
            if not yes_no(
                ui, "Is this interface one that does not key the transmitter on RTS", None
            ):
                return False
            c.rts_keys_transmitter = False  # into the station file, for the gateway (0085)
        if args.load_connected:
            ui.say("  Antenna or dummy load: connected (--load-connected).")
            return True
        return yes_no(
            ui,
            "Is an antenna or a dummy load connected, or do you accept a short key-up without one",
            None,
        )


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m pyrsos.gateway.setup",
        description="Write the station file for a radio (Guide 4.1).",
    )
    p.add_argument("station_file", nargs="?", default="station.toml")
    p.add_argument("--force", action="store_true", help="replace an existing file")
    p.add_argument("--yes", action="store_true", help="accept every default")
    p.add_argument("--callsign")
    p.add_argument("--serial", help="the CAT serial device, instead of choosing a found one")
    p.add_argument("--model", help="a radio profile ID")
    p.add_argument("--hamlib-model", type=int, help="a Hamlib model number")
    p.add_argument("--ptt", choices=PTT_METHODS)
    p.add_argument("--serial-speed", type=int, choices=SERIAL_SPEEDS)
    p.add_argument("--store", default=STORE_NAME, help="relative to the station file")
    p.add_argument("--no-test", action="store_true", help="skip the connection test")
    p.add_argument(
        "--load-connected",
        action="store_true",
        help=(
            "for --yes: you state that an antenna or a dummy load is connected to the radio;"
            " checking that it is stays your responsibility"
        ),
    )
    return p.parse_args(list(argv))


def main(argv: Sequence[str], ui: Ui | None = None, wizard: Wizard | None = None) -> int:
    args = parse_args(argv)
    if args.model and args.hamlib_model:
        print("give --model or --hamlib-model, not both", file=sys.stderr)
        return 2
    ui = ui or Terminal(args.yes)
    wizard = wizard or Wizard(ui)
    try:
        wizard.run(Path(args.station_file), args)
    except SetupError as e:
        print(f"setup: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nsetup: stopped; nothing was written", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
