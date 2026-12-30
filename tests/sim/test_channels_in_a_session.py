# SPDX-License-Identifier: AGPL-3.0-or-later
"""Channels of other applications, opened and closed while a session runs (spec 7.1, 5.7;
decision 0168). The applications here are like those an operator adds: an experimental
number and an identity of 8 bytes, a critical parameter of the channel. A station with
Pyrsos-IM only stands for every release up to 0.4.0."""

import pytest

from pyrsos.codec import ProfileRef, decode_envelope
from pyrsos.codec.registry import Capability, ChannelStatus, FrameType
from pyrsos.codec.tlv import Tlv
from pyrsos.sim import Simulation
from pyrsos.state import AppSupport, Phase, StationConfig
from pyrsos.transport.runtime import (
    Answer,
    ChannelChange,
    ReceivedRecord,
    RecordResult,
    RuntimeConfig,
)
from tests.sim.test_runtime_in_simulation import CTX, IM, SIM, A, B, sent_types
from tests.sim_runtime import RuntimeStation, runtime_station, the_modem

IDENTITY = 0x10  # the parameter's base type
CRITICAL = 0x80
WEATHER, NET = ProfileRef(0x9A41, 1), ProfileRef(0xB002, 1)


def app(ref: ProfileRef, identity: bytes = b"weather1") -> AppSupport:
    mine = Tlv(IDENTITY | CRITICAL, identity)

    def readable(params: tuple[Tlv, ...]) -> bool:
        return [t.value for t in params if t.base == IDENTITY] == [identity]

    return AppSupport(ref, (mine,), frozenset({IDENTITY}), readable)


class Station:
    """A station and what its applications hear."""

    def __init__(self, sim: Simulation, call: str) -> None:
        config = StationConfig(call, (SIM,), Capability.DATAGRAM, 20_000, 64)
        self.station: RuntimeStation = runtime_station(
            sim, RuntimeConfig(config, (IM,), auto_accept=True), duty_fraction=1.0
        )
        self.sim = sim
        self.runtime = self.station.runtime
        self.records: list[ReceivedRecord] = []
        self.results: list[RecordResult] = []
        self.changes: list[ChannelChange] = []
        self.runtime.register_application(IM.app, self.take)
        self.runtime.on_record_result(self.results.append)
        self.runtime.on_channel(self.changes.append)
        self.runtime.start()

    def take(self, record: ReceivedRecord) -> Answer:
        self.records.append(record)
        return Answer(True)

    @property
    def key(self) -> int:
        (key,) = [k for k, s in self.runtime.sessions.items() if s.state.phase is not Phase.CLOSED]
        return key

    def opens(self, ref: ProfileRef = WEATHER, wait_s: int = 30) -> int | None:
        number = self.runtime.open_channel(self.key, ref)
        self.sim.run(until_ms=self.sim.now_ms + wait_s * 1_000)
        return number

    def got(self, ref: ProfileRef) -> list[bytes]:
        return [r.data for r in self.records if r.app == ref]

    def channel(self) -> list[tuple[str, int | None]]:
        """What it heard of channels but Pyrsos-IM's."""
        return [(c.state, c.status) for c in self.changes if c.app != IM.app]

    def says(self, text: bytes, channel: int = 1) -> int | None:
        return self.runtime.send_record(self.key, channel, text)


def connected(seed: int = 1) -> tuple[Simulation, Station, Station]:
    sim = Simulation(seed)
    a, b = Station(sim, A), Station(sim, B)
    sim.run(until_ms=130_000)
    a.runtime.connect(B, (IM.app,))
    limit = sim.now_ms + 180_000
    while not (a.changes and b.changes):
        assert sim.now_ms < limit
        sim.run(until_ms=sim.now_ms + 1_000)
    return sim, a, b


def im_still_works(sim: Simulation, a: Station, b: Station) -> bool:
    before = len(b.got(IM.app))
    a.says(b"still here")
    sim.run(until_ms=sim.now_ms + 60_000)
    return len(b.got(IM.app)) == before + 1 and a.results[-1].outcome == "accepted"


def test_an_application_talks_beside_pyrsos_im() -> None:
    sim, a, b = connected()
    for station in (a, b):
        station.runtime.serve(app(WEATHER), station.take)
    number = a.opens()
    assert number == 2  # after Pyrsos-IM's, in the initiator's range
    assert a.channel() == b.channel() == [("open", None)]
    a.says(b"message")
    a.says(b"21.5 C", 2)
    b.says(b"1013 hPa " * 60, 2)  # in several parts
    sim.run(until_ms=sim.now_ms + 120_000)
    assert b.got(WEATHER) == [b"21.5 C"] and b.got(IM.app) == [b"message"]
    assert a.got(WEATHER) == [b"1013 hPa " * 60] and a.got(IM.app) == []
    assert {r.outcome for r in (*a.results, *b.results)} == {"accepted"}


@pytest.mark.parametrize("seed", range(1, 9))
def test_nothing_meets_the_answer_to_a_request(seed: int) -> None:
    # The peer has the floor after a CHANNEL_OPEN: what else waits does not go out at the
    # moment its answer comes, which would cost both.
    sim, a, b = connected(seed)
    for station in (a, b):
        station.runtime.serve(app(WEATHER), station.take)
    a.runtime.open_channel(a.key, WEATHER)
    a.says(b"a message at the same time")
    sim.run(until_ms=sim.now_ms + 60_000)
    assert sent_types(sim, A).count(FrameType.CHANNEL_OPEN) == 1
    assert sent_types(sim, B).count(FrameType.CHANNEL_OPEN_REPLY) == 1
    assert b.got(IM.app) == [b"a message at the same time"]


def test_the_responder_opens_one_too_and_an_open_one_is_used_again() -> None:
    sim, a, b = connected()
    for station in (a, b):
        station.runtime.serve(app(WEATHER), station.take)
    assert b.runtime.open_channel(b.key, WEATHER) == 128
    assert b.runtime.open_channel(b.key, WEATHER) == 128  # being opened
    sim.run(until_ms=sim.now_ms + 30_000)
    assert a.opens() == b.opens() == 128  # open, whoever opened it
    assert sent_types(sim, A).count(FrameType.CHANNEL_OPEN) == 0
    assert sent_types(sim, B).count(FrameType.CHANNEL_OPEN) == 1


@pytest.mark.parametrize(
    ("there", "status"),
    [
        (None, ChannelStatus.UNSUPPORTED_APPLICATION_PROFILE),  # as every release up to 0.4.0
        (app(ProfileRef(WEATHER.profile_id, 2)), ChannelStatus.UNSUPPORTED_VERSION),
        (app(WEATHER, b"another1"), ChannelStatus.UNSUPPORTED_VERSION),
        (AppSupport(WEATHER), ChannelStatus.UNSUPPORTED_VERSION),  # knows of no identity
    ],
    ids=["no such application", "another version", "another identity", "no identity"],
)
def test_a_refusal_says_why_and_ends_nothing_else(there: AppSupport | None, status: int) -> None:
    sim, a, b = connected()
    a.runtime.serve(app(WEATHER), a.take)
    if there is not None:
        b.runtime.serve(there, b.take)
    number = a.opens()
    assert a.channel() == [("refused", status)] and b.channel() == []
    assert a.says(b"nobody gets this", number or 0) is None
    assert im_still_works(sim, a, b)


def test_a_peer_that_answers_with_another_identity_is_closed() -> None:
    # Spec 5.7: the opener closes. A station that takes any identity, and has its own.
    sim, a, b = connected()
    a.runtime.serve(app(WEATHER), a.take)
    other = Tlv(IDENTITY | CRITICAL, b"another1")
    b.runtime.serve(AppSupport(WEATHER, (other,), frozenset({IDENTITY})), b.take)
    assert a.opens() == 2
    assert a.channel() == [("closed", None)]
    assert b.channel() == [("open", None), ("closed", None)]
    assert im_still_works(sim, a, b)


def test_an_application_that_comes_later_is_found_at_the_next_request() -> None:
    sim, a, b = connected()
    a.runtime.serve(app(WEATHER), a.take)
    assert a.opens() == 2
    b.runtime.serve(app(WEATHER), b.take)
    assert a.opens() == 3  # a refused number rests
    assert a.channel() == [("refused", 1), ("open", None)]


def test_no_answer_is_a_refusal_without_a_status() -> None:
    sim, a, b = connected()
    for station in (a, b):
        station.runtime.serve(app(WEATHER), station.take)
    b.station.port.drop_rx = lambda f: decode_envelope(f, CTX).header.type == FrameType.CHANNEL_OPEN
    a.opens(wait_s=120)
    assert a.channel() == [("refused", None)]
    assert sent_types(sim, A).count(FrameType.CHANNEL_OPEN) == 4  # the first and three repeats
    assert im_still_works(sim, a, b)


def test_no_channel_free() -> None:
    sim, a, b = connected()
    apps = [ProfileRef(0x9000 + n, 1) for n in range(8)]
    for station in (a, b):
        for ref in apps:
            station.runtime.serve(app(ref), station.take)
    for ref in apps[:6]:  # with Pyrsos-IM's: 7 of 8
        a.opens(ref)
    # Both ask for the last one at once: each has 8 with its own.
    assert a.runtime.open_channel(a.key, apps[6]) is not None
    assert b.runtime.open_channel(b.key, apps[7]) is not None
    sim.run(until_ms=sim.now_ms + 60_000)
    full = ("refused", ChannelStatus.RESOURCE_LIMIT)
    assert a.channel()[-1] == b.channel()[-1] == full
    assert a.opens(apps[6]) is not None  # alone it gets the last one
    assert a.channel()[-1] == ("open", None)
    asked = sent_types(sim, A).count(FrameType.CHANNEL_OPEN)
    assert a.opens(apps[7]) is None  # none left: the peer is not even asked
    assert sent_types(sim, A).count(FrameType.CHANNEL_OPEN) == asked
    assert im_still_works(sim, a, b)


@pytest.mark.parametrize("closes", ["sender", "receiver"])
def test_withdrawn_in_the_middle_of_a_record(closes: str) -> None:
    sim, a, b = connected()
    for station in (a, b):
        station.runtime.serve(app(WEATHER), station.take)
    assert a.opens() == 2
    a.says(bytes(15_000), 2)
    limit = sim.now_ms + 60_000
    while not any(t == FrameType.RECORD_FRAGMENT for t in sent_types(sim, A)):
        assert sim.now_ms < limit
        sim.run(until_ms=sim.now_ms + 500)
    (a if closes == "sender" else b).runtime.withdraw(WEATHER)
    sim.run(until_ms=sim.now_ms + 60_000)
    assert [(r.channel, r.outcome) for r in a.results] == [(2, "delivery_unknown")]
    assert b.got(WEATHER) == []
    assert a.channel() == b.channel() == [("open", None), ("closed", None)]
    # The other one is refused from now on, and Pyrsos-IM goes on.
    other = b if closes == "sender" else a
    other.opens()
    assert other.channel()[-1] == ("refused", 1)
    assert im_still_works(sim, a, b)


def test_a_record_that_never_left_is_rejected_when_its_channel_closes() -> None:
    sim, a, b = connected()
    for station in (a, b):
        station.runtime.serve(app(WEATHER), station.take)
    number = a.opens() or 0
    a.runtime.channel_busy(True, a.runtime.now())  # nothing goes out
    a.says(b"waiting", number)
    a.runtime.close_channel(a.key, number)
    assert [(r.outcome, r.reason) for r in a.results] == [("rejected", 0x03)]
    a.runtime.channel_busy(False, a.runtime.now())
    sim.run(until_ms=sim.now_ms + 30_000)
    assert a.channel() == b.channel() == [("open", None), ("closed", None)]
    assert a.opens() == number + 1  # still served: another one can be opened


def test_withdrawn_while_the_channel_is_asked_for() -> None:
    sim, a, b = connected()
    for station in (a, b):
        station.runtime.serve(app(WEATHER), station.take)
    a.runtime.open_channel(a.key, WEATHER)
    a.runtime.withdraw(WEATHER)  # the answer finds nobody
    sim.run(until_ms=sim.now_ms + 90_000)
    for station in (a, b):
        channels = station.runtime.sessions[station.key].channels
        assert channels is not None and channels.open_numbers() == [1]
    assert im_still_works(sim, a, b)


@pytest.mark.parametrize("who", ["caller", "called"])
def test_withdrawn_during_session_setup(who: str) -> None:
    # The channel was asked for, or accepted, for an application that is gone when the
    # session is up: it closes, and does not stay open for nobody.
    sim = Simulation(3)
    a, b = Station(sim, A), Station(sim, B)
    for station in (a, b):
        station.runtime.serve(app(WEATHER), station.take)
    sim.run(until_ms=130_000)
    a.runtime.connect(B, (IM.app, WEATHER))
    station = a if who == "caller" else b
    seen = FrameType.SESSION_REQUEST if who == "caller" else FrameType.SESSION_ACCEPT
    limit = sim.now_ms + 120_000
    while seen not in sent_types(sim, A if who == "caller" else B):
        assert sim.now_ms < limit
        sim.run(until_ms=sim.now_ms + 50)
    station.runtime.withdraw(WEATHER)
    sim.run(until_ms=sim.now_ms + 120_000)
    for each in (a, b):
        channels = each.runtime.sessions[each.key].channels
        assert channels is not None and channels.open_numbers() == [1]
    assert im_still_works(sim, a, b)


def test_when_none_can_be_opened() -> None:
    sim, a, b = connected()
    assert a.runtime.open_channel(a.key, WEATHER) is None  # not served here
    a.runtime.serve(app(WEATHER), a.take)
    assert a.runtime.open_channel(99, WEATHER) is None  # no such session
    a.runtime.sessions[a.key].quiescing = 1  # about to move to another frequency
    assert a.runtime.open_channel(a.key, WEATHER) is None
    a.runtime.sessions[a.key].quiescing = None
    refused: list[bool] = []

    def inside(change: ChannelChange) -> None:
        with pytest.raises(RuntimeError, match="schedule it"):
            a.runtime.open_channel(change.session, WEATHER)
        refused.append(True)

    a.runtime.on_channel(inside)
    a.opens()
    assert refused
    key = a.key
    a.runtime.disconnect(key)
    sim.run(until_ms=sim.now_ms + 30_000)
    assert a.runtime.open_channel(key, WEATHER) is None  # the session is over


def test_on_the_real_modem() -> None:
    with the_modem():
        sim, a, b = connected()
        for station in (a, b):
            station.runtime.serve(app(WEATHER), station.take)
        assert a.opens(wait_s=60) == 2
        assert a.channel() == b.channel() == [("open", None)]
        a.says(b"21.5 C", 2)
        a.says(b"message")
        limit = sim.now_ms + 180_000
        while len(a.results) < 2:
            assert sim.now_ms < limit
            sim.run(until_ms=sim.now_ms + 5_000)
    assert b.got(WEATHER) == [b"21.5 C"] and b.got(IM.app) == [b"message"]
    assert [r.outcome for r in a.results] == ["accepted", "accepted"]
