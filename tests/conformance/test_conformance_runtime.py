# SPDX-License-Identifier: AGPL-3.0-or-later
"""A05: a delayed frame from a previous session of the same pair (spec 4.2, 5.4; T3.6)."""

import pytest

from pyrsos.codec import DecodeContext, SessionHeader, decode_envelope
from pyrsos.codec.registry import FrameType
from pyrsos.state import Phase
from pyrsos.transport.runtime import CLOSED_LINGER_MS
from tests.sim.test_runtime_in_simulation import IM, A, B, pair

CTX = DecodeContext(256, 128)


@pytest.mark.conformance("A05")
def test_A05_delayed_frame_from_a_previous_session_is_discarded() -> None:
    sim, a, b = pair(seed=9)
    sim.run(until_ms=130_000)
    old_key = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 60_000)
    old_id = a.runtime.sessions[old_key].session_id
    old_frames = [
        bytes.fromhex(r["frame"])
        for r in sim.capture.records
        if r["station"] == A
        and r["dir"] == "tx"
        and isinstance(decode_envelope(bytes.fromhex(r["frame"]), CTX).header, SessionHeader)
    ]
    assert old_frames
    a.runtime.disconnect(old_key)
    sim.run(until_ms=sim.now_ms + CLOSED_LINGER_MS + 30_000)  # both sides dropped it
    new_key = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 60_000)
    new_session = a.runtime.sessions[new_key]
    assert new_session.state.phase is Phase.CONNECTED and new_session.session_id != old_id

    notes_before, sent_before = len(b.runtime.notes), len(sim.capture.records)
    for frame in old_frames:  # the old session's frames turn up late
        b.runtime.receive(frame)
    assert len(b.runtime.notes) == notes_before  # nothing processed
    assert any(f"discarded unknown session {old_id:08X}" in what for _, what in b.runtime.log)
    sim.run(until_ms=sim.now_ms + 5_000)
    replies = [
        r
        for r in sim.capture.records[sent_before:]
        if r["station"] == B
        and r["dir"] == "tx"
        and decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type is FrameType.ERROR
    ]
    assert replies == []  # discarded silently: no ERROR
    assert b.runtime.session_for(new_session.session_id or 0).state.phase is Phase.CONNECTED  # type: ignore[union-attr]
