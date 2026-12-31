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
   the profile's or to what discovery found; the modem runs on that sound card and is
   not a question (decision 0132);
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
is no. With a modem it names the next step, choosing the frequency and checking the
transmit level, on the gateway's page or with ``set_levels.py`` (decision 0132).

What setup decides lives in ``station_setup.py``, shared with setting up in the
browser (decision 0094); this module is the terminal's front end on it.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from pyrsos.gateway.config import GatewayConfig
from pyrsos.gateway.radio.discovery import Discovery, RadioCandidate, discover
from pyrsos.gateway.radio.hamlib import Hamlib, HamlibError, HamlibModel, ModelList
from pyrsos.gateway.radio.profiles import (
    PTT_METHODS,
    SERIAL_SPEEDS,
    RadioProfile,
    load_profiles,
)
from pyrsos.gateway.radio.rigctld import ConnectionReport, RadioSettings
from pyrsos.gateway.station_setup import (
    STORE_NAME,
    Choices,
    InvalidChoice,
    SetupError,
    check_callsign,
    check_locator,
    confirmations,
    connection_hint,
    connection_test,
    create_station_file,
    default_ptt,
    default_rate,
    load_caps,
    modem_missing,
    paired_card,
    profile_label,
    profile_state,
    profiles_for_model,
    radio_label,
    radio_settings,
    report_lines,
    safe_to_open,
    set_device,
    set_model,
    set_port,
    set_ptt,
    set_rate,
    set_sound_card,
    station_toml,
    suggested_profiles,
)
from pyrsos.gateway.store import Store

__all__ = [
    "STORE_NAME",
    "Choices",
    "SetupError",
    "Terminal",
    "Ui",
    "Wizard",
    "connection_test",
    "main",
    "parse_args",
    "station_toml",
    "yes_no",
]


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


Tester = Callable[[RadioSettings], Coroutine[Any, Any, ConnectionReport]]
PttTester = Callable[..., Coroutine[Any, Any, bool]]


@dataclass
class Wizard:
    ui: Ui
    hamlib: Hamlib = field(default_factory=Hamlib)
    profiles: Mapping[str, RadioProfile] = field(default_factory=load_profiles)
    find_devices: Callable[[], Discovery] | None = None
    tester: Tester = connection_test
    modem_missing: Callable[[], str | None] = modem_missing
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
        found = (self.find_devices or (lambda: discover(self.profiles)))()
        candidate = self._radio(args, found)
        self._port(c, candidate, args)
        self._model(c, candidate, models, args)
        self._ptt_and_rate(c, args)
        self._audio(c, candidate, found)
        c.callsign = self._callsign(args)
        c.locator = self._locator(args)
        self._test(c, args)
        if c.checklist:
            ui.say("")
            ui.say("On the radio:")
            for line in c.checklist:
                ui.say(f"  - {line}")
        path.parent.mkdir(parents=True, exist_ok=True)
        text = station_toml(c, args.store)
        config = create_station_file(path, text, self.profiles, replace_it=args.force)
        if c.locator is not None:
            with Store(config.store_path) as store:
                store.set_locator(c.locator)
        ui.say("")
        ui.say(f"Wrote {path}.")
        self._ptt_test(c, config, path, args)
        if c.modem:
            ui.say("")
            ui.say("Before the first call, choose a band on the gateway's page once it runs. The")
            ui.say("transmit level starts low: check it on the page, or here, with the gateway")
            ui.say("stopped:")
            ui.say(f"  python -m pyrsos.gateway.set_levels {path}")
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
            # --load-connected states an antenna or a dummy load before the port
            # opens; the PTT test asks for a dummy load itself (decision 0089).
            released = asyncio.run(tester(config, ui, 2, False, self.hamlib, self.find_devices))
        except SetupError as e:  # the station file is written: the test only stopped
            ui.say(f"PTT test stopped: {e}")
            return
        if not released:
            ui.say(f"Check the radio and the cable, then run the PTT test again: {later}")

    # ------------------------------------------------------------------ steps

    def _radio(self, args: argparse.Namespace, found: Discovery) -> RadioCandidate | None:
        ui = self.ui
        if args.serial:
            return None
        if not found.radios:
            ui.say("No USB serial port found. Write the radio's serial device by hand.")
            return None
        ui.say("Radios and interfaces found:")
        options = [radio_label(r, self.profiles) for r in found.radios]
        return found.radios[choose(ui, "Which one is the radio", options)]

    def _port(self, c: Choices, candidate: RadioCandidate | None, args: argparse.Namespace) -> None:
        if candidate is None:
            try:
                set_device(c, args.serial or self.ui.ask("Serial device of the radio's CAT port"))
            except InvalidChoice as e:
                raise SetupError(str(e)) from None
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
        note = set_port(c, port)
        if note:
            self.ui.say(f"  {note}")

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
            suggested = suggested_profiles(candidate, self.profiles)
            options = [profile_label(p) for p in suggested]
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
            for p in profiles_for_model(model.number, self.profiles):
                question = f"Pyrsos has a profile for the {p.name}, {profile_state(p)}. Use it"
                if yes_no(ui, question, True):
                    profile = p
                    break
        set_model(c, models, candidate, profile, None if profile is not None else model)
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
        default = default_ptt(c, args.ptt)
        while True:
            try:
                note = set_ptt(c, ui.ask(f"PTT method ({', '.join(PTT_METHODS)})", default))
                break
            except InvalidChoice as e:
                ui.say(f"  {e}")
        if note:
            ui.say(f"  {note}")
        load_caps(c, self.hamlib)
        rate = default_rate(c, args.serial_speed)
        if rate is None:
            return
        while True:
            answer = ui.ask("CAT rate in bps, the same as set on the radio", str(rate))
            try:
                set_rate(c, int(answer) if answer.isdigit() else None)
                return
            except InvalidChoice as e:
                ui.say(f"  {e}")

    def _audio(self, c: Choices, candidate: RadioCandidate | None, found: Discovery) -> None:
        """The card paired with the radio, or another one: an interface's card is on a
        USB port of its own."""
        ui = self.ui
        card, note = paired_card(candidate)
        if card is not None:
            if note:
                ui.say(f"  {note}")
            if not yes_no(ui, f"Use the sound card paired with it, {card.name} ({card.id})", True):
                card = None
        others = [x for x in found.audio if candidate is None or x != candidate.audio]
        if card is None and others:
            ui.say("Sound cards found:")
            options = [f"{x.name} ({x.id})" for x in others]
            index = choose(
                ui, "Which one is the radio's", [*options, "None for now"], len(others) + 1
            )
            card = others[index] if index < len(others) else None
        missing = set_sound_card(c, card, self.modem_missing)
        if missing:
            ui.say(f"  {missing}")

    def _callsign(self, args: argparse.Namespace) -> str:
        while True:
            try:
                return check_callsign(args.callsign or self.ui.ask("Your callsign"))
            except InvalidChoice as e:
                if args.callsign:
                    raise SetupError(
                        f"--callsign {args.callsign!r} is not a valid callsign (spec 4.1)"
                    ) from None
                self.ui.say(f"  {e}")

    def _locator(self, args: argparse.Namespace) -> str | None:
        """Not needed; the beacons say it, once they are on (decision 0171)."""
        while True:
            try:
                if args.locator is not None:
                    return check_locator(args.locator)
                return check_locator(self.ui.ask("Your locator, for the beacons (optional)", ""))
            except InvalidChoice as e:
                if args.locator is not None:
                    raise SetupError(f"--locator {args.locator!r}: {e}") from None
                self.ui.say(f"  {e}")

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
        ui.say("Connection test (read commands only; no command keys the radio)...")
        report = asyncio.run(self.tester(radio_settings(c)))
        if report.ok:
            c.connected = True
            for line in report_lines(report):
                ui.say(f"  {line}")
            return
        for problem in report.problems:
            ui.say(f"  {problem}")
        ui.say(f"  {connection_hint(c)}")
        if not yes_no(ui, "The connection test failed. Write the station file anyway", False):
            raise SetupError("stopped after the connection test failed; nothing was written")

    def _safe_to_open(self, c: Choices, args: argparse.Namespace) -> bool:
        """The confirmations asked before anything opens the serial port; False
        when the operator declines one, and then the port stays closed."""
        ui = self.ui
        answers: dict[str, bool] = {}
        for confirmation in confirmations(c):
            if confirmation.key == "load_connected" and args.load_connected:
                ui.say("  Antenna or dummy load: connected (--load-connected).")
                answers[confirmation.key] = True
                continue
            ui.say(f"  {confirmation.why}")
            answers[confirmation.key] = yes_no(ui, confirmation.question, None)
            if not answers[confirmation.key]:
                return False
        return safe_to_open(c, answers)


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m pyrsos.gateway.setup",
        description="Write the station file for a radio (Guide 4.1).",
    )
    p.add_argument("station_file", nargs="?", default="station.toml")
    p.add_argument("--force", action="store_true", help="replace an existing file")
    p.add_argument("--yes", action="store_true", help="accept every default")
    p.add_argument("--callsign")
    p.add_argument("--locator", help="where the station is, such as KN10; its beacons say it")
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
