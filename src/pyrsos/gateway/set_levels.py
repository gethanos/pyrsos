# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sound levels, set in a terminal (T7.9; decisions 0132 and 0134).

    python -m pyrsos.gateway.set_levels STATION_FILE

For a station set up without a browser; the gateway's page does the same while the
gateway runs. The gateway must be stopped, since a radio and a sound card belong to one
program. The station is started here as the gateway starts it (``__main__.py``), without
its API and paused, so that nothing but the test bursts is sent:

1. the frequency: the operator has Pyrsos work where the dial is, and the radio is set
   to its data mode;
2. what the card hears: the station finds the level, and the operator may set another;
3. what the radio gets: an antenna or a dummy load is stated, for which there is no default, then
   test bursts get louder and the operator says whether the radio's power rose.

Each level is kept as it is set, and the gateway sets it again when it starts.
"""

from __future__ import annotations

import argparse
import asyncio
import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pyrsos.gateway.__main__ import Running, open_station
from pyrsos.gateway.levels import CHECK_ENDS, LOOK_S, LOUDEST, Levels, NoCard, TransmitCheck
from pyrsos.gateway.setup import SetupError, Terminal, Ui, yes_no
from pyrsos.gateway.startup import StartupError
from pyrsos.gateway.station_setup import LOAD_CONFIRMATION
from pyrsos.gateway.txcontrol import TxDenied

CARD_WAIT_S = 10.0  # for the sound card to open and the modem to hear the channel
ADVICE = {
    "good": "good",
    "too_loud": "too loud: lower the level",
    "too_quiet": "too quiet: raise the level",
}
REFUSED = {
    "channel_unknown": "the modem has not heard the channel yet: try again in a moment",
    "duty_cycle": "the radio has transmitted for long enough: wait a minute",
    "busy": "the radio is busy: try again",
}


async def set_levels(path: Path, ui: Ui, **station: Any) -> None:
    """Raises SetupError with what stopped it; the levels set before it are kept."""
    try:
        running = await open_station(path, to_stderr=False, **station)
    except StartupError as e:
        raise SetupError(str(e)) from None
    try:
        if running.modem is None or running.radio.controller is None:
            raise SetupError("the station file has no [modem]: there are no levels to set")
        running.radio.controller.holds.add("pause")
        manager = asyncio.create_task(running.run())
        try:
            # Questions wait in a thread: the sound card goes on meanwhile.
            await _asked(running, running.modem.levels, _InThread(ui))
        finally:
            manager.cancel()
            await asyncio.gather(manager, return_exceptions=True)
    finally:
        await running.close()


class _InThread:
    def __init__(self, ui: Ui) -> None:
        self.ui = ui
        self.say = ui.say

    async def ask(self, question: str, default: str | None = None) -> str:
        return await asyncio.to_thread(self.ui.ask, question, default)

    async def yes(self, question: str, default: bool | None) -> bool:
        return await asyncio.to_thread(yes_no, self.ui, question, default)


async def _asked(running: Running, levels: Levels, ui: _InThread) -> None:
    modem, radio, gateway = running.modem, running.radio, running.gateway
    assert modem is not None and gateway.use_frequency is not None
    try:
        async with asyncio.timeout(CARD_WAIT_S):
            while levels.card is None or levels.card.heard_level() is None:
                await asyncio.sleep(0.05)
    except TimeoutError:
        raise SetupError(f"no sound: {modem.unavailable or 'the card hears nothing'}") from None

    if radio.frequency_hz is None:
        raise SetupError("the radio does not answer")
    if radio.paused:
        question = f"The dial is at {radio.frequency_hz / 1000:.3f} kHz. Work there, in data mode"
        if not await ui.yes(question, True):
            raise SetupError("turn the dial to the frequency you want, then start again")
        result = await gateway.use_frequency(None, False)
        if result != "ok":
            raise SetupError(f"the frequency was not taken: {result}")
        ui.say(f"  The radio is in {radio.mode or 'a mode it cannot say'}.")
        if not radio.mode_fits:
            ui.say("  It did not take a data mode: set it on the radio, then start again.")

    ui.say("")
    ui.say("1. What the card hears")
    while levels.receive_state == "finding":
        ui.say("  Finding the level...")
        await asyncio.sleep(LOOK_S)
    while True:
        heard = levels.view()["heard"]
        if heard is not None:
            ui.say(
                f"  Heard: {heard['rms_dbfs']} dB, at most {heard['peak_dbfs']} dB,"
                f" {ADVICE[heard['advice']]}."
            )
        if levels.receive is None:
            ui.say("  This card has no volume for its input: set the level on the radio.")
            if not await ui.yes("Listen again", False):
                break
        else:
            answer = await ui.ask("Another level in percent, or Enter to go on", "")
            if not answer:
                break
            percent = _percent(answer)
            if percent is None:
                ui.say("  A number from 0 to 100.")
                continue
            await levels.change(receive=percent)
        await asyncio.sleep(LOOK_S)

    ui.say("")
    ui.say("2. What the radio gets")
    ui.say("  Set the radio to the power you will use: the level belongs to it. Watch its power")
    ui.say("  meter, and go by the highest value of each burst. The bursts do not wait for a")
    ui.say("  clear channel.")
    if not await ui.yes(LOAD_CONFIRMATION.question, None):
        ui.say("  No test bursts without a load. The level stays low.")
        return
    assert gateway.test_levels is not None
    check = TransmitCheck(levels.loudness)
    while check.state == "asking":
        ui.say("  Test burst: watch the power...")
        try:
            whole = await gateway.test_levels(check.level)
        except TxDenied as e:
            ui.say(f"  Not sent: {REFUSED.get(e.reason, e.reason)}.")
            whole = False
        else:
            ui.say("  Sent." if whole else "  It broke off before its end.")
        if not whole:
            if not await ui.yes("Send it again", True):
                return
        else:
            watts = None
            while watts is None:
                watts = _watts(await ui.ask("Its highest power in watts, 0 for none", None))
            check.answer(watts)
    if check.state == "done":
        await levels.change(transmit=check.level)
        power = "" if check.watts is None else f", about {check.watts:g} W"
        ui.say(f"  Done: {check.level} %{power}. If you change the power on the radio, run")
        ui.say("  this check again.")
        if check.loudest:
            ui.say(f"  {LOUDEST}")
    else:
        ui.say(f"  {CHECK_ENDS[check.state]}")


def _percent(answer: str) -> int | None:
    return int(answer) if answer.isdigit() and int(answer) <= 100 else None


def _watts(answer: str) -> float | None:
    try:
        watts = float(answer.strip().replace(",", "."))
    except ValueError:
        return None
    return watts if 0 <= watts < math.inf else None


def main(argv: Sequence[str], ui: Ui | None = None, **station: Any) -> int:
    p = argparse.ArgumentParser(
        prog="python -m pyrsos.gateway.set_levels",
        description="Set the sound levels of a station with a modem; the gateway must be stopped.",
    )
    p.add_argument("station_file", nargs="?", default="station.toml")
    args = p.parse_args(list(argv))
    try:
        asyncio.run(set_levels(Path(args.station_file), ui or Terminal(), **station))
    except (SetupError, NoCard) as e:
        print(f"set_levels: {e or 'the sound card was lost'}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nset_levels: stopped; the levels set before are kept", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
