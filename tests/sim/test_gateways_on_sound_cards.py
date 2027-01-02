# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whole gateways on virtual sound cards, in real time (T7.8; decision 0119): the
gateway's own start-up, Hamlib's real rigctld against emulated radios, and the
modem's sound through a sound server of the test's own. Nothing here is a real
radio or a real card: that is T7.10's."""

import asyncio
import json
import re
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any, cast

import httpx2 as httpx
import pytest

pytest.importorskip("numpy")

import numpy as np

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.codec2 import DatacModem
from pyrsos.gateway.__main__ import Running, open_station, serve
from pyrsos.gateway.api.app import Dial, create_app
from pyrsos.gateway.api.auth import new_token, token_hash
from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.im import PYRSOS_IM
from pyrsos.gateway.levels import Loudness, Mixers, burst_for_test
from pyrsos.gateway.modem import ModemPort
from pyrsos.gateway.radio.discovery import Discovery
from pyrsos.gateway.set_levels import main
from pyrsos.gateway.sound.convert import Resampler
from pyrsos.gateway.sound.volume import AlsaMixer
from pyrsos.gateway.store import Store
from pyrsos.link_api import AdapterEvent, RxFrame
from pyrsos.state import Phase
from tests.codec2 import needs_codec2
from tests.hamlib import needs_hamlib
from tests.radio_emulator import TS480, KenwoodRadio, RecordedLines
from tests.sound_server import SoundServer, needs_sound
from tests.unit.gateway.test_gateway_process import free_port

pytestmark = [
    pytest.mark.skipif(sys.platform != "linux", reason="the port owner is Linux only"),
    needs_codec2,
    needs_hamlib,
    needs_sound,
]

CALLS = {"a": "SV1TEU", "b": "QD1ABC"}
# PTT by CAT, so that the emulated radio shows it; longer than Hamlib's caches.
READBACK = {"settle_s": 0.6, "confirm_s": 0.2, "poll_s": 0.1}


class Clock(SystemClock):
    """The system's, moved on once past the silence after start-up (spec 4.4)."""

    ahead = 0

    def monotonic_ms(self) -> int:
        return super().monotonic_ms() + self.ahead


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[SoundServer]:
    server = SoundServer(monkeypatch)
    yield server
    server.close()


def alsa(name: str, end: str) -> str:
    return f"alsa:{name}_{end}"


def station_file(
    folder: Path,
    name: str,
    radio: KenwoodRadio,
    modem: str = "",
    card: Callable[[str, str], str] = alsa,
) -> Path:
    folder = folder / name
    folder.mkdir()
    path = folder / "station.toml"
    path.write_text(
        f"""[station]
callsign = "{CALLS[name]}"
[radio]
kind = "rigctld"
hamlib_model = {TS480}
ptt = "cat"
serial_speed = 38400
serial = {{ id = "{radio.path}" }}
[audio]
output = {{ id = "{card(name, "out")}" }}
input = {{ id = "{card(name, "in")}" }}
[modem]
kind = "datac"
accept_calls = true
{modem}
[store]
path = "gateway.sqlite3"
[log]
path = "gateway.log"
""",
        encoding="utf-8",
    )
    return path


class Gateway:
    def __init__(self, running: Running, radio: KenwoodRadio, http: httpx.AsyncClient) -> None:
        self.running, self.radio, self.http = running, radio, http
        assert running.modem is not None and running.radio.controller is not None
        self.modem = running.modem
        self.controller = running.radio.controller

    @property
    def refused(self) -> list[str]:
        return [what for _, what in self.modem.runtime.log if "radio" in what]

    async def inbox(self) -> list[str]:
        answer = await self.http.get("/api/v1/messages")
        return [m["text"] for m in answer.json()["inbox"]]


@asynccontextmanager
async def gateway(path: Path, radio: KenwoodRadio, choose: bool = True) -> AsyncIterator[Gateway]:
    """``choose``: the operator has Pyrsos work where the dial is."""
    clock = Clock()
    running = await open_station(
        path,
        find_devices=lambda: Discovery((), (), ()),
        clock=clock,
        to_stderr=False,
        lines=RecordedLines(),
        **READBACK,
    )
    token = new_token()
    running.started.store.client_add(token[:8], "operator", token_hash(token), None)
    assert running.modem is not None
    start = running.modem.runtime.start

    def start_and_wait() -> None:
        start()
        clock.ahead = 121_000

    running.modem.runtime.start = start_and_wait  # type: ignore[method-assign]
    manager = asyncio.create_task(running.run())
    transport = httpx.ASGITransport(app=create_app(running.gateway))
    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", headers=headers
        ) as http:
            if choose:
                assert (await http.post("/api/v1/radio/use-frequency", json={})).is_success
            yield Gateway(running, radio, http)
    finally:
        manager.cancel()
        await asyncio.gather(manager, return_exceptions=True)
        await running.close()


async def until(condition: Callable[[], Any], seconds: float, what: str) -> None:
    try:
        async with asyncio.timeout(seconds):
            while True:
                result = condition()
                if asyncio.iscoroutine(result):
                    result = await result
                if result:
                    return
                await asyncio.sleep(0.05)
    except TimeoutError:
        raise AssertionError(f"not within {seconds} s: {what}") from None


@pytest.mark.timeout(300)
def test_two_gateways_exchange_messages_through_sound_cards(
    server: SoundServer, tmp_path: Path
) -> None:
    exchange_messages(tmp_path, alsa)


def exchange_messages(tmp_path: Path, card: Callable[[str, str], str]) -> None:
    async def go(radio_a: KenwoodRadio, radio_b: KenwoodRadio) -> None:
        async with (
            gateway(station_file(tmp_path, "a", radio_a, card=card), radio_a) as a,
            gateway(station_file(tmp_path, "b", radio_b, card=card), radio_b) as b,
        ):
            for station in (a, b):
                await until(lambda s=station: s.modem.unavailable is None, 10, "the card open")
            said = {"SV1TEU": "καλημέρα από την Αθήνα", "QD1ABC": "good morning to you"}
            for station, to in ((a, "QD1ABC"), (b, "SV1TEU")):
                text = said[station.running.started.config.callsign]
                answer = await station.http.post(
                    "/api/v1/messages",
                    json={"to": to, "text": text},
                    headers={"Idempotency-Key": "one"},
                )
                assert answer.status_code == 202
            assert (await a.http.post("/api/v1/sessions", json={"peer": "QD1ABC"})).is_success

            def arrived(station: Gateway, text: str) -> Callable[[], Any]:
                async def check() -> bool:
                    return await station.inbox() == [text]

                return check

            await until(arrived(b, said["SV1TEU"]), 120, "A's message at B")
            await until(arrived(a, said["QD1ABC"]), 120, "B's message at A")
            for station in (a, b):
                assert station.controller.inhibited is None
                assert not station.modem.port.violations
                (session,) = station.modem.runtime.sessions.values()
                assert session.state.phase is Phase.CONNECTED

        assert not radio_a.transmitting and not radio_b.transmitting

    with KenwoodRadio() as radio_a, KenwoodRadio() as radio_b:
        asyncio.run(go(radio_a, radio_b))
    for me, other in (("a", "QD1ABC"), ("b", "SV1TEU")):  # each kept its record (0147)
        text = (tmp_path / me / "gateway.record.jsonl").read_text(encoding="utf-8")
        record = [json.loads(line) for line in text.splitlines()]
        heard = [r for r in record if r["kind"] == "heard"]
        assert any(f" {other} to " in r["what"] and r["snr_db"] is not None for r in heard)
        sent = [f["what"] for r in record if r["kind"] == "sent" for f in r["frames"]]
        assert any(what.startswith("RECORD_SINGLE") for what in sent)
        for said in ("καλημέρα από την Αθήνα", "good morning to you"):  # not what they wrote
            assert said not in text and said.encode().hex() not in text
        events = {r["type"] for r in record if r["kind"] == "event"}
        assert {"message.sending", "message.received"} <= events


HOME, AWAY, OTHER_BAND = 14_074_000, 14_080_000, 10_129_500


async def a_session(a: Gateway, b: Gateway) -> int:
    """A calls B; returns A's key of the session once a message of A is at B."""
    for station in (a, b):
        await until(lambda s=station: s.modem.unavailable is None, 10, "the card open")
    key = int((await a.http.post("/api/v1/sessions", json={"peer": "QD1ABC"})).json()["id"])
    await a.http.post(
        "/api/v1/messages",
        json={"to": "QD1ABC", "text": "one"},
        headers={"Idempotency-Key": "one"},
    )
    await until(lambda: _has(b, "one"), 120, "the first message at B")
    return key


async def _has(station: Gateway, text: str) -> bool:
    return text in await station.inbox()


def dials(*radios: KenwoodRadio) -> list[int]:
    return [int(radio.frequency) for radio in radios]


def apart(a: Gateway, b: Gateway) -> None:
    """The cards carry sound whatever the dials say: a frame that arrives while the
    radios are on different frequencies is not heard."""
    for station in (a, b):

        def heard(event: AdapterEvent, port: ModemPort = station.modem.port) -> None:
            if not isinstance(event, RxFrame) or a.radio.frequency == b.radio.frequency:
                port.on_event(event)

        station.modem.adapter.listener = heard


@pytest.mark.timeout(600)
@pytest.mark.parametrize("away", [AWAY, OTHER_BAND])
def test_a_session_moves_both_radios_and_they_return_when_it_closes(
    server: SoundServer, tmp_path: Path, away: int
) -> None:
    """Decisions 0133 and 0170: spec 12 on two radios, from the operator's request to the
    return. B goes by itself inside its band, and to another band when its operator says so;
    on 30 m both keep to the narrow signal."""

    async def go(radio_a: KenwoodRadio, radio_b: KenwoodRadio) -> None:
        async with (
            gateway(station_file(tmp_path, "a", radio_a), radio_a) as a,
            gateway(station_file(tmp_path, "b", radio_b), radio_b) as b,
        ):
            apart(a, b)
            key = await a_session(a, b)
            assert (await a.http.get("/api/v1/sessions")).json()[0]["can_move"]
            assert not (await b.http.get("/api/v1/sessions")).json()[0]["can_move"]
            assert (await b.http.post("/api/v1/moves", json={"by_itself": True})).is_success
            move = f"/api/v1/sessions/{key}/move"
            answer = await a.http.post(move, json={"frequencies_hz": [away]})
            assert answer.status_code == 202, answer.text
            again = await a.http.post(move, json={"frequencies_hz": [away]})
            assert again.json()["detail"] == "moving"
            if away == OTHER_BAND:

                async def asked() -> bool:
                    (row,) = (await b.http.get("/api/v1/sessions")).json()
                    return bool(row["asked_hz"])

                await until(asked, 60, "B's operator asked")
                (theirs,) = b.modem.runtime.sessions
                go_there = f"/api/v1/sessions/{theirs}/move-answer"
                assert (await b.http.post(go_there, json={"frequency_hz": away})).is_success
            await until(lambda: dials(radio_a, radio_b) == [away, away], 180, "both radios there")

            def settled() -> bool:
                (sa,), (sb,) = (s.modem.runtime.sessions.values() for s in (a, b))
                return (
                    sa.state.phase is sb.state.phase is Phase.CONNECTED
                    and not a.modem.runtime.moving
                    and not b.modem.runtime.moving
                )

            await until(settled, 60, "connected on the new frequency")
            for station in (a, b):
                radio = (await station.http.get("/api/v1/radio")).json()
                assert (radio["session_hz"], radio["works_on_hz"]) == (away, HOME)
                assert not radio["paused"]
                assert station.modem.adapter.narrow is (away == OTHER_BAND)
            await a.http.post(
                "/api/v1/messages",
                json={"to": "QD1ABC", "text": "two"},
                headers={"Idempotency-Key": "two"},
            )
            await until(lambda: _has(b, "two"), 240, "a message on the new frequency")
            await a.http.delete(f"/api/v1/sessions/{key}")
            await until(lambda: dials(radio_a, radio_b) == [HOME, HOME], 120, "both radios back")

            def calling() -> bool:  # each gateway reads its dial back before it says so
                return all(
                    s.running.radio.session_hz is None and not s.modem.adapter.narrow
                    for s in (a, b)
                )

            await until(calling, 10, "calling again")
            for station in (a, b):
                assert station.controller.inhibited is None
                assert not station.modem.port.violations

    with KenwoodRadio() as radio_a, KenwoodRadio() as radio_b:
        asyncio.run(go(radio_a, radio_b))


@pytest.mark.timeout(900)
def test_a_move_that_one_radio_cannot_make_brings_both_back(
    server: SoundServer, tmp_path: Path
) -> None:
    """Decision 0133, spec 12.5: the session goes on where it was, on one frequency."""

    async def go(radio_a: KenwoodRadio, radio_b: KenwoodRadio) -> None:
        async with (
            gateway(station_file(tmp_path, "a", radio_a), radio_a) as a,
            gateway(station_file(tmp_path, "b", radio_b), radio_b) as b,
        ):
            apart(a, b)
            key = await a_session(a, b)
            assert (await b.http.post("/api/v1/moves", json={"by_itself": True})).is_success
            radio_b.fixed = True
            move = f"/api/v1/sessions/{key}/move"
            assert (await a.http.post(move, json={"frequencies_hz": [AWAY]})).is_success
            await until(lambda: dials(radio_a) == [AWAY], 180, "A's radio there")
            await until(lambda: dials(radio_a) == [HOME], 240, "A's radio back")

            def resumed() -> bool:
                (session,) = a.modem.runtime.sessions.values()
                return session.state.phase is Phase.CONNECTED and not a.modem.runtime.moving

            await until(resumed, 180, "the session again")
            for station in (a, b):
                assert not station.modem.runtime.stranded and not station.running.radio.paused
            kinds = [e.type for e in a.running.gateway.events.kept if e.type.startswith("session.")]
            failed = kinds.index("session.qsy_rendezvous_failed")
            assert "session.resumed" in kinds[failed:] and "session.qsy_moved" not in kinds

    with KenwoodRadio() as radio_a, KenwoodRadio() as radio_b:
        asyncio.run(go(radio_a, radio_b))


async def calling(station: Gateway) -> None:
    """The station calls, and its radio transmits."""
    await until(lambda: station.modem.unavailable is None, 10, "the card open")
    answer = await station.http.post("/api/v1/sessions", json={"peer": "QK1A"})
    assert answer.is_success
    await until(lambda: station.radio.transmitting, 30, f"a call {station.refused}")


def with_one(tmp_path: Path, test: Callable[[Gateway], Any], choose: bool = True) -> None:
    async def go(radio: KenwoodRadio) -> None:
        async with gateway(station_file(tmp_path, "a", radio), radio, choose) as station:
            await test(station)

    with KenwoodRadio() as radio:
        asyncio.run(go(radio))


@pytest.mark.parametrize("what", ["disappears", "freezes"])
def test_losing_the_card_during_a_transmission_releases_ptt(
    server: SoundServer, tmp_path: Path, what: str
) -> None:
    async def test(a: Gateway) -> None:
        await calling(a)
        await asyncio.sleep(0.5)
        outcomes: list[bool] = []
        told = a.modem.runtime.transmitted
        a.modem.runtime.transmitted = lambda ok, air_ms=0: (outcomes.append(ok), told(ok, air_ms))[
            1
        ]  # type: ignore[method-assign]
        loop = asyncio.get_running_loop()
        at = loop.time()
        server.kill() if what == "disappears" else server.freeze()
        await until(lambda: not a.radio.transmitting, 2, "PTT released")
        assert loop.time() - at < 1.0  # a burst has more than two seconds left
        await until(lambda: outcomes, 1, "the runtime told")
        assert outcomes == [False]
        await until(lambda: a.controller.idle, 5, "PTT read back")
        assert a.controller.inhibited is None  # the radio is fine
        assert a.controller.adapter_down is not None  # and nothing keys it
        status = (await a.http.get("/api/v1/status")).json()
        assert status["modem_unavailable"] and "modem" in a.running.started.faults.active
        keyed = a.radio.heard.count("TX")
        await asyncio.sleep(3)
        assert a.radio.heard.count("TX") == keyed
        if what == "freezes":
            server.kill()
        await asyncio.to_thread(server.start)  # the card is back: found by itself
        await until(lambda: a.modem.unavailable is None, 40, "the card opened again")
        assert "modem" not in a.running.started.faults.active
        await until(lambda: a.radio.transmitting, 60, f"the next call {a.refused}")

    with_one(tmp_path, test)


def test_a_moved_dial_is_never_transmitted_on_and_pauses(
    server: SoundServer, tmp_path: Path
) -> None:
    async def test(a: Gateway) -> None:
        a.running.radio.interval_s = 3_600  # only the look before keying finds it
        await until(lambda: a.modem.unavailable is None, 10, "the card open")
        await asyncio.sleep(2.5)  # past the health read that was already due
        a.radio.frequency = "00005351500"
        assert (await a.http.post("/api/v1/sessions", json={"peer": "QK1A"})).is_success
        await until(lambda: a.running.radio.paused, 30, "the pause")
        assert a.controller.inhibited is None and "TX" not in a.radio.heard
        await until(lambda: a.refused.count("radio refused: paused") >= 2, 30, "held back")
        assert a.refused.count("radio did not key: dial_moved") == 1  # and never tried again
        assert "TX" not in a.radio.heard
        assert (await a.http.get("/api/v1/status")).json()["paused"] is True
        used = {"end_sessions": True}  # the call goes with the old frequency
        answer = await a.http.post("/api/v1/radio/use-frequency", json=used)
        assert answer.json() == {
            "works_on_hz": 5_351_500,
            "mode": "USB",
            "mode_fits": True,
            "narrow_only": False,
            "sessions_ended": 1,
        }
        await calling(a)  # there, on a frequency of no list
        assert a.modem.port.dial_hz == 5_351_500 and a.radio.frequency == "00005351500"

    with_one(tmp_path, test)


def test_a_dial_turned_away_and_back_is_noticed_between_transmissions(
    server: SoundServer, tmp_path: Path
) -> None:
    async def test(a: Gateway) -> None:
        a.running.radio.interval_s = 0.2
        await until(lambda: a.modem.unavailable is None, 10, "the card open")
        a.radio.frequency = "00014200000"
        await until(lambda: a.running.radio.paused, 10, "the pause")
        assert not a.running.started.faults.active and a.controller.inhibited is None
        a.radio.frequency = "00014074000"
        await until(lambda: not a.running.radio.paused, 10, "going on by itself")
        told = ("radio.working", "radio.paused")
        kept = [e for e in a.running.gateway.events.kept if e.type in told]
        assert [e.type for e in kept] == ["radio.working", "radio.paused", "radio.working"]
        assert kept[1].data == {"dial_hz": 14_200_000, "works_on_hz": 14_074_000}
        await calling(a)

    with_one(tmp_path, test)


def moved(path: Path, radio: KenwoodRadio) -> None:
    """The same station with another emulated radio."""
    path.write_text(re.sub(r"serial = .*", f'serial = {{ id = "{radio.path}" }}', path.read_text()))


def test_nothing_is_sent_until_a_frequency_was_chosen_and_the_choice_is_kept(
    server: SoundServer, tmp_path: Path
) -> None:
    async def test(a: Gateway) -> None:
        await until(lambda: a.modem.unavailable is None, 10, "the card open")
        assert (await a.http.post("/api/v1/sessions", json={"peer": "QK1A"})).is_success
        await until(lambda: "radio refused: paused" in a.refused, 20, "a refusal")
        assert "TX" not in a.radio.heard
        shown = (await a.http.get("/api/v1/radio")).json()
        assert (shown["dial_hz"], shown["works_on_hz"], shown["paused"]) == (14_074_000, None, True)
        used = {"end_sessions": True}
        assert (await a.http.post("/api/v1/radio/use-frequency", json=used)).is_success

    async def again(radio: KenwoodRadio, frequency: str) -> Dial:
        radio.frequency = frequency
        async with gateway(tmp_path / "a/station.toml", radio, choose=False) as a:
            return a.running.gateway.dial()

    with_one(tmp_path, test, choose=False)
    with KenwoodRadio() as radio:
        moved(tmp_path / "a/station.toml", radio)
        assert asyncio.run(again(radio, "00014074000")) == Dial(
            14_074_000, 14_074_000, False, False, "USB", "USB"
        )
        assert asyncio.run(again(radio, "00007100000")) == Dial(
            7_100_000, 14_074_000, True, False, "USB", "USB"
        )


def test_stopping_the_gateway_ends_a_transmission_first(
    server: SoundServer, tmp_path: Path
) -> None:
    async def test(a: Gateway) -> None:
        await calling(a)
        a.running.radio.closed_with = None  # type: ignore[attr-defined]
        close = a.running.radio.close

        async def closing() -> None:
            a.running.radio.closed_with = a.radio.transmitting, a.controller.idle  # type: ignore[attr-defined]
            await close()

        a.running.radio.close = closing  # type: ignore[method-assign]
        stopped.append(a)

    stopped: list[Gateway] = []
    with_one(tmp_path, test)
    (a,) = stopped
    assert not a.radio.transmitting
    assert any(what == "cut shutdown" for _, what in a.controller.log)
    assert a.running.radio.closed_with == (False, True)  # type: ignore[attr-defined]


def test_the_whole_ending_with_a_transmission_under_way(
    server: SoundServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Decision 0158: the ending was itself cut short once the pages were closed."""
    ends: list[asyncio.Event] = []

    @contextmanager
    def signal(ended: asyncio.Event) -> Iterator[None]:
        ends.append(ended)
        yield

    monkeypatch.setattr("pyrsos.gateway.__main__.on_signal", signal)
    seen: list[tuple[bool, bool, bool]] = []

    async def test(radio: KenwoodRadio) -> None:
        clock = Clock()
        running = await open_station(
            station_file(tmp_path, "a", radio, f"[api]\nport = {free_port()}"),
            find_devices=lambda: Discovery((), (), ()),
            clock=clock,
            to_stderr=False,
            lines=RecordedLines(),
            **READBACK,
        )
        assert running.modem is not None and running.radio.controller is not None
        controller, close = running.radio.controller, running.radio.close

        async def closing() -> None:
            assert running.modem is not None
            seen.append((radio.transmitting, controller.idle, running.modem.device is None))
            await close()

        serving = asyncio.create_task(serve(running))
        await until(lambda: running.modem.device is not None, 10, "the card is open")  # type: ignore[union-attr]
        assert await running.radio.use_frequency() == "ok"
        running.modem.runtime.connect(CALLS["b"], (PYRSOS_IM,))
        # Without the silence of 120 s after the start (decision 0161).
        await until(lambda: radio.transmitting, 30, "a transmission")
        running.radio.close = closing  # type: ignore[method-assign]
        ends[0].set()
        assert await asyncio.wait_for(serving, 10) == 0

    with KenwoodRadio() as radio:
        asyncio.run(test(radio))
    assert seen[0] == (False, True, True)  # PTT read back, the card closed, then the radio
    log = (tmp_path / "a" / "gateway.log").read_text(encoding="utf-8")
    assert "cut after" in log and "the radio's port is closed" in log


def test_with_another_callsign_the_station_starts_anew_on_the_same_card(
    server: SoundServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Decision 0175: the card, the radio and the frequency are those of before."""
    ends: list[asyncio.Event] = []

    @contextmanager
    def signal(ended: asyncio.Event) -> Iterator[None]:
        ends.append(ended)
        yield

    monkeypatch.setattr("pyrsos.gateway.__main__.on_signal", signal)

    async def test(radio: KenwoodRadio) -> None:
        stations: list[Running] = []

        async def start(path: Path) -> Running:
            stations.append(
                await open_station(
                    path,
                    find_devices=lambda: Discovery((), (), ()),
                    to_stderr=False,
                    lines=RecordedLines(),
                    **READBACK,
                )
            )
            return stations[-1]

        async def works() -> Running:
            now = stations[-1]
            await until(lambda: now.modem.device is not None, 20, "the card is open")  # type: ignore[union-attr]
            return now

        path = station_file(tmp_path, "a", radio, f"[api]\nport = {free_port()}")
        serving = asyncio.create_task(serve(await start(path), reopen=start))
        first = await works()
        assert first.gateway.use_frequency is not None
        assert await first.gateway.use_frequency(None, False) == "ok"
        assert first.gateway.own_callsign is not None and first.modem is not None
        first.gateway.own_callsign.choose("", "P")
        await until(lambda: len(stations) == 2, 20, "another start")
        second = await works()
        assert first.modem.device is None and second.modem is not None
        assert second.modem.runtime.callsign == f"{CALLS['a']}/P"
        assert second.radio.works_on_hz == first.radio.works_on_hz
        ends[-1].set()
        assert await asyncio.wait_for(serving, 10) == 0
        assert "TX" not in radio.heard

    with KenwoodRadio() as radio:
        asyncio.run(test(radio))


def test_a_missing_card_leaves_the_gateway_running_and_the_modem_unavailable(
    server: SoundServer, tmp_path: Path
) -> None:
    async def go(radio: KenwoodRadio) -> None:
        path = station_file(tmp_path, "a", radio)
        text = path.read_text().replace('"alsa:a_out"', '"usb-9-9", name = "Device"')
        path.write_text(text)
        async with gateway(path, radio) as a:
            await until(lambda: "missing" in str(a.modem.unavailable), 10, "the reason")
            assert "Device at usb-9-9 is missing" in str(a.modem.unavailable)
            state = (await a.http.get("/api/v1/radio")).json()
            assert (state["audio"], state["audio_moved"]) == ("alsa:a_in", None)
            r = await a.http.post("/api/v1/radio/use-card", json={"id": "usb-1-1"})
            assert (r.status_code, r.json()) == (409, {"detail": "card_not_there"})
            assert (await a.http.post("/api/v1/sessions", json={"peer": "QK1A"})).is_success
            await asyncio.sleep(3)
            assert "TX" not in radio.heard

    with KenwoodRadio() as radio:
        asyncio.run(go(radio))


def test_a_pause_holds_a_call_and_is_kept_over_a_restart(
    server: SoundServer, tmp_path: Path
) -> None:
    # Decision 0130: what is under way ends by itself before the answer, the repeats
    # of the call wait, and only the operator ends the pause.
    async def test(a: Gateway) -> None:
        await calling(a)
        answer = await a.http.post("/api/v1/radio/pause")
        assert answer.json() == {"paused_by_operator": True, "transmit": "ok"}
        assert not a.radio.transmitting and a.controller.idle
        keyed = a.radio.heard.count("TX")
        await until(lambda: "radio refused: held" in a.refused, 60, "a refusal")
        assert a.radio.heard.count("TX") == keyed

    async def again(radio: KenwoodRadio) -> None:
        async with gateway(tmp_path / "a/station.toml", radio, choose=False) as a:
            assert a.running.gateway.dial().paused_by_operator
            assert (await a.http.post("/api/v1/sessions", json={"peer": "QK1A"})).is_success
            await until(lambda: "radio refused: held" in a.refused, 30, "a refusal")
            assert "TX" not in a.radio.heard
            assert (await a.http.post("/api/v1/radio/continue")).is_success
            await until(lambda: a.radio.transmitting, 60, f"the call {a.refused}")
            assert not a.running.started.store.paused()

    with_one(tmp_path, test)
    with KenwoodRadio() as radio:
        moved(tmp_path / "a/station.toml", radio)
        asyncio.run(again(radio))


@pytest.mark.timeout(300)
def test_a_session_goes_on_after_a_tune(server: SoundServer, tmp_path: Path) -> None:
    # Decision 0130: asked for while the station transmits in a session. The message
    # arrives after it, in the same session.
    async def go(radio_a: KenwoodRadio, radio_b: KenwoodRadio) -> None:
        path = station_file(tmp_path, "a", radio_a)
        async with (
            gateway(path, radio_a) as a,
            gateway(station_file(tmp_path, "b", radio_b), radio_b) as b,
        ):
            for station in (a, b):
                await until(lambda s=station: s.modem.unavailable is None, 10, "the card open")
            assert (await a.http.post("/api/v1/sessions", json={"peer": "QD1ABC"})).is_success
            (session,) = a.modem.runtime.sessions.values()
            await until(lambda: session.state.phase is Phase.CONNECTED, 90, "the session")
            text = "το μήνυμα περιμένει " * 12
            answer = await a.http.post(
                "/api/v1/messages",
                json={"to": "QD1ABC", "text": text.strip()},
                headers={"Idempotency-Key": "one"},
            )
            assert answer.status_code == 202
            await until(lambda: radio_a.transmitting, 60, f"a burst {a.refused}")
            answer = await a.http.post("/api/v1/radio/tune", json={"frequency_hz": 14_074_000})
            assert answer.status_code == 202, answer.text
            events = a.running.gateway.events.kept
            await until(
                lambda: any(e.type == "radio.tune_completed" for e in events), 20, "the tune"
            )
            assert radio_a.tunes == 1 and await b.inbox() == []

            async def arrived() -> bool:
                return await b.inbox() == [text.strip()]

            await until(arrived, 150, f"the message at B {a.refused}")
            assert session.state.phase is Phase.CONNECTED and a.controller.inhibited is None

    with KenwoodRadio() as radio_a, KenwoodRadio() as radio_b:
        asyncio.run(go(radio_a, radio_b))


def test_a_call_goes_out_over_a_noise_when_the_operator_says_so(
    server: SoundServer, tmp_path: Path
) -> None:
    # Decision 0130: a noise that starts after the modem and does not end. The quiet
    # before it is long enough for the noise not to become the detector's floor.
    async def test(a: Gateway) -> None:
        await until(lambda: a.modem.unavailable is None, 10, "the card open")
        await until(lambda: a.controller.channel[0] is False, 20, "a quiet channel")
        await asyncio.sleep(10)
        with server.noise("b"):
            await until(lambda: a.controller.channel[0] is True, 20, "the noise")
            answer = await a.http.post("/api/v1/sessions", json={"peer": "QK1A"})
            key = answer.json()["id"]
            await asyncio.sleep(5)
            assert "TX" not in a.radio.heard
            assert (await a.http.get("/api/v1/status")).json()["channel_busy"] is True
            sent = await a.http.post(f"/api/v1/sessions/{key}/send-anyway")
            assert sent.status_code == 202, sent.text
            await until(lambda: a.radio.transmitting, 10, f"the call {a.refused}")
            await until(lambda: a.controller.idle, 15, "its end")
            await asyncio.sleep(10)
            assert a.radio.heard.count("TX") == 1  # its repeats wait
        await until(lambda: a.radio.heard.count("TX") > 1, 60, f"a repeat {a.refused}")

    with_one(tmp_path, test)


def test_the_levels_are_tested_with_the_modems_own_burst(
    server: SoundServer, tmp_path: Path
) -> None:
    # Decision 0132, on ALSA's real mixer: the burst goes out at the level set, though
    # the station is paused, and the runtime hears nothing of it. Stop ends it at once.
    async def test(a: Gateway) -> None:
        await until(lambda: a.controller.channel[0] is False, 20, "a quiet channel")
        mixer = AlsaMixer("a")
        levels = a.modem.levels
        await levels.opened(cast(Any, a.modem.device), Mixers(mixer, mixer))
        view = (await a.http.get("/api/v1/levels")).json()
        plays_at = mixer.loudness()
        start = Loudness().start if plays_at is None else Loudness(plays_at).start
        assert (view["transmit"], view["receive"]) == (start, 100)
        assert not view["transmit_checked"]
        assert mixer.transmit() == start and view["heard"] is not None
        answer = await a.http.post("/api/v1/levels", json={"transmit": 42, "receive": 70})
        assert answer.is_success and (mixer.transmit(), mixer.receive()) == (42, 70)
        assert a.running.started.store.levels() == (42, 70)

        assert (await a.http.post("/api/v1/radio/pause")).is_success
        outcomes: list[bool] = []
        a.modem.runtime.transmitted = lambda ok, air_ms=0: outcomes.append(ok)  # type: ignore[method-assign]
        url, load = "/api/v1/levels/test", {"load_connected": True}
        answer = await a.http.post(url, json=load)
        assert answer.json() == {"sent": True}, answer.text
        assert a.radio.heard.count("TX") == 1 and not a.radio.transmitting
        assert not outcomes and a.controller.holds == {"pause"}

        stopped = asyncio.create_task(a.http.post(url, json=load))
        await until(lambda: a.radio.transmitting, 10, "the second burst")
        await a.http.post("/api/v1/radio/stop")
        await until(lambda: not a.radio.transmitting, 1, "PTT released")
        assert (await stopped).json() == {"sent": False}
        assert a.modem.port._test is None and not outcomes
        log = (tmp_path / "a/gateway.log").read_text(encoding="utf-8")
        assert log.count("transmitted on 14074000 Hz for ") == 1
        assert log.count("transmission on 14074000 Hz cut after ") == 1
        assert log.count(" s: emergency_stop") == 1

    with_one(tmp_path, test)


def test_no_test_burst_before_a_frequency_was_chosen(server: SoundServer, tmp_path: Path) -> None:
    async def test(a: Gateway) -> None:
        await until(lambda: a.controller.channel[0] is False, 20, "a quiet channel")
        answer = await a.http.post("/api/v1/levels/test", json={"load_connected": True})
        assert (answer.status_code, answer.json()) == (409, {"detail": "paused"})
        assert "TX" not in a.radio.heard
        # The page learns that the modem runs, and judges no level before it works (0134).
        events = [e.type for e in a.running.gateway.events.kept]
        assert "radio.modem_ready" in events
        assert (await a.http.get("/api/v1/levels")).json()["receive_state"] == "waiting"

    with_one(tmp_path, test, choose=False)


def test_a_band_of_pyrsos_im_is_kept_with_its_narrow_signal(
    server: SoundServer, tmp_path: Path
) -> None:
    # Decision 0132: on 30 m the modem keeps to its narrow modes, also after a restart.
    async def go(radio: KenwoodRadio) -> None:
        path = station_file(tmp_path, "a", radio)
        async with gateway(path, radio, choose=False) as a:
            bands = (await a.http.get("/api/v1/im/frequencies")).json()
            [band] = [b for b in bands if b["band"] == "30 m"]
            body = {"frequency_hz": band["frequency_hz"], "narrow_only": band["narrow_only"]}
            answer = (await a.http.post("/api/v1/radio/use-frequency", json=body)).json()
            assert answer["works_on_hz"] == 10_129_500 and answer["narrow_only"], answer
            assert radio.frequency == "00010129500"
            assert a.modem.adapter.narrow and a.modem.runtime.cfg.fragment_max == 103
            assert a.modem.adapter.block_max == 52  # a burst for the levels is one block
        async with gateway(path, radio, choose=False) as a:
            assert not a.running.radio.paused
            assert a.modem.adapter.narrow and a.modem.runtime.cfg.fragment_max == 103
            assert (await a.http.post("/api/v1/radio/use-frequency", json={})).is_success
            assert not a.modem.adapter.narrow  # the dial's: the normal signal
            assert a.modem.runtime.cfg.fragment_max is None

    with KenwoodRadio() as radio:
        asyncio.run(go(radio))


def test_the_levels_are_set_in_a_terminal(server: SoundServer, tmp_path: Path) -> None:
    # Decision 0132: the virtual cards have no volume of their own here.
    answers = [
        "y",  # work where the dial is
        "n",  # do not listen again
        "y",  # an antenna or a dummy load is connected
        "4",  # the power of the first burst
        "more",  # no number: asked again
        "7,5",  # of the second
        "8",  # of the third, which should be 15
        "8",  # and of the one that makes sure
    ]
    said: list[str] = []
    again: list[str] = []  # a computer that stood still for a moment cuts a burst short

    class Operator:
        def say(self, text: str = "") -> None:
            said.append(text)

        def ask(self, question: str, default: str | None = None) -> str:
            said.append(question)
            if question.startswith("Send it again"):
                again.append(question)
                assert len(again) < 6, "\n".join(said)
                return "y"
            return answers.pop(0) or (default or "")

    with KenwoodRadio() as radio:
        radio.mode = "1"  # LSB
        path = station_file(tmp_path, "a", radio)
        status = main(
            [str(path)],
            Operator(),
            find_devices=lambda: Discovery((), (), ()),
            lines=RecordedLines(),
            **READBACK,
        )
        text = "\n".join(said)
        assert status == 0 and not answers, text
        cut = said.count("  It broke off before its end.")
        assert radio.mode == "2" and radio.heard.count("TX") == 4 + cut, text
        assert not radio.transmitting
    assert text.count("  Sent.") == 4 and "Done: 16 %, about 7.5 W." in text, text
    with Store(tmp_path / "a/gateway.sqlite3") as store:
        assert store.levels() == (Loudness().louder(Loudness().start, 3), None)
        assert store.working_frequency() == (14_074_000, "USB") and not store.paused()


@pytest.mark.timeout(120)
def test_the_longest_burst_goes_out_whole_on_a_slow_computer(
    server: SoundServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0140: on a Raspberry Pi the sound of the three bursts of a long frame took
    # longer than the watchdog allows, once the radio was keyed.
    modulate, convert = DatacModem.modulate, Resampler.convert

    def slow_modulate(self: DatacModem, payload: bytes) -> bytes:
        time.sleep(0.1)
        return modulate(self, payload)

    def slow_convert(self: Resampler, samples: np.ndarray) -> np.ndarray:
        if len(samples) > 3_000:  # a whole burst at once, not a piece of what is heard
            time.sleep(len(samples) / 8_000 * 0.02)
        return convert(self, samples)

    monkeypatch.setattr(DatacModem, "modulate", slow_modulate)
    monkeypatch.setattr(Resampler, "convert", slow_convert)

    async def go(a: Gateway) -> None:
        await until(lambda: a.modem.unavailable is None, 10, "the card open")
        body = {"frequency_hz": 10_129_500, "narrow_only": True}
        assert (await a.http.post("/api/v1/radio/use-frequency", json=body)).is_success
        await until(lambda: a.controller.channel[0] is False, 10, "the channel heard")
        frame = burst_for_test("SV1TEU", profile.MTU)
        assert await a.modem.port.send_test(frame)
        assert a.controller.policy.duty.used_ms(a.modem.clock.monotonic_ms()) > 16_000

    with_one(tmp_path, go)
