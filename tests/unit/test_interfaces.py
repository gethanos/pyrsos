# SPDX-License-Identifier: AGPL-3.0-or-later
"""Runtime behaviour of the Guide 6 contracts (T1.1). Types are checked by mypy --strict."""

import dataclasses
import importlib
import pkgutil
from pathlib import Path

import pytest

import pyrsos
from pyrsos.codec import (
    DecodeAction,
    DecodeContext,
    DecodeError,
    DiscoveryHeader,
    Frame,
    Header,
    SessionHeader,
)
from pyrsos.codec.constants import WIRE_VERSION
from pyrsos.gateway.txcontrol import TxDenied, TxRequest
from pyrsos.link_api import JobEvent, JobState, Metrics, ProfileRef
from pyrsos.state import CancelTimer, SendFrame, StartTimer, Step, TimerFired
from pyrsos.transport import api
from pyrsos.transport.api import Accept, AppProfile, Outcome, Priority, RecordResult, Reject


def test_package_reexports_wire_version() -> None:
    assert pyrsos.WIRE_VERSION == WIRE_VERSION == 0x01


def test_every_module_imports() -> None:
    names = [m.name for m in pkgutil.walk_packages(pyrsos.__path__, "pyrsos.")]
    assert "pyrsos.gateway.txcontrol.interface" in names
    for name in names:
        importlib.import_module(name)


def test_headers_are_frozen_and_header_alias_supports_isinstance() -> None:
    d = DiscoveryHeader(type=0x01, sequence=1, source="SV1TEU", destination=None)
    s = SessionHeader(type=0x30, session_id=0x3A7C51E2, sequence=0, dir_responder=False, poll=True)
    for h in (d, s):
        assert isinstance(h, Header)
        with pytest.raises(dataclasses.FrozenInstanceError):
            h.sequence = 2  # type: ignore[misc]
    assert Frame(header=s, body=None).header is s


def test_decode_error_carries_rule_action_and_code() -> None:
    e = DecodeError("5.4/8", DecodeAction.ERROR, 0x0001)
    assert (str(e), e.rule, e.action, e.error_code) == ("5.4/8", "5.4/8", DecodeAction.ERROR, 1)
    assert DecodeError("5.4/2", DecodeAction.DISCARD).error_code is None
    assert DecodeContext(mtu=256, discovery_max=128).mtu == 256


def test_state_actions_and_events() -> None:
    frame = Frame(header=DiscoveryHeader(0x01, 1, "SV1TEU", None), body=None)
    send = SendFrame(frame)
    assert (send.robust, send.priority) == (True, 0)  # control in robust mode by default
    step = Step(state="s", actions=(send, StartTimer("ack", 6000), CancelTimer("ack")))
    assert len(step.actions) == 3
    assert Step(state="s").actions == ()
    assert TimerFired("ack", 6000).now_ms == 6000


def test_link_api_values() -> None:
    assert [s.value for s in JobState][-3:] == ["completed", "failed", "cancelled"]
    ev = JobEvent(job_id=1, state=JobState.TX_COMPLETED, at_ms=10)
    assert (ev.error, ev.bytes_on_air) == (None, None)
    assert Metrics(at_ms=0).measured is True
    assert ProfileRef(0x8001, 1) == ProfileRef(profile_id=0x8001, version=1)


def test_transport_api_values() -> None:
    assert [int(p) for p in Priority] == [1, 2, 3]
    assert RecordResult(Outcome.DELIVERY_UNKNOWN).reject_reason is None
    assert Reject(0x93).reason & 0x80
    assert Accept() == Accept()
    assert AppProfile(0x0001, 1).own_params == {}
    # Applications reach ProfileRef through the transport API only (Guide 5).
    assert api.ProfileRef is ProfileRef


def test_tx_controller_values() -> None:
    e = TxDenied("duty_cycle")
    assert (str(e), e.reason) == ("duty_cycle", "duty_cycle")
    assert TxRequest(1, 14_105_000, (300, 2800), 4000).occupied_hz == (300, 2800)


def test_app_profile_params_are_a_read_only_copy() -> None:
    params = {0x10: b"\x10\x00"}
    profile = AppProfile(0x0001, 1, own_params=params)
    params[0x10] = b"\x00\x01"  # the caller's dict changes later
    assert profile.own_params == {0x10: b"\x10\x00"}
    with pytest.raises(TypeError):
        profile.own_params[0x10] = b""  # type: ignore[index]


MACHINE_SNIPPET = """
from dataclasses import dataclass
from pyrsos.state import Event, Machine, Step, TimerFired

@dataclass(frozen=True, slots=True)
class SessionEvent(Event): ...

class SessionMachine:
    def step(self, state: int, event: SessionEvent, now_ms: int) -> Step[int]:
        return Step(state + 1)

ok: Machine[int, SessionEvent] = SessionMachine()
ok.step(0, SessionEvent(), 0)
ok.step(0, TimerFired("t", 0), 0)
wrong_state: Machine[str, SessionEvent] = SessionMachine()
"""


def test_machine_generics_reject_foreign_events_and_states(tmp_path: Path) -> None:
    from mypy import api as mypy_api

    snippet = tmp_path / "snippet.py"
    snippet.write_text(MACHINE_SNIPPET, encoding="utf-8")
    out, _, status = mypy_api.run(["--strict", "--no-incremental", str(snippet)])
    errors = [line for line in out.splitlines() if ": error:" in line]
    assert status == 1
    assert len(errors) == 2, out
    assert any(":14:" in e and "TimerFired" in e for e in errors), out
    assert any(":15:" in e for e in errors), out
