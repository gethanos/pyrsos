# SPDX-License-Identifier: AGPL-3.0-or-later
"""QSY scenarios Q01 to Q05 of spec 14 (T6.4, T6.5; decisions 0101 to 0104).

Two stations with QSY and beacons on connect on the discovery frequency and the
initiator moves the session to a working frequency, while the seed chooses the
channel's delay and jitter and what is lost on the way. The beacons keep
discovery frames due throughout, so the rules about when they may go out are
exercised. Each run checks the scenario's own
outcome, invariants 1, 2 and 5 to 7 of spec 14.3, and these, on every run:

- nothing is sent while a station's radio settles after a retune;
- no burst the transmit controller refuses as not permitted (profile or band);
- no discovery frame that announces a station or opens a session goes out off
  the discovery frequency; RESUME and RESUME_ACK go where their session is;
- once settled, both stations are on the same frequency, connected, and a record
  still goes through;
- once the session closes, both stations are back on the discovery frequency
  (decision 0101 point 19).

The capture is checked after the 30 minutes of invariant 1 and the close, so the
time the stations spend on the working frequency is covered. With this traffic
nothing is ever due while a radio settles, even without the silence rule: the
runtime's dial changes only once settled, and the transaction's queued frames are
withdrawn at the retune (decision 0103). The check stays, behind those two.

Q04 and Q05 are T6.5's, about timing: Q04 makes the responder report every
received frame late, a timing error its adapter does not declare, and Q05 gives
one station an adapter that declares more uncertainty than QSY allows.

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
from tests.sim_runtime import (
    BAND_HZ,
    CHANNEL_PROFILE,
    DIAL_HZ,
    PASSBAND_HZ,
    RuntimeStation,
    runtime_station,
)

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
NOT_PERMITTED = {"radio refused: not_authorized", "radio refused: band"}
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

    def __init__(
        self,
        seed: int,
        path: PathModel | None = None,
        a: dict[str, int] | None = None,
        b: dict[str, int] | None = None,
    ) -> None:
        """``a`` and ``b``: each station's adapter timing (``runtime_station``)."""
        self.w = World(seed, Simulation(seed, path or channel(seed)))
        self.a, self.b = self._add(config(A), a or {}), self._add(config(B), b or {})
        self.w.run(START)
        self.key = self.a.runtime.connect(B, (IM.app,))
        for _ in range(18):  # up to 3 minutes: a late receiver slows the setup too
            self.w.run(10_000)
            if self.connected(A):
                break
        self.w.expect(self.connected(A), "A not connected")

    def _add(self, cfg: RuntimeConfig, timing: dict[str, int]) -> RuntimeStation:
        station = runtime_station(self.w.sim, cfg, **timing)
        self.w.stations[cfg.station.callsign] = station
        station.runtime.start()
        return station

    def session(self, call: str) -> Any:
        """The session at ``call``; None once it is closed and dropped."""
        mine = self.a.runtime.sessions.get(self.key)
        if call == A or mine is None:
            return mine
        return self.b.runtime.session_for(mine.session_id or 0)

    def connected(self, call: str) -> bool:
        session = self.session(call)
        return session is not None and session.state.phase is Phase.CONNECTED

    def machine(self, call: str) -> object:
        session = self.session(call)
        return None if session is None else session.qsy_machine

    def move(self) -> int:
        at = self.w.sim.now_ms
        self.a.runtime.move(self.key, (QsyCandidate(WORKING, CHANNEL_PROFILE),))
        self.w.run(MOVE_MS)
        return at

    def where(self) -> tuple[int, int]:
        """Where the two radios are, as the channel has them."""
        now = self.w.sim.now_ms
        return self.w.sim.channel.dial_at(A, now), self.w.sim.channel.dial_at(B, now)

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
    discovery frequency, no burst refused as not permitted, no station stranded."""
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
        # A burst outside what the station may use: the transmit controller's
        # permission refusals. Busy channels, listening and the duty cycle only
        # delay a burst, and the runtime handles them.
        refused = [note for _, note in st.runtime.log if note in NOT_PERMITTED]
        w.expect(refused == [], f"{call} radio refused {refused[:3]}")
        w.expect(not st.runtime.stranded, f"{call} stranded")


def settled(m: Move) -> None:
    """One frequency, both connected, and data still flows."""
    w = m.w
    a_dial, b_dial = m.where()
    w.expect(a_dial == b_dial, f"A on {a_dial}, B on {b_dial}")
    for station in (m.a, m.b):
        known = station.runtime.dial_hz
        w.expect(known in (None, a_dial), f"a runtime has the radio on {known}, not {a_dial}")
    for call in (A, B):
        w.expect(m.connected(call), f"{call} not connected")
    session = m.session(A)
    channels = None if session is None else session.channels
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


def q04(seed: int, late_ms: int) -> tuple[str, int | None, int | None, list[str]]:
    """The responder reports every received frame ``late_ms`` after its RX
    completion, which its adapter does not declare. Returned: how the move went,
    how far apart the two instants were, how long the initiator took from its
    retune to the rendezvous (None where there was none), and the problems.

    ``no session``: the error is so large that the session never formed.
    ``moved`` or ``recovered``: the stations end on one frequency, connected,
    with every invariant kept. ``lost``: they ended the move on different
    frequencies, the initiator connected on the working one after the responder's
    window had closed. Decision 0101 point 15 bounds that: the session must close
    on both sides, both radios back on the discovery frequency, none stranded."""
    m = Move(seed, b={"rx_late_ms": late_ms})
    if not m.connected(A):  # so late that no session forms: nothing to move
        return "no session", None, None, []
    with instants() as fixed:
        m.move()
    a_at, b_at = fixed.get(id(m.machine(A)), []), fixed.get(id(m.machine(B)), [])
    gap = abs(a_at[0] - b_at[0]) if a_at and b_at else None
    tuned = [t for t, note in m.a.runtime.log if note == f"retuning to {WORKING}"]
    met = [t for t, _, n in m.a.runtime.notes if n.kind == "qsy_moved"]
    rendezvous = met[0] - tuned[0] if tuned and met else None
    outcome = {(WORKING, WORKING): "moved", (DIAL_HZ, DIAL_HZ): "recovered"}.get(m.where(), "lost")
    if outcome != "lost":
        return outcome, gap, rendezvous, m.check()
    check_invariants(m.w)  # 30 minutes: every session ends CONNECTED or CLOSED
    for call, st in m.w.stations.items():
        still = [s for s in st.runtime.sessions.values() if s.state.phase is not Phase.CLOSED]
        m.w.expect(still == [], f"{call} still has {len(still)} session open")
    m.w.expect(m.where() == (DIAL_HZ, DIAL_HZ), f"not back on discovery: {m.where()}")
    on_the_air(m.w)
    return outcome, gap, rendezvous, m.w.problems


def q04_within(seed: int) -> list[str]:
    """Q04 inside the bound: a 500 ms error, with path delay and jitter up to
    1.1 s, keeps the instants within 2 s, and every move succeeds."""
    outcome, gap, _, problems = q04(seed, 500)
    if outcome != "moved" or gap is None or gap > QSY.relative_timing_bound_ms:
        problems = [*problems, f"seed {seed}: {outcome}, instants {gap} ms apart"]
    return problems


def q04_beyond(seed: int) -> list[str]:
    """Q04 beyond the bound, over spec 14's range: an error the seed picks from 0
    to 5 s. The move succeeds or both stations recover; none is lost there, and
    every invariant holds. Where moves start to be lost is the sweep's to report
    (decision 0104)."""
    late = random.Random(f"q04:{seed}").randrange(0, 5_001, 250)
    outcome, _, _, problems = q04(seed, late)
    if outcome == "lost":
        problems = [*problems, f"seed {seed}: the move was lost {late} ms late"]
    return problems


def q05(seed: int) -> list[str]:
    """One station's adapter declares 1.5 s of timing uncertainty, more than half
    the 2 s bound: that station offers no QSY, a move is refused, and the
    session carries records as before (decision 0101 point 2)."""
    slow = B if seed % 2 else A
    timing = {"timing_uncertainty_ms": 1_500}
    m = Move(seed, a=timing if slow == A else None, b=timing if slow == B else None)
    w = m.w
    w.expect(
        any(note.startswith("QSY off") for _, note in w.stations[slow].runtime.log),
        f"{slow} did not switch QSY off",
    )
    w.expect(m.machine(A) is None and m.machine(B) is None, "a QSY machine exists")
    m.move()
    w.expect(
        any(note.startswith("move refused") for _, note in m.a.runtime.log), "move not refused"
    )
    qsy_frames = [
        r
        for r in w.sim.capture.records
        if r["dir"] == "tx"
        and decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type.name.startswith("QSY")
    ]
    w.expect(qsy_frames == [], f"{len(qsy_frames)} QSY frames sent")
    w.expect(m.where() == (DIAL_HZ, DIAL_HZ), f"moved: {m.where()}")
    return m.check()


SCENARIOS: dict[str, Callable[[int], list[str]]] = {
    "Q01": q01,
    "Q02": q02,
    "Q03": q03,
    "Q04 within the bound": q04_within,
    "Q04 beyond the bound": q04_beyond,
    "Q05": q05,
}


def run(scenario: str, seeds: range | list[int] | None = None) -> list[str]:
    seeds = seeds if seeds is not None else range(1, SEEDS + 1)
    problems: list[str] = []
    for seed in seeds:
        problems += SCENARIOS[scenario](seed)
    return problems


def sweep(errors: list[int], seeds: range) -> list[str]:
    """Q04's report: per timing error, how the moves went, the largest gap between
    the instants and the median time from the initiator's retune to the
    rendezvous. ``python -m tests.scenarios_qsy`` prints it as a table."""
    rows = [
        "| Timing error | No session | Moved | Recovered | Lost | Problems | Largest gap "
        "| Median rendezvous |",
        "| --: | --: | --: | --: | --: | --: | --: | --: |",
    ]
    for late in errors:
        runs = [q04(seed, late) for seed in seeds]
        moved = sum(r[0] == "moved" for r in runs)
        recovered = sum(r[0] == "recovered" for r in runs)
        lost = sum(r[0] == "lost" for r in runs)
        none = sum(r[0] == "no session" for r in runs)
        problems = sum(bool(r[3]) for r in runs)
        gaps = [r[1] for r in runs if r[1] is not None]
        times = sorted(r[2] for r in runs if r[2] is not None)
        median = f"{times[len(times) // 2] / 1000:.1f} s" if times else "-"
        largest = f"{max(gaps) / 1000:.1f} s" if gaps else "-"
        rows.append(
            f"| {late / 1000:.1f} s | {none} | {moved} | {recovered} | {lost} | {problems} "
            f"| {largest} "
            f"| {median} |"
        )
    return rows


if __name__ == "__main__":
    # From 10 s ordinary sessions start losing the link whether or not they move:
    # the lateness nears the 15 s response wait (decision 0104).
    errors = list(range(0, 10_001, 1_000))
    print("\n".join(sweep(errors, range(1, SEEDS + 1))))
