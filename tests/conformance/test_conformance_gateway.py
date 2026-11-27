# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gateway conformance: G02, a restart in the middle of a transmission (spec 13.3;
T5.4)."""

import random
from pathlib import Path

import pytest

from pyrsos.apps.im.outbox import State
from pyrsos.codec import DecodeContext, decode_envelope
from pyrsos.codec.registry import FrameType
from pyrsos.gateway.im import PYRSOS_IM, ImService
from pyrsos.gateway.startup import start
from pyrsos.gateway.store import Store
from pyrsos.gateway.txcontrol.sim import SimRadio
from pyrsos.sim import Simulation
from tests.conformance.test_conformance_im import B, config
from tests.sim.test_runtime_in_simulation import A
from tests.sim_runtime import runtime_station

CTX = DecodeContext(256, 128)


def record_frames_sent(sim: Simulation, station: str, since_ms: int) -> int:
    return sum(
        1
        for r in sim.capture.records
        if r["station"] == station
        and r["dir"] == "tx"
        and r["t"] >= since_ms
        and decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type
        in (FrameType.RECORD_SINGLE, FrameType.RECORD_FRAGMENT)
    )


@pytest.mark.conformance("G02")
def test_G02_restart_mid_transmission_releases_ptt_and_replays_nothing_blindly(
    tmp_path: Path,
) -> None:
    station_file = tmp_path / "station.toml"
    station_file.write_text(
        f'[station]\ncallsign = "{A}"\n[radio]\nkind = "sim"\n[store]\npath = "a.sqlite3"\n',
        encoding="utf-8",
    )
    radio = SimRadio()
    # Run 1: A sends a long message and stops dead while its radio is keyed.
    sim = Simulation(81)
    a = runtime_station(sim, config(A), radio=radio)
    b = runtime_station(sim, config(B))
    store_a, store_b = Store(tmp_path / "a.sqlite3"), Store(tmp_path / "b.sqlite3")
    im_a = ImService(a.runtime, store_a, randbits=random.Random(1).getrandbits)
    ImService(b.runtime, store_b, randbits=random.Random(2).getrandbits)
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    a.runtime.connect(B, (PYRSOS_IM,))
    sim.run(until_ms=sim.now_ms + 60_000)
    uid = im_a.send(B, "Κ" * 600)  # several fragments
    while not radio.keyed:  # until a fragment is on the air
        sim.run(until_ms=sim.now_ms + 50)
    store_a.close()
    store_b.close()
    assert radio.keyed  # the gateway died with PTT keyed
    keyed_before = radio.keyed_count

    # Run 2: A's gateway starts again on the same radio and store.
    started = start(station_file, lambda c: radio, lambda: 0, to_stderr=False)
    assert not radio.keyed and started.inhibited is None  # released and verified first
    sim = Simulation(82)
    a = runtime_station(sim, config(A), radio=radio)
    b = runtime_station(sim, config(B))
    store_b = Store(tmp_path / "b.sqlite3")
    im_a = ImService(a.runtime, started.store)
    im_b = ImService(b.runtime, store_b)
    assert started.store.outbox_all()[0].state is State.PENDING_RETRY  # not Sending any more
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=300_000)
    # No session yet: nothing of the message went out again on its own.
    assert record_frames_sent(sim, A, 0) == 0 and radio.keyed_count == keyed_before + sum(
        1 for r in sim.capture.records if r["station"] == A and r["dir"] == "tx"
    )
    # A new session: the message is sent again through it, with its UID.
    resume = sim.now_ms
    a.runtime.connect(B, (PYRSOS_IM,))
    sim.run(until_ms=sim.now_ms + 900_000)
    assert record_frames_sent(sim, A, resume) > 0
    assert started.store.outbox_all()[0].state is State.DELIVERED
    assert [m.uid for _, m, _ in store_b.inbox()] == [uid]
    assert im_b.inbox.log[-1].outcome == "stored"
    started.store.close()
    store_b.close()
