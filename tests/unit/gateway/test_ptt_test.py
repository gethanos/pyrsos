# SPDX-License-Identifier: AGPL-3.0-or-later
"""The PTT test (Guide 4.1; T5.8; decision 0089), on the station's radio side as
the gateway runs it, with Hamlib's real rigctld against an emulated Kenwood
TS-480 through the gateway's own port: keyed by RTS on the port and by CAT,
released, and read back; a radio that stays keyed; the refusals before the
radio is opened or keyed; decision 0085's rule; and an interruption while
keyed."""

import asyncio
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from pyrsos.gateway.config import GatewayConfig, load_config
from pyrsos.gateway.ptt_test import MAX_SECONDS, main, parse_args, ptt_test
from pyrsos.gateway.radio.discovery import Discovery
from pyrsos.gateway.radio.hamlib import SerialCaps
from pyrsos.gateway.radio.station import StationRadio
from pyrsos.gateway.setup import SetupError
from tests.hamlib import needs_hamlib
from tests.radio_emulator import TS480, KenwoodRadio, RecordedLines, children, held_here

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Windows has a port of its own")

QUICK = {"settle_s": 0.1, "confirm_s": 0.1, "poll_s": 0.05}  # line PTT only: no CAT cache


class Operator:
    """Answers questions from a script, in order."""

    def __init__(self, answers: Sequence[str]) -> None:
        self.answers = list(answers)
        self.said: list[str] = []
        self.asked: list[str] = []

    def say(self, text: str = "") -> None:
        self.said.append(text)

    def ask(self, question: str, default: str | None = None) -> str:
        self.asked.append(question)
        if not self.answers:
            raise AssertionError(f"no scripted answer for {question!r}; said: {self.said}")
        return self.answers.pop(0) or (default or "")


def nothing_found() -> Discovery:
    return Discovery((), (), ())


def station(tmp: Path, device: str, ptt: str, extra: str = "") -> GatewayConfig:
    path = tmp / "station.toml"
    path.write_text(
        f"""[station]
callsign = "SV1TEU"

[radio]
kind = "rigctld"
hamlib_model = {TS480}
ptt = "{ptt}"
serial_speed = 38400
serial = {{ id = "{device}" }}
{extra}
[store]
path = "gateway.sqlite3"
""",
        encoding="utf-8",
    )
    return load_config(path)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


@needs_hamlib
def test_rts_keys_on_the_port_and_releases(tmp_path: Path) -> None:
    lines = RecordedLines()
    op = Operator(["y", "y"])
    with KenwoodRadio() as radio:
        config = station(tmp_path, radio.path, "rts")
        released = run(ptt_test(config, op, 1, find_devices=nothing_found, lines=lines, **QUICK))
        assert released
        assert "TX" not in radio.heard  # keyed by the line, not by CAT
    assert any("14.074000 MHz" in line for line in op.said)
    assert "PTT released and read back released." in op.said[-1]
    assert "set rts=True dtr=None" in lines.log  # keyed on the port
    assert lines.log[-1] == "set rts=False dtr=None"  # and released
    assert lines.state == (False, False)


@needs_hamlib
def test_cat_keys_through_rigctld_and_releases(tmp_path: Path) -> None:
    op = Operator(["y", "y"])
    with KenwoodRadio() as radio:
        config = station(tmp_path, radio.path, "cat")
        released = run(ptt_test(config, op, 1, find_devices=nothing_found, lines=RecordedLines()))
        assert released
        assert "TX" in radio.heard and "RX" in radio.heard
        assert not radio.transmitting
    assert "PTT released and read back released." in op.said[-1]


@needs_hamlib
def test_a_radio_that_stays_keyed_is_reported_and_fails(tmp_path: Path) -> None:
    op = Operator(["y", "y"])
    with KenwoodRadio() as radio:
        radio.stuck = True
        config = station(tmp_path, radio.path, "cat")
        released = run(ptt_test(config, op, 1, find_devices=nothing_found, lines=RecordedLines()))
        assert not released and radio.transmitting
    assert any("not verified released (ptt_stuck)" in line for line in op.said)
    assert "switch it off" in op.said[-1]


@needs_hamlib
def test_no_dummy_load_opens_nothing_and_no_confirmation_keys_nothing(tmp_path: Path) -> None:
    with KenwoodRadio() as radio:
        config = station(tmp_path, radio.path, "cat")
        with pytest.raises(SetupError, match="no dummy load"):
            run(ptt_test(config, Operator(["n"]), 1, find_devices=nothing_found))
        assert radio.heard == []  # the port was never opened
        with pytest.raises(SetupError, match="nothing was transmitted"):
            run(
                ptt_test(
                    config,
                    Operator(["y", "n"]),
                    1,
                    find_devices=nothing_found,
                    lines=RecordedLines(),
                )
            )
        assert "FA" in radio.heard and "TX" not in radio.heard  # read, never keyed


def test_the_safety_answers_must_be_typed(tmp_path: Path) -> None:
    op = Operator(["", "maybe", "n"])
    config = station(tmp_path, "/dev/null-radio", "cat")

    class Caps:
        def caps(self, number: int) -> SerialCaps:
            return SerialCaps(True, 4800, 38400, False)

    with pytest.raises(SetupError, match="no dummy load"):
        run(ptt_test(config, op, 1, hamlib=Caps(), find_devices=nothing_found))  # type: ignore[arg-type]
    assert len(op.asked) == 3  # no default: asked until typed


def test_a_hardware_handshake_port_is_opened_only_as_the_gateway_would(tmp_path: Path) -> None:
    # Decision 0085, point 12, before anything is opened or asked.
    class Handshake:
        def caps(self, number: int) -> SerialCaps:
            return SerialCaps(True, 4800, 38400, True)

    unstated = station(tmp_path, "/dev/null-radio", "cat")
    with pytest.raises(SetupError, match="rts_keys_transmitter = false"):
        run(ptt_test(unstated, Operator([]), 1, hamlib=Handshake(), find_devices=nothing_found))  # type: ignore[arg-type]
    keys = station(tmp_path, "/dev/null-radio", "cat", "rts_keys_transmitter = true\n")
    with pytest.raises(SetupError, match="RTS keys the transmitter on this interface"):
        run(ptt_test(keys, Operator([]), 1, hamlib=Handshake(), find_devices=nothing_found))  # type: ignore[arg-type]
    stated = station(tmp_path, "/dev/null-radio", "cat", "rts_keys_transmitter = false\n")
    with pytest.raises(SetupError, match="no dummy load"):  # past the rule, to the question
        run(ptt_test(stated, Operator(["n"]), 1, hamlib=Handshake(), find_devices=nothing_found))  # type: ignore[arg-type]


@needs_hamlib
def test_interrupted_while_keyed_releases_and_closes(tmp_path: Path) -> None:
    # Ctrl-C cancels the test while the radio transmits: PTT is released and the
    # port closed, with its lines low.
    lines = RecordedLines()

    async def go(radio: KenwoodRadio) -> None:
        config = station(tmp_path, radio.path, "rts")
        op = Operator(["y", "y"])
        test = asyncio.ensure_future(
            ptt_test(config, op, 5, find_devices=nothing_found, lines=lines, **QUICK)
        )
        while not any(line.startswith("  Keyed.") for line in op.said):
            await asyncio.sleep(0.02)
        assert lines.state[0]  # transmitting on RTS
        test.cancel()
        with pytest.raises(asyncio.CancelledError):
            await test

    with KenwoodRadio() as radio:
        run(go(radio))
    assert lines.state == (False, False)


@needs_hamlib
def test_interrupted_while_the_radio_is_opened_closes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ctrl-C while the radio is being opened, its port and rigctld already up:
    # the port is closed and rigctld ended, as when the test ends any other way.
    async def never(self: StationRadio) -> None:
        await asyncio.Event().wait()  # the first health read never answers

    monkeypatch.setattr(StationRadio, "_read_health", never)

    async def go(radio: KenwoodRadio) -> None:
        config = station(tmp_path, radio.path, "rts")
        before = held_here(radio.path)
        test = asyncio.ensure_future(
            ptt_test(
                config,
                Operator(["y"]),
                1,
                find_devices=nothing_found,
                lines=RecordedLines(),
                **QUICK,
            )
        )
        for _ in range(250):
            await asyncio.sleep(0.02)
            if children("rigctld") and held_here(radio.path) > before:
                break
        assert children("rigctld")
        await asyncio.sleep(0.2)  # in the health read
        test.cancel()
        with pytest.raises(asyncio.CancelledError):
            await test
        assert held_here(radio.path) == before
        assert not children("rigctld")

    with KenwoodRadio() as radio:
        run(go(radio))


def test_the_test_lasts_one_to_ten_seconds(capsys: pytest.CaptureFixture[str]) -> None:
    assert parse_args(["s.toml"]).seconds == 2
    assert parse_args(["s.toml", "--seconds", str(MAX_SECONDS)]).seconds == MAX_SECONDS
    for bad in ("0", str(MAX_SECONDS + 1)):
        with pytest.raises(SystemExit):
            parse_args(["s.toml", "--seconds", bad])
    assert "--seconds must be 1 to 10" in capsys.readouterr().err


def test_main_reports_a_station_file_that_cannot_be_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(tmp_path / "missing.toml")], Operator([])) == 1
    assert "ptt_test:" in capsys.readouterr().err


def test_a_port_whose_usb_identity_names_the_radio_needs_no_statement(tmp_path: Path) -> None:
    from pyrsos.gateway.radio.discovery import RadioCandidate, SerialPort, UsbDevice
    from pyrsos.gateway.radio.station import names_radio, opening_refused

    port_id = "/dev/serial/by-id/usb-Silicon_Labs_CP2102_IC-7300_02012345-if00-port0"
    path = tmp_path / "ic7300.toml"
    path.write_text(
        f'[station]\ncallsign = "SV1TEU"\n\n[radio]\nkind = "rigctld"\nmodel = "icom-ic7300"\n'
        f'serial = {{ id = "{port_id}" }}\n\n[store]\npath = "g.sqlite3"\n',
        encoding="utf-8",
    )
    radio = load_config(path).radio
    usb = UsbDevice("1-2", "10c4", "ea60", "IC-7300 02012345", "Silicon Labs", "CP2102")
    port = SerialPort(port_id, "IC-7300 02012345", "/dev/ttyUSB0", usb, 0, True)
    handshake = SerialCaps(True, 4800, 115200, True)
    named = Discovery((port,), (), (RadioCandidate(usb, (port,), None, ("icom-ic7300",)),))
    assert names_radio(radio, named) and opening_refused(radio, handshake, lambda: named) is None
    elsewhere = Discovery((port,), (), (RadioCandidate(usb, (port,), None, ()),))
    assert not names_radio(radio, elsewhere)
    assert opening_refused(radio, handshake, lambda: elsewhere) is not None
    assert opening_refused(radio, SerialCaps(True, 4800, 115200, False), lambda: elsewhere) is None


@needs_hamlib
def test_a_radio_that_does_not_answer_is_not_keyed(tmp_path: Path) -> None:
    class Silent(KenwoodRadio):
        def _answer(self, command: str) -> str | None:
            return None if command.startswith("FA") else super()._answer(command)

    with Silent() as radio:
        config = station(tmp_path, radio.path, "rts")
        with pytest.raises(SetupError, match="does not answer: nothing was transmitted"):
            run(
                ptt_test(
                    config, Operator(["y"]), 1, find_devices=nothing_found, lines=RecordedLines()
                )
            )
        assert "TX" not in radio.heard


@needs_hamlib
def test_a_confirmation_given_beforehand_keys_only_on_its_frequency(tmp_path: Path) -> None:
    # Setup in the browser (decision 0094) confirms the frequency before the test:
    # the radio is keyed only where it is on that frequency, and nothing is asked.
    lines = RecordedLines()
    with KenwoodRadio() as radio:
        config = station(tmp_path, radio.path, "rts")
        elsewhere = Operator([])
        with pytest.raises(SetupError, match="not confirmed"):
            run(
                ptt_test(
                    config,
                    elsewhere,
                    1,
                    True,
                    find_devices=nothing_found,
                    lines=lines,
                    confirm=lambda hz, seconds: hz == 7_074_000,
                    **QUICK,
                )
            )
        assert "set rts=True dtr=None" not in lines.log  # nothing keyed
        here = Operator([])
        released = run(
            ptt_test(
                config,
                here,
                1,
                True,
                find_devices=nothing_found,
                lines=lines,
                confirm=lambda hz, seconds: hz == 14_074_000 and seconds == 1,
                **QUICK,
            )
        )
        assert released and here.asked == []
    assert "set rts=True dtr=None" in lines.log and lines.state == (False, False)


@needs_hamlib
def test_a_terminal_that_takes_no_output_does_not_keep_the_radio_keyed(tmp_path: Path) -> None:
    # Decision 0157: a click in Windows' terminal stops its output until a key is pressed.
    released_in_time: list[bool] = []

    with KenwoodRadio() as radio:
        lines = RecordedLines()

        class Stuck(Operator):
            def say(self, text: str = "") -> None:
                super().say(text)
                if text.startswith("  Keyed."):
                    for _ in range(160):  # 8 s at most
                        time.sleep(0.05)
                        if not lines.state[0]:
                            released_in_time.append(True)
                            break

        op = Stuck(["y", "y"])
        config = station(tmp_path, radio.path, "rts")
        assert asyncio.run(
            ptt_test(config, op, 1, find_devices=nothing_found, lines=lines, **QUICK)
        )
    assert released_in_time == [True]
