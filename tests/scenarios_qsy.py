# SPDX-License-Identifier: AGPL-3.0-or-later
"""QSY scenarios Q01 to Q03 of spec 14 (T6.4; decisions 0101 to 0103).

Two stations with QSY and beacons on connect on the discovery frequency and the
initiator moves the session to a working frequency, while the seed chooses the
channel's delay and jitter and what is lost on the way. The beacons keep
discovery frames due throughout, so the rules about when they may go out are
exercised. Each run checks the scenario's own
outcome, invariants 1, 2 and 5 to 7 of spec 14.3, and these, on every run:

- nothing is sent while a station's radio settles after a retune;
- no discovery frame that announces a station or opens a session goes out off
  the discovery frequency; RESUME and RESUME_ACK go where their session is;
- the radio refuses no burst: every one is inside the permitted band;
- once settled, both stations are on the same frequency, connected, and a record
  still goes through;
- once the session closes, both stations are back on the discovery frequency
  (decision 0101 point 19).

The capture is checked after the 30 minutes of invariant 1 and the close, so the
time the stations spend on the working frequency is covered. With this traffic
nothing is ever due while a radio settles, even without the silence rule: the
runtime's dial changes only once settled, and the transaction's queued frames are
withdrawn at the retune (decision 0103). The check stays, behind those two.

The number of seeds per scenario is PYRSOS_SCENARIO_SEEDS: 20 in CI.
"""

from __future__ import annotations

import os
import random
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from pyrsos.codec import DiscoveryHeader, decode_envelope
from pyrsos.codec.frames import QsyCandidate, QsyPropose, Resume
from pyrsos.codec.registry import Capability, FrameType, ResumeCause
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.sim import PathModel, Simulation
from pyrsos.state import BeaconConfig, Phase, QsyConfig, StationConfig
from pyrsos.state.interface import Event, Step
from pyrsos.state.qsy import QsyInitiator, QsyResponder, QsyState
from pyrsos.transport.runtime import RECOVERY_FRAMES, RuntimeConfig
from tests.scenarios import CTX, IM, SIM, START, World, channel, check_invariants
from tests.sim_runtime import BAND_HZ, CHANNEL_PROFILE, DIAL_HZ, PASSBAND_HZ

SEEDS = int(os.environ.get("PYRSOS_SCENARIO_SEEDS", "20"))
A, B = "SV1TEU", "QD1ABC"
WORKING = 7_150_000
QSY = QsyConfig(
    discovery_hz=DIAL_HZ,
    passband_hz=PASSBAND_HZ,
    credit=64,
    reachable_hz=(BAND_HZ,),
    authorized=frozenset({CHANNEL_PROFILE}),
    bands_hz=MappingProxyType({CHANNEL_PROFILE: (BAND_HZ,)}),
)
MOVE_MS = 420_000  # a move, or a failed one with its recovery, with room


def config(call: str) -> RuntimeConfig:
    caps = Capability.DATAGRAM | Capability.QSY
    station = StationConfig(call, (SIM,), caps, 4096, 64)
    beacon = BeaconConfig(call, caps, CHANNEL_PROFILE, (LinkProfiles((SIM,)),))
    return RuntimeConfig(station, (IM,), auto_accept=True, qsy=QSY, beacon=beacon, beacons_on=True)


def losing(ftype: FrameType, count: int) -> Callable[[bytes], bool]:
    """Loses the first ``count`` frames of a type on arrival, copies included."""
    lost = 0

    def drop(data: bytes) -> bool:
        nonlocal lost
        if decode_envelope(data, CTX).header.type is not ftype or lost >= count:
            return False
        lost += 1
        return True

    return drop


@contextmanager
def instants() -> Iterator[dict[int, list[int]]]:
    """Every transition instant each QSY machine fixes, by machine."""
    fixed: dict[int, list[int]] = {}
    originals = (QsyInitiator.step, QsyResponder.step)

    def spy(original: Callable[..., Step[QsyState]]) -> Callable[..., Step[QsyState]]:
        def step(self: Any, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
            result = original(self, state, event, now_ms)
            new = result.state.instant_ms
            if new is not None and new != state.instant_ms:
                fixed.setdefault(id(self), []).append(new)
            return result

        return step

    QsyInitiator.step = spy(originals[0])  # type: ignore[method-assign]
    QsyResponder.step = spy(originals[1])  # type: ignore[method-assign]
    try:
        yield fixed
    finally:
        QsyInitiator.step, QsyResponder.step = originals  # type: ignore[method-assign]


class Move:
    """Two QSY stations, connected, the initiator asking to move."""

    def __init__(self, seed: int, path: PathModel | None = None) -> None:
        self.w = World(seed, Simulation(seed, path or channel(seed)))
        self.a, self.b = self.w.add(config(A)), self.w.add(config(B))
        self.w.run(START)
        self.key = self.a.runtime.connect(B, (IM.app,))
        self.w.run(60_000)
        self.w.expect(self.session(A).state.phase is Phase.CONNECTED, "A not connected")

    def session(self, call: str) -> Any:
        if call == A:
            return self.a.runtime.sessions[self.key]
        sid = self.a.runtime.sessions[self.key].session_id or 0
        return self.b.runtime.session_for(sid)

    def machine(self, call: str) -> object:
        return self.session(call).qsy_machine

    def move(self) -> int:
        at = self.w.sim.now_ms
        self.a.runtime.move(self.key, (QsyCandidate(WORKING, CHANNEL_PROFILE),))
        self.w.run(MOVE_MS)
        return at

    def where(self) -> tuple[int | None, int | None]:
        return self.a.runtime.dial_hz, self.b.runtime.dial_hz

    def check(self) -> list[str]:
        settled(self)
        check_invariants(self.w)
        self.a.runtime.disconnect(self.key)
        self.w.run(120_000)
        self.w.expect(self.where() == (DIAL_HZ, DIAL_HZ), f"after closing: {self.where()}")
        on_the_air(self.w)
        return self.w.problems


def on_the_air(w: World) -> None:
    """Over the whole capture: no burst while settling, no discovery frame off the
    discovery frequency, no burst the radio refused, no station stranded."""
    for call, st in w.stations.items():
        tunes = [r for r in w.sim.capture.records if r["station"] == call and r["dir"] == "tune"]
        dial, changes = DIAL_HZ, [(r["t"], r["dial"]) for r in tunes]
        for r in w.sim.capture.records:
            if r["station"] != call or r["dir"] != "tx":
                continue
            for tune in tunes:
                w.expect(
                    not tune["t"] <= r["t"] < tune["t"] + tune["settle_ms"],
                    f"{call} sent at {r['t']} while settling after the retune at {tune['t']}",
                )
            dial = next((d for t, d in reversed(changes) if t <= r["t"]), DIAL_HZ)
            header = decode_envelope(bytes.fromhex(r["frame"]), CTX).header
            opening = isinstance(header, DiscoveryHeader) and header.type not in RECOVERY_FRAMES
            w.expect(
                not opening or dial == DIAL_HZ,
                f"{call} sent {header.type.name} at {r['t']} off the discovery frequency",
            )
        refused = [note for _, note in st.runtime.log if note.startswith("radio refused")]
        w.expect(refused == [], f"{call} radio refused {refused[:3]}")
        w.expect(not st.runtime.stranded, f"{call} stranded")


def settled(m: Move) -> None:
    """One frequency, both connected, and data still flows."""
    w = m.w
    a_dial, b_dial = m.where()
    w.expect(a_dial == b_dial, f"A on {a_dial}, B on {b_dial}")
    w.expect(
        w.sim.channel.dial_at(A, w.sim.now_ms) == w.sim.channel.dial_at(B, w.sim.now_ms),
        "the radios are on different frequencies",
    )
    for call in (A, B):
        w.expect(m.session(call).state.phase is Phase.CONNECTED, f"{call} not connected")
    channels = m.session(A).channels
    if channels is None or not channels.open_numbers():
        w.expect(False, "no channel open")
        return
    before = len(m.b.runtime.received_records)
    m.a.runtime.send_record(m.key, channels.open_numbers()[0], b"after the move")
    w.run(120_000)
    after = [rec.data for _, _, rec in m.b.runtime.received_records[before:]]
    w.expect(after == [b"after the move"], f"a record after the move: {after}")


# ------------------------------------------------------------------ scenarios


def q01(seed: int) -> list[str]:
    """Lost COMMIT, lost COMMIT_ACK: both follow the schedule or both recover."""
    rng = random.Random(f"q01:{seed}")
    m = Move(seed)
    m.b.port.drop_rx = losing(FrameType.QSY_COMMIT, rng.randint(0, 4))
    m.a.port.drop_rx = losing(FrameType.QSY_COMMIT_ACK, rng.randint(0, 4))
    with instants() as fixed:
        m.move()
    got_commit = bool(fixed.get(id(m.machine(B))))
    both = (WORKING, WORKING) if got_commit else (DIAL_HZ, DIAL_HZ)
    m.w.expect(m.where() == both, f"B {'got' if got_commit else 'missed'} COMMIT: {m.where()}")
    m.b.port.drop_rx = m.a.port.drop_rx = None
    return m.check()


def q02(seed: int) -> list[str]:
    """Duplicate or delayed COMMIT: the responder's instant never changes, and it
    stays within the relative timing bound of the initiator's.

    The two instants differ by how late the responder learns of a COMMIT after the
    initiator's TX completion, plus the rounding of a repeat's remaining delay. In
    Pyrsos-SIM that lateness is the path delay (up to 800 ms), its jitter (up to
    300 ms) and, for a copy, its extra delay (up to 800 ms): 1.9 s at most, and the
    rounding takes under 100 ms more, always earlier. So the worst-case relative
    uncertainty of spec 3.6 stays within the 2 s bound, which is what QSY requires.
    The simulated adapters declare no timestamp bounds yet: T6.5 does, with Q04
    sweeping a timing error beyond the bound and Q05 an adapter that fails it."""
    rng = random.Random(f"q02:{seed}")
    path = replace(channel(seed), duplicate=0.5, duplicate_ms=rng.randint(0, 800))
    m = Move(seed, path)
    m.b.port.drop_rx = losing(FrameType.QSY_COMMIT, rng.randint(0, 2))  # a repeat fixes it
    with instants() as fixed:
        m.move()
    a_instants, b_instants = fixed.get(id(m.machine(A)), []), fixed.get(id(m.machine(B)), [])
    m.w.expect(len(a_instants) == 1, f"A fixed {a_instants}")
    m.w.expect(len(b_instants) == 1, f"B fixed {b_instants}")
    if a_instants and b_instants:
        gap = abs(a_instants[0] - b_instants[0])
        m.w.expect(gap <= QSY.relative_timing_bound_ms, f"instants {gap} ms apart")
    m.w.expect(m.where() == (WORKING, WORKING), f"not moved: {m.where()}")
    m.b.port.drop_rx = None
    return m.check()


def q03(seed: int) -> list[str]:
    """The responder never gets COMMIT: the initiator moves alone, comes back, and
    RESUME with the matching transition ID reconnects."""
    m = Move(seed)
    m.b.port.drop_rx = losing(FrameType.QSY_COMMIT, 10**6)
    moved_at = m.move()
    proposes = [f.body for _, f in m.w.sent(A, FrameType.QSY_PROPOSE, moved_at)]
    resumes = [f.body for _, f in m.w.sent(A, FrameType.RESUME, moved_at)]
    tid = proposes[0].transition_id if proposes and isinstance(proposes[0], QsyPropose) else None
    m.w.expect(
        bool(resumes)
        and all(
            isinstance(r, Resume) and r.cause is ResumeCause.QSY_FAILURE and r.transition_id == tid
            for r in resumes
        ),
        f"RESUME {resumes[:2]} for transaction {tid}",
    )
    a_tunes = [
        r["dial"] for r in m.w.sim.capture.records if r["station"] == A and r["dir"] == "tune"
    ]
    b_tunes = [r for r in m.w.sim.capture.records if r["station"] == B and r["dir"] == "tune"]
    m.w.expect(a_tunes == [WORKING, DIAL_HZ], f"A tuned {a_tunes}")
    m.w.expect(b_tunes == [], "B retuned without a COMMIT")
    m.w.expect(m.where() == (DIAL_HZ, DIAL_HZ), f"not back on discovery: {m.where()}")
    m.b.port.drop_rx = None
    return m.check()


SCENARIOS: dict[str, Callable[[int], list[str]]] = {"Q01": q01, "Q02": q02, "Q03": q03}


def run(scenario: str, seeds: range | list[int] | None = None) -> list[str]:
    seeds = seeds if seeds is not None else range(1, SEEDS + 1)
    problems: list[str] = []
    for seed in seeds:
        problems += SCENARIOS[scenario](seed)
    return problems
