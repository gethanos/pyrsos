# SPDX-License-Identifier: AGPL-3.0-or-later
"""Datagrams: spec 7.8 (T4.7)."""

from pyrsos.codec import Frame, SessionHeader
from pyrsos.codec.frames import Datagram, LinkProbe
from pyrsos.codec.registry import FrameType
from pyrsos.state import (
    ChannelGone,
    ChannelUp,
    DatagramConfig,
    DatagramReceived,
    DatagramRefused,
    Datagrams,
    DatagramState,
    FrameReceived,
    LinkLost,
    SendDatagram,
    SendFrame,
    SessionEnding,
    Step,
)

SID = 0x3A7C51E2
ON = Datagrams(DatagramConfig(SID, responder=False, negotiated=True))
OFF = Datagrams(DatagramConfig(SID, responder=False, negotiated=False))


def opened(machine: Datagrams = ON) -> DatagramState:
    return machine.step(DatagramState(), ChannelUp(1), 0).state


def incoming(
    payload: bytes, channel: int = 1, responder: bool = True, sid: int = SID
) -> FrameReceived:
    header = SessionHeader(FrameType.DATAGRAM, sid, 3, responder, False)
    return FrameReceived(Frame(header, Datagram(channel, payload)))


def test_a_datagram_goes_out_once_unpolled() -> None:
    (send,) = ON.step(opened(), SendDatagram(1, b"QRV?"), 0).actions
    assert isinstance(send, SendFrame)
    assert send.frame == Frame(
        SessionHeader(FrameType.DATAGRAM, SID, 0, False, False), Datagram(1, b"QRV?")
    )


def test_what_is_not_sent() -> None:
    assert OFF.step(opened(OFF), SendDatagram(1, b"x"), 0).actions == (
        DatagramRefused(1, "capability"),
    )
    assert ON.step(opened(), SendDatagram(2, b"x"), 0).actions == (DatagramRefused(2, "channel"),)
    assert ON.step(opened(), SendDatagram(1, b""), 0).actions == (DatagramRefused(1, "size"),)
    assert ON.step(opened(), SendDatagram(1, bytes(243)), 0).actions == (
        DatagramRefused(1, "size"),
    )
    assert isinstance(
        ON.step(opened(), SendDatagram(1, bytes(242)), 0).actions[0], SendFrame
    )  # MTU - 14


def test_received_datagrams() -> None:
    assert ON.step(opened(), incoming(b"hi"), 0).actions == (DatagramReceived(1, b"hi"),)
    for machine, event in (
        (OFF, incoming(b"hi")),  # no capability: discarded (D01)
        (ON, incoming(b"hi", channel=2)),  # channel not open
        (ON, incoming(b"hi", responder=False)),  # this station's own DIR
        (ON, incoming(b"hi", sid=1)),
        (
            ON,
            FrameReceived(
                Frame(SessionHeader(FrameType.LINK_PROBE, SID, 1, True, True), LinkProbe(1, 0, 0))
            ),
        ),
        (ON, LinkLost()),
    ):
        state = opened(machine)
        assert machine.step(state, event, 0) == Step(state)


def test_channels_and_session_end() -> None:
    gone = ON.step(opened(), ChannelGone(1), 0).state
    assert (
        gone.open == frozenset() and ON.step(opened(), SessionEnding(), 0).state == DatagramState()
    )
