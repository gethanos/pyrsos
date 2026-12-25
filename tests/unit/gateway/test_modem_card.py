# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the station's modem gets its sound card, and what it says when it does not
(decision 0119)."""

import asyncio
import errno
import logging
from pathlib import Path
from typing import Any, cast

import pytest

pytest.importorskip("numpy")

from pyrsos.gateway import modem as modem_module
from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.config import AudioConfig, GatewayConfig, ModemConfig, RadioConfig
from pyrsos.gateway.devices import DeviceRef
from pyrsos.gateway.levels import Mixers
from pyrsos.gateway.logs import FaultLog
from pyrsos.gateway.modem import FAULT, StationModem, Streams, open_card
from pyrsos.gateway.sound.alsa import AlsaError, Format, UnusableDevice
from pyrsos.gateway.sound.cards import CardError
from pyrsos.gateway.store import Store
from tests.codec2 import needs_codec2
from tests.unit.gateway.test_txcontrol import SlowRadio, loop_controller

CARD = DeviceRef("usb-1-2.2", "Device")


class Opened:
    """Stands for ``Pcm``: which devices were opened and closed, and what fails."""

    log: list[str] = []
    fails: dict[str, Exception] = {}

    def __init__(self, name: str, direction: str) -> None:
        self.what = f"{name} {direction}"
        if direction in self.fails:
            raise self.fails[direction]
        self.log.append(f"open {self.what}")

    def close(self) -> None:
        self.log.append(f"close {self.what}")


@pytest.fixture
def numbers(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The number the card has at each look; the last one stays."""
    looks = [1]
    Opened.log, Opened.fails = [], {}

    def name(ref: DeviceRef, direction: str, root: Path) -> str:
        return f"hw:{looks.pop(0) if len(looks) > 1 else looks[0]},0"

    monkeypatch.setattr(modem_module, "pcm_name", name)
    monkeypatch.setattr(modem_module, "Pcm", Opened)
    return looks


def test_both_directions_are_opened(numbers: list[int]) -> None:
    open_card(CARD, CARD)
    assert Opened.log == ["open hw:1,0 playback", "open hw:1,0 capture"]


def test_a_card_in_use_is_named_with_what_to_do_and_nothing_stays_open(
    numbers: list[int], tmp_path: Path
) -> None:
    Opened.fails = {"capture": AlsaError("cannot open", errno.EBUSY, "Device or resource busy")}
    with pytest.raises(CardError, match="Device is in use by another program: close it, or"):
        open_card(CARD, CARD, tmp_path)
    assert Opened.log[-1] == "close hw:1,0 playback"


@pytest.mark.parametrize(
    ("error", "says"),
    [
        (AlsaError("cannot open hw:1,0", errno.ENODEV, "No such device"), "Device: cannot open"),
        (UnusableDevice("hw:1,0 cannot be used: it offers 6 channels"), "it offers 6 channels"),
    ],
)
def test_a_card_that_cannot_be_opened_says_why(
    numbers: list[int], error: Exception, says: str
) -> None:
    Opened.fails = {"playback": error}
    with pytest.raises(CardError, match=says):
        open_card(CARD, CARD)


def test_a_card_whose_number_changed_as_it_was_opened_is_not_used(numbers: list[int]) -> None:
    numbers[:] = [1, 2]  # another card has number 1 by now
    with pytest.raises(CardError, match="changed as it was opened"):
        open_card(CARD, CARD)
    assert Opened.log == ["open hw:1,0 playback", "close hw:1,0 playback"]


@needs_codec2
def test_it_is_tried_again_by_itself_and_each_new_reason_is_said(tmp_path: Path) -> None:
    reasons = ["it is missing", "it is missing", "it is in use"]
    tried: list[tuple[DeviceRef, DeviceRef]] = []

    def find(output: DeviceRef, input_: DeviceRef) -> Streams:
        tried.append((output, input_))
        raise CardError(reasons[min(len(tried), len(reasons)) - 1])

    async def go() -> None:
        said: list[str] = []
        logger = logging.getLogger("test.modem")
        logger.setLevel(logging.INFO)
        handler = logging.Handler()
        handler.emit = lambda record: said.append(record.getMessage())  # type: ignore[method-assign]
        logger.addHandler(handler)
        clock = SystemClock()
        other = DeviceRef("usb-1-3", "Device")
        config = GatewayConfig(
            "SV1TEU",
            RadioConfig("rigctld"),
            tmp_path / "s.sqlite3",
            AudioConfig(input=other, output=CARD),
            modem=ModemConfig("datac"),
        )
        store = Store(config.store_path)
        faults = FaultLog(logger, clock.monotonic_ms)
        controller = loop_controller(SlowRadio())
        controller.adapter_down = "not_ready"
        options: Any = {
            "find_card": find,
            "find_mixers": lambda *_: Mixers(),
            "first_pause_s": 0.02,
        }
        modem = StationModem(config, clock, controller, faults, cast(Any, store), **options)
        running = asyncio.create_task(modem.run())
        async with asyncio.timeout(5):
            while len(tried) < 5:
                await asyncio.sleep(0.01)
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
        store.close()
        assert set(tried) == {(CARD, other)}  # never another card
        assert said == [
            "modem fault: it is missing",
            "modem still unavailable: it is in use",
        ]
        assert modem.unavailable == "it is in use" and FAULT in faults.active
        assert controller.adapter_down is not None  # nothing can be keyed

    asyncio.run(go())


@needs_codec2
@pytest.mark.parametrize("breaks", ["start", "odd"])
def test_a_card_that_does_not_start_is_closed_and_tried_again(tmp_path: Path, breaks: str) -> None:
    closed: list[str] = []
    tried: list[int] = []

    class Stream:
        format = Format(2, 48_000)

        def start(self) -> None:
            raise AlsaError("start", errno.EIO, "Input/output error")

        def close(self) -> None:
            closed.append("closed")

    def find(output: DeviceRef, input_: DeviceRef) -> Streams:
        tried.append(1)
        if breaks == "odd":
            raise ValueError("odd")
        return cast(Streams, (Stream(), Stream()))

    async def go() -> None:
        clock = SystemClock()
        config = GatewayConfig(
            "SV1TEU",
            RadioConfig("rigctld"),
            tmp_path / "s.sqlite3",
            AudioConfig(CARD, CARD),
            modem=ModemConfig("datac"),
        )
        store = Store(config.store_path)
        faults = FaultLog(logging.getLogger("test.modem"), clock.monotonic_ms)
        options: Any = {
            "find_card": find,
            "find_mixers": lambda *_: Mixers(),
            "first_pause_s": 0.02,
        }
        controller = loop_controller(SlowRadio())
        modem = StationModem(config, clock, controller, faults, cast(Any, store), **options)
        running = asyncio.create_task(modem.run())
        async with asyncio.timeout(5):
            while len(tried) < 3:
                await asyncio.sleep(0.01)
        assert not running.done()
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
        store.close()
        says = "does not start: start: Input/output error" if breaks == "start" else "odd"
        assert says in str(modem.unavailable) and FAULT in faults.active
        assert breaks == "odd" or len(closed) >= 4

    asyncio.run(go())
