# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sends from inside the runtime's event handling (decision 0063)."""

import random
import tempfile
from pathlib import Path

import pytest

from pyrsos.gateway.im import PYRSOS_IM, ImService
from pyrsos.gateway.store import Store
from pyrsos.sim import Simulation
from tests.conformance.test_conformance_im import config
from tests.sim_runtime import runtime_station

A, B = "SV1TEU", "QD1ABC"


def test_messages_resent_when_a_new_channel_opens_each_get_their_own_record() -> None:
    # Found by the M5 scenario: three messages in flight when a session closed
    # were sent again the moment the next session's channel opened, from inside
    # the runtime's event handling, and all three were told record ID 0. The
    # first ACCEPTED then marked the wrong message Delivered and the other two
    # stayed Sending for ever (decision 0063).
    with tempfile.TemporaryDirectory() as tmp:
        sim = Simulation(5)
        a = runtime_station(sim, config(A))
        b = runtime_station(sim, config(B))
        store_a, store_b = Store(Path(tmp) / "a.sqlite3"), Store(Path(tmp) / "b.sqlite3")
        im_a = ImService(a.runtime, store_a, randbits=random.Random(1).getrandbits)
        ImService(b.runtime, store_b, randbits=random.Random(2).getrandbits)
        a.runtime.start()
        b.runtime.start()
        sim.run(until_ms=130_000)
        first = a.runtime.connect(B, (PYRSOS_IM,))
        sim.run(until_ms=sim.now_ms + 60_000)
        uids = [im_a.send(B, f"{n} " + "Κ" * 400) for n in range(3)]
        sim.run(until_ms=sim.now_ms + 3_000)
        a.runtime.disconnect(first)  # all three in flight
        sim.run(until_ms=sim.now_ms + 60_000)
        a.runtime.connect(B, (PYRSOS_IM,))
        sim.run(until_ms=sim.now_ms + 30 * 60_000)
        states = {e.message.uid: e.state.value for e in store_a.outbox_all()}
        assert states == {uid: "delivered" for uid in uids}
        assert sorted(m.uid for _, m, _ in store_b.inbox()) == sorted(uids)
        store_a.close()
        store_b.close()


def test_the_runtime_refuses_a_send_from_inside_its_own_event_handling() -> None:
    sim = Simulation(6)
    a = runtime_station(sim, config(A))
    b = runtime_station(sim, config(B))
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    errors: list[str] = []

    def eager(session: int | None, kind: str) -> None:
        if kind == "channel_open" and session is not None:
            for call in (
                lambda: a.runtime.send_record(session, 1, b"x"),
                lambda: a.runtime.send_datagram(session, 1, b"x"),
            ):
                with pytest.raises(RuntimeError, match="schedule it"):
                    call()
                errors.append("refused")

    a.runtime.on_session_event(eager)
    a.runtime.connect(B, (PYRSOS_IM,))
    sim.run(until_ms=sim.now_ms + 60_000)
    assert errors == ["refused", "refused"]
