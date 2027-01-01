# SPDX-License-Identifier: AGPL-3.0-or-later
"""The M4 record scenario: records both ways over an impaired channel with rate
control, checking invariants 1 to 3, 5 to 7, 9 and 10 on every run (T4.9).

Each seed chooses the channel: independent loss up to 15 %, duplication,
reordering, jitter, and an SNR between 1 and 14 dB that varies from burst to
burst, so rate changes are requested, refused, lost and rolled back. Both
stations send records, of one frame and of many, and each application accepts
most of them and rejects every fifth with reason 0x91.

A third of the seeds has two stations that take packed records (spec 7.2), and a third one
that does and one that does not.

Invariant 4 (a link ACK never changes record state) has nothing to act on
here: Pyrsos-SIM has no link ARQ. K01 and K03 check it on the fake adapter.
"""

from __future__ import annotations

import os
import random
from collections.abc import Iterator
from contextlib import contextmanager

from pyrsos.adapters.sim.rate import RateControl
from pyrsos.codec import ProfileRef
from pyrsos.codec.registry import Capability
from pyrsos.sim import PathModel, Simulation
from pyrsos.state import AppSupport, Outcome, Phase, RecordDone, StationConfig
from pyrsos.state.interface import Step
from pyrsos.state.records import RecordSender, SenderState
from pyrsos.transport.runtime import Answer, ReceivedRecord, RuntimeConfig
from tests.scenarios import World, check_invariants
from tests.sim_runtime import on_the_modem, runtime_station, waits

SEEDS = int(os.environ.get("PYRSOS_SCENARIO_SEEDS", "20"))
SIM = ProfileRef(0x8001, 1)
IM = AppSupport(ProfileRef(0x0001, 1))
A, B = "SV1TEU", "QD1ABC"
REJECTED_BY_APP = 0x91


@contextmanager
def mode_watch(problems: list[str], seed: int) -> Iterator[None]:
    """Invariant 10: a data burst goes in the confirmed mode, or in a pending one
    at most twice before the confirmation (spec A.5)."""
    original = RateControl.data_sent

    def checked(self: RateControl, mode: int) -> None:
        if mode != self.tx_confirmed and not (mode == self.tx_pending and self.tx_in_pending < 2):
            problems.append(
                f"seed {seed}: data burst in mode {mode}, confirmed {self.tx_confirmed}"
            )
        original(self, mode)

    RateControl.data_sent = checked  # type: ignore[method-assign]
    try:
        yield
    finally:
        RateControl.data_sent = original  # type: ignore[method-assign]


@contextmanager
def credit_watch(problems: list[str], seed: int) -> Iterator[None]:
    """Invariant 9: no new fragment beyond the credit. The sender spends one unit
    per new part, so the credit it holds may never go below zero."""
    original = RecordSender._send_new

    def checked(self: RecordSender, state: SenderState, now_ms: int) -> Step[SenderState]:
        step = original(self, state, now_ms)
        if step.state.credit < 0:
            problems.append(f"seed {seed}: credit {step.state.credit} after new fragments")
        return step

    RecordSender._send_new = checked  # type: ignore[method-assign]
    try:
        yield
    finally:
        RecordSender._send_new = original  # type: ignore[method-assign]


def records_run(seed: int) -> list[str]:
    rng = random.Random(f"records:{seed}")
    model = PathModel(
        loss=rng.uniform(0.0, 0.15),
        delay_ms=rng.randint(0, 600),
        jitter_ms=rng.randint(0, 300),
        duplicate=rng.uniform(0.0, 0.05),
        duplicate_ms=300,
        reorder=rng.uniform(0.0, 0.05),
        reorder_ms=1_500,
        snr_db=rng.uniform(1.0, 14.0),
        snr_spread_db=3.0,
    )
    w = World(seed, Simulation(seed, model))
    problems = w.problems
    with credit_watch(problems, seed), mode_watch(problems, seed):
        _run(w, rng)
    return problems


def _run(w: World, rng: random.Random) -> None:
    sim = w.sim
    packing = w.seed % 3  # 1: both stations take packed records, 2: only one of them does
    for call in (A, B):
        takes = packing == 1 or (packing == 2 and call == A)
        capabilities = Capability.DATAGRAM | (Capability.PACKED_RECORDS if takes else 0)
        cfg = RuntimeConfig(
            StationConfig(call, (SIM,), capabilities, 20_000, 64), (IM,), auto_accept=True
        )
        station = runtime_station(sim, cfg, duty_fraction=1.0, rate_control=True)
        w.stations[call] = station
        station.runtime.start()
    sim.run(until_ms=130_000)
    a, b = w.stations[A], w.stations[B]
    key = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 120_000)
    if a.runtime.sessions[key].state.phase is not Phase.CONNECTED:
        check_invariants(w)  # setup failed on this channel: M3's invariants still hold
        return
    sid = a.runtime.sessions[key].session_id
    peer = b.runtime.session_for(sid or 0)
    assert peer is not None
    decided: dict[str, dict[int, bool]] = {A: {}, B: {}}

    def application(station: str) -> object:
        def answer(record: ReceivedRecord) -> Answer:
            accept = record.record_id % 5 != 3
            decided[station][record.record_id] = accept
            return Answer(True) if accept else Answer(False, REJECTED_BY_APP)

        return answer

    b.runtime.register_application(IM.app, application(B))  # type: ignore[arg-type]
    a.runtime.register_application(IM.app, application(A))  # type: ignore[arg-type]
    plan = {
        A: [rng.choice((60, 400, 1_500)) for _ in range(6)],
        B: [rng.choice((60, 800)) for _ in range(4)],
    }
    keys = {A: key, B: peer.key}
    sent: dict[str, list[bytes]] = {A: [], B: []}
    content = random.Random(f"content:{w.seed}")
    for station, sizes in plan.items():
        for size in sizes:  # a third of it says nothing new, so that packing helps
            data = content.randbytes(size - size // 3)
            sent[station].append(data + data[: size // 3])
            w.stations[station].runtime.send_record(keys[station], 1, sent[station][-1])
    sim.run(until_ms=sim.now_ms + waits(1_800_000))

    for sender, receiver in ((A, B), (B, A)):
        rt = w.stations[sender].runtime
        done = [r for _, _, r in rt.record_results if isinstance(r, RecordDone)]
        w.expect(
            len(done) == len(plan[sender]),
            f"{sender}: {len(done)} of {len(plan[sender])} records ended",
        )
        for r in done:
            verdict = decided[receiver].get(r.record_id)
            # Invariant 3: ACCEPTED only after the receiving application accepted.
            if r.outcome is Outcome.ACCEPTED:
                w.expect(
                    verdict is True,
                    f"{sender} record {r.record_id} ACCEPTED, application said {verdict}",
                )
            if r.outcome is Outcome.REJECTED and r.reason == REJECTED_BY_APP:
                w.expect(
                    verdict is False,
                    f"{sender} record {r.record_id} rejected without the application",
                )
        got = [g.record_id for _, _, g in w.stations[receiver].runtime.received_records]
        w.expect(len(got) == len(set(got)), f"{receiver} got a record twice: {sorted(got)}")
        for _, _, g in w.stations[receiver].runtime.received_records:
            w.expect(g.data == sent[sender][g.record_id], f"{receiver} got another record")
    # Invariant 10: a sender ends in a mode its receiver confirmed (or mode 0),
    # data went out in an unconfirmed mode at most twice per change (checked as
    # it happened), and mode 0 worked throughout: every record above ended.
    # The modem's own rate control has its own tests (decision 0116).
    for sender, receiver in () if on_the_modem() else ((A, B), (B, A)):
        confirmed = {0} | {
            int(line.split()[3].rstrip(","))
            for line in w.stations[receiver].adapter.rate.log
            if line.startswith("receiving in mode")
        }
        mode = w.stations[sender].adapter.rate.tx_confirmed
        w.expect(mode in confirmed, f"{sender} sends in {mode}, never confirmed by {receiver}")
    check_invariants(w)


def run(seeds: range | None = None) -> list[str]:
    problems: list[str] = []
    for seed in seeds if seeds is not None else range(1, SEEDS + 1):
        problems += records_run(seed)
    return problems
