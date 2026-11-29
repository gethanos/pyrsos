# SPDX-License-Identifier: AGPL-3.0-or-later
"""Link conformance on the fake adapter: spec 14.4 K01 to K03, gate M2 (T2.6).

Every burst is keyed through the simulated transmit controller, as in the
gateway: the adapter is handed a job only inside a TxGrant (spec 3.5 item 8,
13.3).
"""

import asyncio
from collections.abc import Sequence

import pytest

from pyrsos.adapters.fake import (
    SENT,
    SENT_LINK_ACKED,
    TX_FAILS,
    FakeAdapter,
    pyrsos_sim_capabilities,
)
from pyrsos.codec import decode_body, decode_envelope
from pyrsos.gateway.txcontrol import DutyCycle, SimRadio, SimTransmitController, TxPolicy, TxRequest
from pyrsos.link_api import JobEvent, JobState, JobTracker, RxFrame, TxJob, submit_job
from pyrsos.sim import Simulation
from pyrsos.state import FrameNotSent, RecordSender, SenderConfig, SendFrame, SendRecord
from pyrsos.transport.antireplay import ReplayWindow, Verdict
from tests.golden import by_id, ctx_sim, frame

S = JobState
RECORD = frame(by_id("V-RECORD-SINGLE-IM-001"))  # a session frame with sequence 0
REQ = TxRequest(1, 14_100_000, (300, 2800), est_airtime_ms=2_000)


class Station:
    """A fake adapter keyed only through a simulated transmit controller."""

    def __init__(self, sim: Simulation, name: str, link_arq: str, script: object = None) -> None:
        clock = sim.add_station(name).clock
        self.sim = sim
        self.adapter = FakeAdapter(clock, pyrsos_sim_capabilities(link_arq), script)  # type: ignore[arg-type]
        self.tracker = JobTracker(self.adapter.capabilities)
        policy = TxPolicy(frozenset({1}), {1: (14_000_000, 14_350_000)}, DutyCycle(10_000, 0.5))
        self.radio = SimRadio()
        self.controller = SimTransmitController(clock, sim, self.radio, policy)
        self.controller.adapter_ready()  # decision 0079
        self.controller.channel_assessed(False, 0)  # a quiet channel (decision 0078)

    async def send(self, frames: Sequence[bytes]) -> list[JobEvent]:
        """One burst under a grant; returns its job events, all checked by the tracker."""
        async with await self.controller.request(REQ):
            job_id, violation = await submit_job(
                self.adapter, self.tracker, TxJob(tuple(frames), robust=True, pollable_last=True), 0
            )
            assert violation is None
            self.adapter.finish(job_id)
            self.sim.run(until_ms=self.sim.now_ms + 1_000)
        events = [e for e in self.adapter.drain() if isinstance(e, JobEvent) and e.job_id == job_id]
        for e in events:
            assert self.tracker.observe(e) is None
        return events


class Receiver:
    """Spec 5.4 steps 1-8 for one session direction: envelope, anti-replay, body."""

    def __init__(self) -> None:
        self.window = ReplayWindow(64)
        self.processed: list[bytes] = []
        self.duplicates = 0

    def receive(self, rx: RxFrame) -> None:
        raw = decode_envelope(rx.data, ctx_sim())
        if self.window.check(raw.header.sequence) is Verdict.DUPLICATE:
            self.duplicates += 1  # spec 4.4: only the duplicate response, no second processing
            return
        decode_body(raw.header.type, raw.payload)
        self.processed.append(rx.data)


@pytest.mark.conformance("K01")
def test_K01_link_retransmission_is_not_processed_twice() -> None:
    # Spec 11.3 and 4.4: a link retransmission repeats the identical frame
    # bytes, sequence number included, so the receiver's anti-replay window
    # sees a duplicate and the payload is processed once.
    sim = Simulation(1)
    sender = Station(sim, "A", "native")
    receiver_adapter = FakeAdapter(sim.add_station("B").clock, pyrsos_sim_capabilities("native"))
    events = asyncio.run(sender.send([RECORD]))
    assert [e.state for e in events] == list(SENT_LINK_ACKED)
    receiver_adapter.receive(RECORD)  # the original
    receiver_adapter.receive(RECORD)  # the link retransmission: same bytes, same sequence
    rx = Receiver()
    for event in receiver_adapter.drain():
        assert isinstance(event, RxFrame)
        rx.receive(event)
    assert rx.processed == [RECORD] and rx.duplicates == 1
    assert sender.radio.keyed_count == 1  # one burst, keyed through the controller


@pytest.mark.conformance("K02")
def test_K02_accepted_job_that_fails_reports_no_transmission_and_is_sent_again() -> None:
    # Spec 3.5 item 3: acceptance is never evidence of transmission. The job
    # fails after `queued`, never reports tx_completed, and its frames go out
    # again as a new job that completes. Record-level retry on top of this
    # is tested again with the record sender (T4.1).
    sim = Simulation(1)
    sender = Station(sim, "A", "none", lambda job_id, job: TX_FAILS if job_id == 1 else SENT)
    first = asyncio.run(sender.send([RECORD]))
    assert [e.state for e in first] == list(TX_FAILS)
    assert S.TX_COMPLETED not in {e.state for e in first}
    assert not sender.tracker.transmitted(first[0].job_id)
    again = asyncio.run(sender.send([RECORD]))
    assert [e.state for e in again] == list(SENT)
    assert sender.adapter.jobs[2].job.frames == (RECORD,)  # the same frame bytes resent
    assert sender.radio.keyed_count == 2
    # Both bursts count toward the duty cycle, the failed one included (spec 13.3).
    assert sender.controller.policy.duty.used_ms(sim.now_ms) == 2 * 1_000
    # The record level (decision 0033): the record sender learns the burst did
    # not go on the air and queues the same record frame again, as a new attempt.
    tx = RecordSender(SenderConfig(0x3A7C51E2, False, 256, 4096, 64))
    first_try = tx.step(tx.initial(), SendRecord(1, b"retry me"), 0)
    (frame,) = [a.frame for a in first_try.actions if isinstance(a, SendFrame)]
    retried = tx.step(first_try.state, FrameNotSent(frame), 10)
    assert [a.frame for a in retried.actions if isinstance(a, SendFrame)] == [frame]
    record = retried.state.records[(1, 0)]
    # A local failure, not a delivery attempt: the delivery budget is untouched.
    assert record.failures == (1,) and record.tries == (0,) and not record.on_air


@pytest.mark.conformance("K03")
def test_K03_link_arq_is_bounded_with_and_without_native_arq() -> None:
    for link_arq in ("native", "profile", "none"):
        _bounded_link_arq(link_arq)


def _bounded_link_arq(link_arq: str) -> None:
    # Spec 3.5 and 11.3: with link ARQ a job ends link_acked then completed,
    # or failed once the retry limit is reached; without it, link_acked never
    # appears. Either way every job has exactly one terminal event, after
    # which the tracker refuses anything more, so no job runs unbounded.
    sim = Simulation(1)
    arq = link_arq != "none"
    scripts = {
        1: SENT_LINK_ACKED if arq else SENT,
        2: (
            S.ACCEPTED,
            S.QUEUED,
            S.PTT_ON,
            S.TX_STARTED,
            S.TX_COMPLETED,
            S.FAILED,
        ),  # retries exhausted
    }
    sender = Station(sim, "A", link_arq, lambda job_id, job: scripts[job_id])
    ok = asyncio.run(sender.send([RECORD]))
    exhausted = asyncio.run(sender.send([RECORD]))
    assert (S.LINK_ACKED in {e.state for e in ok}) is arq
    assert ok[-1].state is S.COMPLETED and exhausted[-1].state is S.FAILED
    for events in (ok, exhausted):
        assert [e.state for e in events].count(S.COMPLETED) + [e.state for e in events].count(
            S.FAILED
        ) == 1
        late = JobEvent(events[0].job_id, S.TX_COMPLETED, events[-1].at_ms)
        violation = sender.tracker.observe(late)
        assert violation is not None  # nothing after the terminal event
    if not arq:
        bogus = FakeAdapter(sim.add_station("Z").clock, pyrsos_sim_capabilities("none"))
        tracker = JobTracker(bogus.capabilities)
        tracker.submitted(1, 0)
        assert tracker.observe(JobEvent(1, S.LINK_ACKED, 0)) is not None
