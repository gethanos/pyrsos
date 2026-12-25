# SPDX-License-Identifier: AGPL-3.0-or-later
"""Session scenarios S01 to S10 and the invariants of spec 14.3 (T3.7).

Each scenario runs two or three stations, each a full ``StationRuntime`` on a
simulated adapter and transmit controller, for one seed. The seed chooses the
channel's delay and jitter, every random value the stations draw, and the
moment things happen, so a seed replays exactly. A scenario returns the
violations it found: its own expected outcome, and invariants 1, 2 and 5 to
7, checked on every run.

The number of seeds per scenario is PYRSOS_SCENARIO_SEEDS: 20 in CI, 2,000 in
the nightly job and for the M3 gate.
"""

from __future__ import annotations

import os
import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pyrsos.codec import (
    DecodeContext,
    DiscoveryHeader,
    Frame,
    LinkProbe,
    ProfileRef,
    SessionAccept,
    SessionHeader,
    decode_body,
    decode_envelope,
    encode_frame,
)
from pyrsos.codec.frames import ChannelResult
from pyrsos.codec.registry import Capability, FrameType
from pyrsos.sim import PathModel, Simulation
from pyrsos.state import AppSupport, Phase, StationConfig
from pyrsos.transport.runtime import REQUEST_ID_REUSE_MS, RuntimeConfig
from tests.sim_runtime import RuntimeStation, keyed_to_air_ms, on_the_modem, runtime_station

SEEDS = int(os.environ.get("PYRSOS_SCENARIO_SEEDS", "20"))
SIM = ProfileRef(0x8001, 1)
OTHER_LINK = ProfileRef(0x80FF, 1)  # no modem of the tests has it but S04's own
IM = AppSupport(ProfileRef(0x0001, 1))
TEL = ProfileRef(0x0100, 1)
A, B, C = "SV1TEU", "QD1ABC", "QK1A"
CTX = DecodeContext(256, 128)
START = 130_000  # after the start-up silence
SETTLE = 1_800_000  # invariant 1: every session settles within this
# A session whose link is lost just then: the recovery budget of spec 8.3, twice the
# timing bound, and the bursts around them.
SETTLES_WITHIN = 240_000

CLOSE_KINDS = {
    "closed",
    "failed",
    "rejected",
    "disconnected",
    "unconfirmed_records",
    "unsupported_feature",
    "declined",
}
AFTER_CLOSE_OK = {FrameType.CALLSIGN_ID, FrameType.DISCONNECT_ACK}


def config(
    call: str, *, links: tuple[ProfileRef, ...] = (SIM,), auto: bool = True, max_sessions: int = 4
) -> RuntimeConfig:
    station = StationConfig(call, links, Capability.DATAGRAM, 4096, 64)
    return RuntimeConfig(station, (IM,), auto_accept=auto, max_sessions=max_sessions)


def channel(seed: int) -> PathModel:
    """The seed's channel: delay and jitter that reorder nothing by themselves. On the
    simulated modem they also stand for the time a modem takes to notice a burst; the
    real one brings its own, and only the path's few milliseconds are left (0123)."""
    rng = random.Random(f"channel:{seed}")
    if on_the_modem():
        return PathModel(delay_ms=rng.randint(1, 20))
    return PathModel(delay_ms=rng.randint(0, 800), jitter_ms=rng.randint(0, 300))


@dataclass
class World:
    seed: int
    sim: Simulation
    stations: dict[str, RuntimeStation] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def add(self, cfg: RuntimeConfig, **options: Any) -> RuntimeStation:
        station = runtime_station(self.sim, cfg, **options)
        self.stations[cfg.station.callsign] = station
        station.runtime.start()
        return station

    def run(self, ms: int) -> None:
        self.sim.run(until_ms=self.sim.now_ms + ms)

    def expect(self, ok: bool, what: str) -> None:
        if not ok:
            self.problems.append(f"seed {self.seed}: {what}")

    def sent(
        self, call: str, ftype: FrameType | None = None, after: int = 0
    ) -> list[tuple[int, Frame]]:
        out = []
        for r in self.sim.capture.records:
            if r["station"] != call or r["dir"] != "tx" or r["t"] < after:
                continue
            raw = decode_envelope(bytes.fromhex(r["frame"]), CTX)
            if ftype is None or raw.header.type is ftype:
                out.append((r["t"], Frame(raw.header, decode_body(raw.header.type, raw.payload))))
        return out

    def connected(self, call: str) -> list[Any]:
        return [
            s
            for s in self.stations[call].runtime.sessions.values()
            if s.state.phase is Phase.CONNECTED
        ]


def world(seed: int, *configs: RuntimeConfig) -> World:
    w = World(seed, Simulation(seed, channel(seed)))
    for cfg in configs:
        w.add(cfg)
    w.run(START)
    return w


# ---------------------------------------------------------------- invariants


def unsettled(w: World) -> dict[tuple[str, int], Phase]:
    """The sessions that are neither CONNECTED nor CLOSED now."""
    return {
        (call, key): s.state.phase
        for call, st in w.stations.items()
        for key, s in st.runtime.sessions.items()
        if s.state.phase not in (Phase.CONNECTED, Phase.CLOSED)
    }


def check_invariants(w: World) -> None:
    """Invariants 1, 2, 5, 6 and 7 of spec 14.3, after the scenario settled."""
    w.run(SETTLE)
    # 1. Every session reaches CONNECTED or CLOSED within a bounded time. An idle one
    # may lose its link at any moment, this one too: it then has its limit to settle.
    waiting, deadline = unsettled(w), w.sim.now_ms + SETTLES_WITHIN
    while waiting and w.sim.now_ms < deadline:
        w.run(1_000)
        waiting = {who: phase for who, phase in unsettled(w).items() if who in waiting}
    for (call, _), phase in waiting.items():
        w.expect(False, f"{call} session in {phase}")
    for call, st in w.stations.items():
        rt = st.runtime
        # 2. No sequence number is reused for different bytes.
        seen: dict[tuple[object, int], bytes] = {}
        for r in w.sim.capture.records:
            if r["station"] != call or r["dir"] != "tx":
                continue
            data = bytes.fromhex(r["frame"])
            h = decode_envelope(data, CTX).header
            space = "discovery" if isinstance(h, DiscoveryHeader) else h.session_id
            previous = seen.setdefault((space, h.sequence), data)
            w.expect(previous == data, f"{call} reused sequence {h.sequence} in {space}")
        # 5. Retry loops are bounded.
        # Counted per transaction: per peer and Request ID, a gap longer than the
        # reuse reservation starting a new one (decision 0075).
        tries: Counter[tuple[str, int, int]] = Counter()
        seen: dict[tuple[str, int], tuple[int, int]] = {}  # -> (last sent, transaction)
        for at, f in w.sent(call, FrameType.SESSION_REQUEST):
            ident = (f.header.destination, f.body.request_id)  # type: ignore[union-attr]
            last_at, transaction = seen.get(ident, (at, 0))
            if at - last_at > REQUEST_ID_REUSE_MS:
                transaction += 1
            seen[ident] = (at, transaction)
            tries[(*ident, transaction)] += 1
        w.expect(all(n <= 5 for n in tries.values()), f"{call} sent a request more than 5 times")
        disconnects = Counter(f.header.session_id for _, f in w.sent(call, FrameType.DISCONNECT))  # type: ignore[union-attr]
        w.expect(
            all(n <= 4 for n in disconnects.values()), f"{call} sent DISCONNECT more than 4 times"
        )
        w.expect(w.sim.pending() < 200, f"unbounded timers: {w.sim.pending()} pending")
        # 7. No data after CLOSED; PTT never left keyed: keyed only inside a grant,
        # and not past its estimate. The check may land in the middle of a normal
        # transmission, a beacon or a probe, which is not "left keyed" (0075).
        ctl = st.controller
        grant = ctl._grant
        inside = (
            grant is not None
            and grant.keyed_at is not None
            and w.sim.now_ms - grant.keyed_at <= grant.request.est_airtime_ms
        )
        w.expect(not ctl.radio.keyed or inside, f"{call} left keyed")
        for closed_at, _, sid in rt.closed:
            if sid is None:
                continue
            # The capture times a burst from when it is on the air: one keyed before
            # the close, which nothing can recall, may start this much later
            # (decision 0105).
            late = [
                f.header.type
                for t, f in w.sent(call, after=closed_at + keyed_to_air_ms() + 1)
                if isinstance(f.header, SessionHeader) and f.header.session_id == sid
            ]
            w.expect(set(late) <= AFTER_CLOSE_OK, f"{call} sent {late} after closing {sid:08X}")
        w.expect(st.port.violations == [], f"{call} adapter lifecycle violations")
    # 6. A frame with an unknown Session ID or the wrong DIR changes nothing.
    for call, st in w.stations.items():
        rt = st.runtime
        before = (len(rt.notes), len(rt._events), len(rt._tx))
        windows = {k: (s.window.highest, s.state) for k, s in rt.sessions.items()}
        stray = Frame(
            SessionHeader(FrameType.LINK_PROBE, 0x0BADF00D, 1, False, True), LinkProbe(1, 0, 0)
        )
        rt.receive(encode_frame(stray))
        for s in list(rt.sessions.values()):
            if s.session_id is not None:
                header = SessionHeader(FrameType.LINK_PROBE, s.session_id, 1, s.responder, True)
                rt.receive(encode_frame(Frame(header, LinkProbe(1, 0, 0))))  # its own DIR
        after = (len(rt.notes), len(rt._events), len(rt._tx))
        w.expect(after == before, f"{call} acted on a stray frame")
        w.expect(
            {k: (s.window.highest, s.state) for k, s in rt.sessions.items()} == windows,
            f"{call} changed state on a stray frame",
        )


# ----------------------------------------------------------------- scenarios


def s01(seed: int) -> list[str]:
    """Normal setup: both CONNECTED after two frames and the implicit confirmation."""
    w = world(seed, config(A), config(B))
    key = w.stations[A].runtime.connect(B, (IM.app,))
    w.run(60_000)
    w.expect(w.stations[A].runtime.sessions[key].state.phase is Phase.CONNECTED, "A not connected")
    w.expect(len(w.connected(B)) == 1, "B not connected")
    w.expect(len(w.sent(A, FrameType.SESSION_REQUEST)) == 1, "more than one request")
    w.expect(len(w.sent(B, FrameType.SESSION_ACCEPT)) == 1, "more than one accept")
    first = w.sent(A, FrameType.LINK_PROBE)
    w.expect(bool(first) and first[0][1].header.poll, "no polled first session frame")  # type: ignore[union-attr]
    check_invariants(w)
    return w.problems


def s02(seed: int) -> list[str]:
    """Lost ACCEPT: the retry gets the cached ACCEPT; one session."""
    w = world(seed, config(A), config(B))
    lost = {"n": 0}

    def drop_first_accept(data: bytes) -> bool:
        if decode_envelope(data, CTX).header.type is FrameType.SESSION_ACCEPT and lost["n"] == 0:
            lost["n"] = 1
            return True
        return False

    w.stations[A].port.drop_rx = drop_first_accept
    key = w.stations[A].runtime.connect(B, (IM.app,))
    w.run(120_000)
    accepts = [f.body for _, f in w.sent(B, FrameType.SESSION_ACCEPT)]
    w.expect(
        len(accepts) >= 2 and all(a == accepts[0] for a in accepts), "ACCEPT not resent from cache"
    )
    w.expect(len(w.stations[B].runtime.sessions) == 1, "more than one session at B")
    w.expect(w.stations[A].runtime.sessions[key].state.phase is Phase.CONNECTED, "A not connected")
    w.expect(len(w.connected(B)) == 1, "B not connected")
    check_invariants(w)
    return w.problems


def s03(seed: int) -> list[str]:
    """Lost first initiator frame: B stays ACCEPTED; the next frame connects it."""
    w = world(seed, config(A), config(B))
    lost = {"n": 0}

    def drop_first_probe(data: bytes) -> bool:
        if decode_envelope(data, CTX).header.type is FrameType.LINK_PROBE and lost["n"] == 0:
            lost["n"] = 1
            return True
        return False

    w.stations[B].port.drop_rx = drop_first_probe
    w.stations[A].runtime.connect(B, (IM.app,))
    phases = []
    for _ in range(60):
        w.run(1_000)
        sessions = list(w.stations[B].runtime.sessions.values())
        phases.append(sessions[0].state.phase if sessions else None)
    w.expect(Phase.ACCEPTED in phases, "B never waited in ACCEPTED")
    w.expect(phases[-1] is Phase.CONNECTED, "B not connected by the next frame")
    w.expect(len(w.stations[B].runtime.sessions) == 1, "more than one session at B")
    check_invariants(w)
    return w.problems


def s04(seed: int) -> list[str]:
    """No common link profile: REJECT reason 2."""
    w = World(seed, Simulation(seed, channel(seed)))
    w.add(config(A))
    w.add(config(B, links=(OTHER_LINK,)), link_profiles=(OTHER_LINK,))
    w.run(START)
    key = w.stations[A].runtime.connect(B, (IM.app,))
    w.run(60_000)
    rejects = [f.body.reason for _, f in w.sent(B, FrameType.SESSION_REJECT)]  # type: ignore[union-attr]
    w.expect(rejects[:1] == [2], f"rejects {rejects}")
    w.expect(w.stations[A].runtime.sessions[key].state.phase is Phase.CLOSED, "A not closed")
    w.expect(
        any(n.kind == "rejected" and n.reason == 2 for _, _, n in w.stations[A].runtime.notes),
        "no report",
    )
    check_invariants(w)
    return w.problems


def s05(seed: int) -> list[str]:
    """ACCEPT selecting an unoffered profile: the initiator fails locally, sends nothing."""
    w = world(seed, config(A), config(B))
    w.stations[B].port.drop_rx = lambda frame: True  # only the forged answer reaches A
    rt = w.stations[A].runtime
    key = rt.connect(B, (IM.app,))
    while not w.sent(A, FrameType.SESSION_REQUEST):
        w.run(100)
    w.run(5_000)  # the request is on the air and over; the "answer" follows it
    request = rt.sessions[key].state.request
    assert request is not None
    sid = request.initiator_half << 16 | 0x5555
    bad = SessionAccept(
        request.request_id, sid, Capability(0), 4096, 64, OTHER_LINK, (ChannelResult(0, ()),), ()
    )
    forged = Frame(DiscoveryHeader(FrameType.SESSION_ACCEPT, 1234, B, A), bad)
    rt.receive(encode_frame(forged))
    at = w.sim.now_ms
    w.run(60_000)
    w.expect(rt.sessions[key].state.phase is Phase.CLOSED, "A did not fail")
    w.expect(any(n.kind == "unsupported_feature" for _, _, n in rt.notes), "no local report")
    w.expect(w.sent(A, after=at + 1) == [], "A sent something after the bad ACCEPT")
    w.stations[B].port.drop_rx = None
    check_invariants(w)
    return w.problems


def _glare(seed: int, collide: bool) -> list[str]:
    w = world(seed, config(A), config(B))
    if not collide:  # B calls a moment later, after A's request has arrived
        w.stations[A].runtime.connect(B, (IM.app,))
        w.run(random.Random(seed).randint(0, 200))
    w.stations[B].runtime.connect(A, (IM.app,))
    if collide:
        w.stations[A].runtime.connect(B, (IM.app,))  # both key at the same moment
    w.run(240_000)
    up_a, up_b = w.connected(A), w.connected(B)
    if not up_a and not up_b and not _request_heard(w):
        # Every request of both stations collided, up to the retry limit: a clean,
        # bounded failure, which random backoff makes rare but cannot exclude
        # (decision 0046). Both report it, and the invariants still hold.
        for call in (A, B):
            kinds = [n.kind for _, _, n in w.stations[call].runtime.notes]
            w.expect("failed" in kinds, f"{call} did not report the failed setup")
        check_invariants(w)
        return w.problems
    w.expect(len(up_a) == len(up_b) == 1, f"{len(up_a)} and {len(up_b)} sessions")
    if up_a and up_b:
        w.expect(up_a[0].session_id == up_b[0].session_id, "different sessions")
        if not collide:
            # QD1ABC is lower than SV1TEU: its request wins (spec 6.7).
            w.expect(not up_b[0].responder, "the higher station's request won")
    check_invariants(w)
    return w.problems


def _request_heard(w: World) -> bool:
    """True if either station decoded a SESSION_REQUEST of the other."""
    return any(
        r["dir"] == "rx"
        and decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type is FrameType.SESSION_REQUEST
        for r in w.sim.capture.records
    )


def s06(seed: int) -> list[str]:
    """Glare, both heard: one session; the lower callsign's request wins."""
    return _glare(seed, collide=False)


def s07(seed: int) -> list[str]:
    """Glare with colliding requests: backoff resolves it within the retry limit."""
    return _glare(seed, collide=True)


def s08(seed: int) -> list[str]:
    """Busy station: an explicit REJECT reason 1, never silence."""
    w = world(seed, config(A), config(B, max_sessions=1), config(C))
    w.stations[C].runtime.connect(B, (IM.app,))
    w.run(60_000)
    w.expect(len(w.connected(B)) == 1, "B has no first session")
    key = w.stations[A].runtime.connect(B, (IM.app,))
    w.run(60_000)
    rejects = [f.body.reason for _, f in w.sent(B, FrameType.SESSION_REJECT)]  # type: ignore[union-attr]
    w.expect(rejects[:1] == [1], f"rejects {rejects}")
    w.expect(w.stations[A].runtime.sessions[key].state.phase is Phase.CLOSED, "A not closed")
    check_invariants(w)
    return w.problems


def s09(seed: int) -> list[str]:
    """Session ID halves: never zero, unique among open sessions, not reused within the horizon."""
    w = world(seed, config(A), config(B), config(C))
    ids: dict[str, list[int]] = {A: [], C: []}  # a call can fail: each caller's own
    for _ in range(12):
        ka = w.stations[A].runtime.connect(B, (IM.app,))
        kc = w.stations[C].runtime.connect(B, (IM.app,))
        w.run(60_000)
        open_b = [s.session_id for s in w.connected(B)]
        # Each initiator holds at most one session with B (decision 0046). B may
        # still hold one its initiator closed: a DISCONNECT lost in a collision
        # leaves it to B's silence timeout (spec 8.2), checked once settled below
        # (decision 0098).
        for call in (A, C):
            held = len(w.connected(call))
            w.expect(held <= 1, f"{call} holds {held} sessions with B")
        w.expect(
            len({sid & 0xFFFF for sid in open_b if sid}) == len(open_b), "responder halves clash"
        )
        for call, key in ((A, ka), (C, kc)):
            st = w.stations[call]
            sid = st.runtime.sessions[key].session_id
            if sid is not None:
                ids[call].append(sid)
                w.expect(sid >> 16 != 0 and sid & 0xFFFF != 0, "zero half")
            st.runtime.disconnect(key)
        w.run(60_000)
    for call, sids in ids.items():
        w.expect(len({sid >> 16 for sid in sids}) == len(sids), f"{call} reused a half with B")
        w.expect(len({sid & 0xFFFF for sid in sids}) == len(sids), f"B reused a half with {call}")
    check_invariants(w)
    # Settled: every session open at B is one its initiator holds too.
    initiators = {s.session_id for call in (A, C) for s in w.connected(call)}
    w.expect(
        {s.session_id for s in w.connected(B)} <= initiators,
        "B still holds a session its initiator closed",
    )
    return w.problems


def s10(seed: int) -> list[str]:
    """Channels accepted for some, rejected for others: session up, only accepted ones usable."""
    w = world(seed, config(A), config(B))
    key = w.stations[A].runtime.connect(B, (IM.app, TEL))
    w.run(60_000)
    s = w.stations[A].runtime.sessions[key]
    w.expect(s.state.phase is Phase.CONNECTED, "session not up")
    w.expect(s.channels is not None and s.channels.open_numbers() == [1], "wrong channels open")
    peer = w.connected(B)
    w.expect(bool(peer) and peer[0].channels.open_numbers() == [1], "B's channels differ")
    check_invariants(w)
    return w.problems


SCENARIOS: dict[str, Callable[[int], list[str]]] = {
    "S01": s01,
    "S02": s02,
    "S03": s03,
    "S04": s04,
    "S05": s05,
    "S06": s06,
    "S07": s07,
    "S08": s08,
    "S09": s09,
    "S10": s10,
}


def run(scenario: str, seeds: range | None = None) -> list[str]:
    seeds = seeds if seeds is not None else range(1, SEEDS + 1)
    problems: list[str] = []
    for seed in seeds:
        problems += SCENARIOS[scenario](seed)
    return problems


# ------------------------------------------------- beyond the catalogue


def recovery_budget(seed: int) -> list[str]:
    """Repeated fades: every recovery ends within its budget, and a new budget
    starts only after the peer was heard again (decision 0027)."""
    from pyrsos.sim import GilbertElliott

    model = PathModel(
        delay_ms=random.Random(seed).randint(0, 800),
        fading=GilbertElliott(mean_good_ms=240_000, mean_bad_ms=90_000),
    )
    w = World(seed, Simulation(seed, model))
    w.add(config(A))
    w.add(config(B))
    w.run(START)
    w.stations[A].runtime.connect(B, (IM.app,))
    w.run(4 * 3600 * 1000)
    rt = w.stations[A].runtime
    episode: int | None = None
    for t, _, note in rt.notes:
        if note.kind == "link_lost":
            w.expect(episode is None, "a new recovery began without the peer heard")
            episode = t
        elif note.kind in ("resumed", "unconfirmed_records") and episode is not None:
            w.expect(t - episode <= 180_000 + 60_000, f"recovery lasted {t - episode} ms")
            episode = None
    check_invariants(w)
    return w.problems


def overlapping_transmissions(w: World, x: str, y: str) -> int:
    """How often x and y were on the air at the same time."""

    def spans(call: str) -> list[tuple[int, int]]:
        return [
            (t, t + 3_000)
            for r in w.sim.capture.records
            if r["station"] == call and r["dir"] == "tx"
            for t in [r["t"]]
        ]

    return sum(1 for a0, a1 in spans(x) for b0, b1 in spans(y) if a0 < b1 and b0 < a1)
