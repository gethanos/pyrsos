# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the station's modem gets its sound card, and what it says when it does not
(decision 0119)."""

import asyncio
import contextlib
import errno
import logging
import threading
from collections.abc import AsyncIterator, Callable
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
from pyrsos.gateway.radio.discovery import SoundCard, UsbDevice
from pyrsos.gateway.sound.alsa import AlsaError
from pyrsos.gateway.sound.cards import CardError, CardMoved
from pyrsos.gateway.sound.stream import Format, UnusableDevice
from pyrsos.gateway.store import Store, StoreFailed
from tests.codec2 import needs_codec2
from tests.unit.gateway.test_txcontrol import SlowRadio, loop_controller

CARD = DeviceRef("usb-1-2.2", "Device")


class Opened:
    """Stands for a stream: which devices were opened and closed, and what fails."""

    log: list[str] = []
    fails: dict[str, Exception] = {}

    def __init__(self, name: str, direction: str, _: DeviceRef) -> None:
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
    monkeypatch.setattr(modem_module, "_stream", Opened)
    return looks


def test_both_directions_are_opened(numbers: list[int]) -> None:
    open_card(CARD, CARD)
    assert Opened.log == ["open hw:1,0 playback", "open hw:1,0 capture"]


def test_a_card_in_use_is_named_with_what_to_do_and_nothing_stays_open(
    numbers: list[int], tmp_path: Path
) -> None:
    Opened.fails = {"capture": AlsaError("cannot open", errno.EBUSY, "Device or resource busy")}
    with pytest.raises(CardError, match="Device is in use by another program: close it"):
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
@pytest.mark.parametrize("breaks", ["start", "odd", "levels"])
def test_a_card_that_does_not_start_is_closed_and_tried_again(tmp_path: Path, breaks: str) -> None:
    closed: list[str] = []
    tried: list[int] = []

    class Stream:
        format = Format(2, 48_000)

        def start(self) -> None:
            assert breaks == "start"
            raise AlsaError("start", errno.EIO, "Input/output error")

        def close(self) -> None:
            closed.append("closed")

    def find(output: DeviceRef, input_: DeviceRef) -> Streams:
        tried.append(1)
        if breaks == "odd":
            raise ValueError("odd")
        return cast(Streams, (Stream(), Stream()))

    def fails() -> tuple[int | None, int | None]:
        raise StoreFailed("levels: disk I/O error")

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
        if breaks == "levels":  # after the card was opened, before its sound has started
            store.levels = fails  # type: ignore[method-assign]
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
        async with asyncio.timeout(5):  # a card opened as the modem ended is closed as well
            while breaks != "odd" and len(closed) < 2 * len(tried):
                await asyncio.sleep(0.01)
        store.close()
        says = {"start": "does not start: start: Input/output error", "levels": "disk I/O error"}
        assert says.get(breaks, "odd") in str(modem.unavailable) and FAULT in faults.active
        # Both streams of every try, once each, before the next one.
        assert len(closed) == (0 if breaks == "odd" else 2 * len(tried))

    asyncio.run(go())


class Socket:
    """The USB ports of the computer: the one card is at ``place``, or nowhere."""

    def __init__(self, place: str | None) -> None:
        self.place = place
        self.opened: list[str] = []

    def find(self, output: DeviceRef, input_: DeviceRef) -> Streams:
        assert output == input_
        if self.place is None:
            raise CardError("the sound card is missing")
        if output.id != self.place:
            usb = UsbDevice(self.place, "0d8c", "0014", None, None, "USB Audio Device")
            card = SoundCard(self.place, "Device", 1, usb, True, True)
            raise CardMoved("the sound card is missing", card)
        self.opened.append(self.place)
        raise CardError("found")  # what follows is not of interest here


@contextlib.asynccontextmanager
async def searching(
    path: Path, usb: Socket, output: DeviceRef = CARD, pause_s: float = 0.02
) -> AsyncIterator[tuple[StationModem, Callable[[Callable[[], bool]], Any]]]:
    clock = SystemClock()
    config = GatewayConfig(
        "SV1TEU",
        RadioConfig("rigctld"),
        path / "s.sqlite3",
        AudioConfig(input=CARD, output=output),
        modem=ModemConfig("datac"),
    )

    async def until(condition: Callable[[], bool]) -> None:
        async with asyncio.timeout(5):
            while not condition():
                await asyncio.sleep(0.005)

    with Store(config.store_path) as store:
        faults = FaultLog(logging.getLogger("test.modem"), clock.monotonic_ms)
        options: Any = {
            "find_card": usb.find,
            "find_mixers": lambda *_: Mixers(),
            "first_pause_s": pause_s,
        }
        controller = loop_controller(SlowRadio())
        modem = StationModem(config, clock, controller, faults, cast(Any, store), **options)
        running = asyncio.create_task(modem.run())
        try:
            yield modem, until
        finally:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)


@needs_codec2
def test_a_card_in_another_port_is_used_once_the_operator_says_so(tmp_path: Path) -> None:
    # Decision 0141: at once, whatever the pause between two tries has grown to.
    usb = Socket("usb-1-3")

    async def first() -> None:
        async with searching(tmp_path, usb, pause_s=30) as (modem, until):
            await until(lambda: modem.moved_card is not None)
            assert modem.moved_card is not None and modem.moved_card.id == "usb-1-3"
            assert not modem.use_card("usb-1-9") and modem.card == CARD
            assert usb.opened == []  # nothing by itself
            assert modem.use_card("usb-1-3") and modem.moved_card is None
            await until(lambda: usb.opened == ["usb-1-3"])
            assert modem.card == DeviceRef("usb-1-3", "Device")
            assert not modem.use_card("usb-1-3")  # there is nothing to say any more

    async def after_a_restart() -> None:
        async with searching(tmp_path, usb) as (modem, until):
            await until(lambda: len(usb.opened) > 1)
            assert modem.moved_card is None

    asyncio.run(first())
    asyncio.run(after_a_restart())


@needs_codec2
def test_a_card_back_in_the_port_of_the_station_file_needs_no_word(tmp_path: Path) -> None:
    usb = Socket("usb-1-3")

    async def go() -> None:
        async with searching(tmp_path, usb) as (modem, until):
            await until(lambda: modem.moved_card is not None)
            modem.use_card("usb-1-3")
            await until(lambda: "usb-1-3" in usb.opened)
            usb.place = "usb-1-2.2"
            await until(lambda: "usb-1-2.2" in usb.opened)
            assert modem.card == CARD
            usb.place = "usb-1-3"  # and it is asked about again, not followed
            await until(lambda: modem.moved_card is not None)
            assert modem.card == CARD

    asyncio.run(go())


@needs_codec2
def test_a_station_with_two_cards_is_not_asked_about_one_of_them(tmp_path: Path) -> None:
    looks: list[int] = []

    class Two(Socket):
        def find(self, output: DeviceRef, input_: DeviceRef) -> Streams:
            looks.append(1)
            return super().find(input_, input_)

    async def go() -> None:
        async with searching(tmp_path, Two("usb-1-3"), DeviceRef("usb-1-7", "Device")) as (
            m,
            until,
        ):
            await until(lambda: len(looks) > 2)
            assert m.moved_card is None and not m.use_card("usb-1-3")

    asyncio.run(go())


@needs_codec2
def test_a_driver_that_does_not_answer_is_said_and_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0158: the station had no modem for a minute and a half and did not say why.
    monkeypatch.setattr(modem_module, "SLOW_S", 0.05)
    answers = threading.Event()

    class Hangs(Socket):
        def find(self, output: DeviceRef, input_: DeviceRef) -> Streams:
            answers.wait(10)
            return super().find(output, input_)

    usb = Hangs(CARD.id)

    async def go() -> None:
        async with searching(tmp_path, usb) as (modem, until):
            await until(lambda: modem.unavailable == modem_module.NO_ANSWER)
            assert FAULT in modem.faults.active and not usb.opened
            answers.set()
            await until(lambda: usb.opened != [])

    asyncio.run(go())
