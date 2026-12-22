# SPDX-License-Identifier: AGPL-3.0-or-later
"""Many stations on one channel, with and without QSY (T6.6; decision 0105).

Twelve stations in six pairs share the discovery frequency. Each pair's
initiator calls its responder; in two pairs both ends call at once (glare).
Every path between two stations of different pairs is audible or not, and each
has its own signal-to-noise ratio, so hidden terminals and capture happen.
Records go both ways in every pair at fixed times. A pair whose setup failed
calls again after a wait, as an operator or application would. With QSY, each
pair's session moves to a working frequency of its own 90 s after the pair
connects (decision 0108), whenever that is.

Everything else is drawn from the scenario's own stream before the run: the
paths, the calls, the waits before calling again and the records. When a pair
connects comes out of the run, and its move follows the first connection seen.
The channel's draws are keyed by path and send time and do not depend on
traffic (decision 0097). So the run with QSY and the run without differ only in
what the protocol does.

Each run checks invariants 1, 2 and 5 to 7 of spec 14.3, and over the whole
capture no burst while a radio settles, no discovery frame that opens a session
off the discovery frequency, no burst refused as not permitted and no station
stranded. It also accounts for every record (decision 0106), on every run: each
record its station started has exactly one outcome for its sender; one reported
ACCEPTED reached the receiving application, exactly once (invariant 3); none is
delivered twice, and none is delivered that no station started. A run keeps
what the T6.7 report needs: every record submitted, started and delivered, and
when each pair first connected.

The number of seeds is PYRSOS_SCENARIO_SEEDS: 20 in CI.
"""

from __future__ import annotations

import os
import random
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any

from pyrsos.codec.frames import QsyCandidate
from pyrsos.codec.registry import Capability
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.sim import PathModel, Simulation
from pyrsos.state import BeaconConfig, Phase, StationConfig
from pyrsos.state.records import Outcome, RecordDone
from pyrsos.transport.runtime import Answer, RuntimeConfig
from tests.scenarios import IM, SIM, START, World, channel, check_invariants
from tests.scenarios_qsy import QSY, on_the_air
from tests.sim_runtime import CHANNEL_PROFILE, runtime_station

SEEDS = int(os.environ.get("PYRSOS_SCENARIO_SEEDS", "20"))
PAIRS = 6
INITIATORS = [f"Q{letter}1I" for letter in "ABCDEF"[:PAIRS]]
RESPONDERS = [f"Q{letter}2R" for letter in "ABCDEF"[:PAIRS]]
GLARE = (1, 4)  # pairs whose responder calls back at the same moment
AUDIBLE = 0.7  # chance that a path between two stations of different pairs is audible
SNR_DB = (5.0, 25.0)
CALLS_WITHIN_MS = 30_000  # every initiator calls within this, so requests collide
TRAFFIC_MS = 25 * 60_000  # records are submitted over this, after the calls
RECORDS = 5  # per direction and pair
MOVE_AFTER_MS = 90_000  # a session moves this long after its pair connected (0108)
END_MS = START + 30 * 60_000  # every session is closed then
PUMP_MS = 5_000  # how often the stations' outboxes try again
REDIAL_MS = (30_000, 120_000)  # the wait before calling again after a failed setup


def working_hz(pair: int) -> int:
    """Each pair's own working frequency, 5 kHz apart, clear of discovery."""
    return 7_110_000 + 5_000 * pair


@dataclass(frozen=True)
class Submission:
    """A record an application asks to send: from ``src`` to ``dst`` at ``at_ms``."""

    at_ms: int
    pair: int
    src: str
    dst: str
    data: bytes


@dataclass
class Plan:
    """Everything a run does, drawn before it starts."""

    paths: dict[tuple[str, str], PathModel]
    calls: list[int]  # per pair, when the initiator calls
    redials: list[list[int]]  # per pair, the waits before each call again
    submissions: list[Submission]


def plan(seed: int) -> Plan:
    rng = random.Random(f"many:{seed}")
    base = channel(seed)
    stations = INITIATORS + RESPONDERS
    pair_of = {call: i for i, call in enumerate(INITIATORS)} | {
        call: i for i, call in enumerate(RESPONDERS)
    }
    paths: dict[tuple[str, str], PathModel] = {}
    for n, x in enumerate(stations):
        for y in stations[n + 1 :]:
            audible = pair_of[x] == pair_of[y] or rng.random() < AUDIBLE
            paths[(x, y)] = replace(base, audible=audible, snr_db=rng.uniform(*SNR_DB))
    calls = [START + rng.randrange(CALLS_WITHIN_MS) for _ in range(PAIRS)]
    redials = [[rng.randrange(*REDIAL_MS) for _ in range(40)] for _ in range(PAIRS)]
    submissions = []
    for pair in range(PAIRS):
        ends = (INITIATORS[pair], RESPONDERS[pair])
        for src, dst in (ends, ends[::-1]):
            for k in range(RECORDS):
                at = calls[pair] + 2 * 60_000 + rng.randrange(TRAFFIC_MS)
                size = rng.randrange(20, 400)
                data = f"{src}>{dst} #{k} ".encode().ljust(size, b".")
                submissions.append(Submission(at, pair, src, dst, data))
    submissions.sort(key=lambda s: (s.at_ms, s.src, s.data))
    return Plan(paths, calls, redials, submissions)


def config(call: str, qsy: bool) -> RuntimeConfig:
    caps = Capability.DATAGRAM | (Capability.QSY if qsy else Capability(0))
    station = StationConfig(call, (SIM,), caps, 4096, 64)
    beacon = BeaconConfig(call, caps, CHANNEL_PROFILE, (LinkProfiles((SIM,)),))
    return RuntimeConfig(
        station,
        (IM,),
        auto_accept=True,
        qsy=QSY if qsy else None,
        beacon=beacon,
        beacons_on=True,
    )


@dataclass
class Run:
    """One run of the plan, with or without QSY."""

    seed: int
    qsy: bool
    plan: Plan = field(init=False)
    w: World = field(init=False)
    outbox: list[Submission] = field(default_factory=list)
    # What the stations took from the outboxes: submission, when, and the
    # session key, channel and record ID they gave it.
    started: list[tuple[Submission, int, int, int, int]] = field(default_factory=list)
    connected_at: list[int | None] = field(default_factory=lambda: [None] * PAIRS)
    attempts: list[int] = field(default_factory=lambda: [0] * PAIRS)  # calls per pair
    redial_at: list[int | None] = field(default_factory=lambda: [None] * PAIRS)
    move_at: list[int | None] = field(default_factory=lambda: [None] * PAIRS)  # move due

    def __post_init__(self) -> None:
        self.plan = plan(self.seed)
        self.w = World(self.seed, Simulation(self.seed, channel(self.seed)))
        for call in INITIATORS + RESPONDERS:
            st = runtime_station(self.w.sim, config(call, self.qsy))
            self.w.stations[call] = st
        for (x, y), model in self.plan.paths.items():
            self.w.sim.channel.set_link(x, y, model)
        for st in self.w.stations.values():
            # The receiving application accepts every whole record (spec 7.5).
            st.runtime.register_application(IM.app, lambda record: Answer(True))
            st.runtime.start()
        sim = self.w.sim
        for pair, at in enumerate(self.plan.calls):
            sim.schedule(at, lambda pair=pair: self._call(pair))
        for sub in self.plan.submissions:
            sim.schedule(sub.at_ms, lambda sub=sub: self.outbox.append(sub))
        sim.schedule(START, self._pump)
        sim.schedule(END_MS, self._close)

    def run(self) -> list[str]:
        self.w.run(END_MS + 60_000 - self.w.sim.now_ms)
        check_invariants(self.w)  # 30 more minutes, then spec 14.3
        on_the_air(self.w)
        self._account()
        if self.qsy:  # each move falls due 90 s after its pair connected (decision 0108)
            for pair, at in enumerate(self.connected_at):
                due = None if at is None or at + MOVE_AFTER_MS >= END_MS else at + MOVE_AFTER_MS
                self.w.expect(
                    self.move_at[pair] == due,
                    f"pair {pair}: move due at {self.move_at[pair]}, expected {due}",
                )
        return self.w.problems

    def outcomes(self) -> dict[tuple[str, int, int, int], list[Any]]:
        """Each record's outcomes for its sender, by (station, key, channel, ID)."""
        found: dict[tuple[str, int, int, int], list[Any]] = {}
        for call, st in self.w.stations.items():
            for _, key, result in st.runtime.record_results:
                if isinstance(result, RecordDone):
                    found.setdefault((call, key, result.channel, result.record_id), []).append(
                        result.outcome
                    )
        return found

    def delivered(self) -> Counter[bytes]:
        """How often each record's data reached a receiving application."""
        return Counter(
            rec.data for st in self.w.stations.values() for _, _, rec in st.runtime.received_records
        )

    def _account(self) -> None:
        """The hard checks of decision 0106, on every run."""
        w, outcomes, delivered = self.w, self.outcomes(), self.delivered()
        for sub, _, key, number, record_id in self.started:
            ends = outcomes.get((sub.src, key, number, record_id), [])
            w.expect(len(ends) == 1, f"{sub.data[:16]!r} has {len(ends)} outcomes")
            if ends == [Outcome.ACCEPTED]:
                w.expect(delivered[sub.data] == 1, f"{sub.data[:16]!r} ACCEPTED, not delivered")
        twice = [data[:16] for data, n in delivered.items() if n > 1]
        w.expect(twice == [], f"delivered more than once: {twice[:3]}")
        started = {sub.data for sub, *_ in self.started}
        phantom = [data[:16] for data in delivered if data not in started]
        w.expect(phantom == [], f"delivered but never started: {phantom[:3]}")

    # ------------------------------------------------------------ traffic

    def _call(self, pair: int) -> None:
        init, resp = INITIATORS[pair], RESPONDERS[pair]
        self.w.stations[init].runtime.connect(resp, (IM.app,))
        if pair in GLARE and self.attempts[pair] == 0:
            self.w.stations[resp].runtime.connect(init, (IM.app,))
        self.attempts[pair] += 1

    def _open(self, call: str, peer: str) -> bool:
        """Whether the station has a session with ``peer`` that is not closed."""
        sessions = self.w.stations[call].runtime.sessions.values()
        return any(s.peer == peer and s.state.phase is not Phase.CLOSED for s in sessions)

    def _redial(self) -> None:
        """A pair with no session left on either side calls again, after its next
        drawn wait (decision 0105)."""
        now = self.w.sim.now_ms
        for pair in range(PAIRS):
            init, resp = INITIATORS[pair], RESPONDERS[pair]
            if not self.attempts[pair] or self._open(init, resp) or self._open(resp, init):
                self.redial_at[pair] = None
                continue
            if self.redial_at[pair] is None:
                waits = self.plan.redials[pair]
                self.redial_at[pair] = now + waits[(self.attempts[pair] - 1) % len(waits)]
            elif now >= self.redial_at[pair]:  # type: ignore[operator]
                self.redial_at[pair] = None
                self._call(pair)

    def _session(self, call: str, peer: str) -> Any:
        """The station's connected session with ``peer``, if any."""
        return next((s for s in self.w.connected(call) if s.peer == peer), None)

    def _move(self, pair: int) -> None:
        self.move_at[pair] = self.w.sim.now_ms
        init, resp = INITIATORS[pair], RESPONDERS[pair]
        session = self._session(init, resp) or self._session(resp, init)
        if session is None:
            return  # not connected yet: no move this run
        owner = init if self._session(init, resp) is session else resp
        candidates = (QsyCandidate(working_hz(pair), CHANNEL_PROFILE),)
        self.w.stations[owner].runtime.move(session.key, candidates)

    def _pump(self) -> None:
        """Each station's outbox: a record starts once its session is connected
        with a channel open, as an application would retry it."""
        waiting = []
        for sub in self.outbox:
            session = self._session(sub.src, sub.dst)
            started = None
            if session is not None and session.channels is not None:
                numbers = session.channels.open_numbers()
                rt = self.w.stations[sub.src].runtime
                if numbers:
                    started = rt.send_record(session.key, numbers[0], sub.data)
            if started is None or session is None:
                waiting.append(sub)
            else:
                channel = session.channels.open_numbers()[0]
                self.started.append((sub, self.w.sim.now_ms, session.key, channel, started))
        self.outbox = waiting
        for pair in range(PAIRS):
            init, resp = INITIATORS[pair], RESPONDERS[pair]
            if self.connected_at[pair] is None and (
                self._session(init, resp) or self._session(resp, init)
            ):
                self.connected_at[pair] = self.w.sim.now_ms
                if self.qsy:  # the session moves once it has settled (decision 0108)
                    at = self.w.sim.now_ms + MOVE_AFTER_MS
                    if at < END_MS:  # no move once the sessions are closed
                        self.w.sim.schedule(at, lambda pair=pair: self._move(pair))
        if self.w.sim.now_ms < END_MS:
            self._redial()
            self.w.sim.schedule(self.w.sim.now_ms + PUMP_MS, self._pump)

    def _close(self) -> None:
        for st in self.w.stations.values():
            for session in list(st.runtime.sessions.values()):
                if session.state.phase is not Phase.CLOSED and not session.responder:
                    st.runtime.disconnect(session.key)


def run(seed: int, qsy: bool) -> list[str]:
    return [f"{'with' if qsy else 'without'} QSY: {p}" for p in Run(seed, qsy).run()]
