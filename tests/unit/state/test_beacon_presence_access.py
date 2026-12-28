# SPDX-License-Identifier: AGPL-3.0-or-later
"""Beacon scheduling, presence and channel access: spec 6.1, 6.2, 4.4 (T3.2)."""

from dataclasses import replace

import pytest

from pyrsos.codec import Beacon, DiscoveryHeader, Frame, LinkProbe, ProfileRef, SessionHeader
from pyrsos.codec.registry import Capability, FrameType, StationStatus
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.state import (
    Access,
    AccessState,
    BeaconConfig,
    BeaconScheduler,
    BeaconsOff,
    BeaconsOn,
    BeaconState,
    CancelTimer,
    ChannelAccess,
    ChannelBusy,
    ChannelQuiet,
    FrameNotSent,
    FrameSent,
    Notify,
    Presence,
    PresenceTable,
    SendFrame,
    Sent,
    StartBackoff,
    StartTimer,
    StartupSilence,
    StationsHeard,
    StationStarted,
    StatusChanged,
    TimerFired,
    WantToSend,
    beacon_interval_ms,
    presence_ttl_s,
)

CFG = BeaconConfig("SV1TEU", Capability.DATAGRAM, 7, (LinkProfiles((ProfileRef(0x8001, 1),)),))
SCHED = BeaconScheduler(CFG)


# ------------------------------------------------------------------ formula


def test_interval_and_ttl_follow_spec_6_2() -> None:
    assert beacon_interval_ms(1, 2_000, 0.05) == 40_000  # N x T_b / C
    assert beacon_interval_ms(10, 2_000, 0.05) == 400_000
    assert beacon_interval_ms(3, 1_500, 0.10) == 45_000
    assert presence_ttl_s(40_000) == 100  # 2.5 x T_i
    assert presence_ttl_s(40_001) == 101  # rounded up, never below 2.5 x T_i
    assert presence_ttl_s(100_000_000) == 0xFFFF  # the field's limit
    assert presence_ttl_s(1) == 1
    for bad in ((0, 2_000, 0.05), (1, 0, 0.05), (1, 2_000, 0.0), (1, 2_000, 1.5)):
        with pytest.raises(ValueError):
            beacon_interval_ms(*bad)


# --------------------------------------------------------------- scheduler


def started(at: int = 0, enabled: bool = True) -> BeaconState:
    state = SCHED.step(BeaconState(), StationStarted(), at).state
    return SCHED.step(state, BeaconsOn(), at).state if enabled else state


def beacon_at(state: BeaconState, at: int, sched: BeaconScheduler = SCHED) -> BeaconState:
    """After a beacon that went out the moment it was due."""
    step = sched.step(state, TimerFired("beacon", at), at)
    send = step.actions[0]
    assert isinstance(send, SendFrame) and step.state == state
    return sched.step(step.state, FrameSent(send.frame), at).state


def test_beacons_are_off_by_default() -> None:
    step = SCHED.step(BeaconState(), StationStarted(), 0)
    assert step.actions == () and not step.state.enabled
    assert SCHED.step(step.state, TimerFired("beacon", 200_000), 200_000).actions == ()


def test_first_beacon_waits_for_the_startup_silence() -> None:
    on_then_start = SCHED.step(
        SCHED.step(BeaconState(), BeaconsOn(), 0).state, StationStarted(), 5_000
    )
    assert on_then_start.actions == (StartBackoff("beacon", 120_000, 40_000),)
    later = SCHED.step(started(enabled=False), BeaconsOn(), 100_000)  # 20 s of silence left
    assert later.actions == (StartBackoff("beacon", 20_000, 40_000),)
    after = SCHED.step(started(enabled=False), BeaconsOn(), 500_000)
    assert after.actions == (StartBackoff("beacon", 0, 40_000),)
    assert SCHED.step(BeaconState(), BeaconsOn(), 0).actions == ()  # not started yet
    again = SCHED.step(started(), BeaconsOn(), 1)
    assert again.actions == ()  # already on


def test_beacon_frame_and_next_interval() -> None:
    step = SCHED.step(started(), TimerFired("beacon", 130_000), 130_000)
    frame, timer = step.actions
    assert isinstance(frame, SendFrame)
    assert frame.frame == Frame(
        DiscoveryHeader(FrameType.BEACON, 0, "SV1TEU", None),
        Beacon(0, Capability.DATAGRAM, 1200, 7, CFG.tlvs),  # the first: for 12 stations (0129)
    )
    assert timer == StartBackoff("beacon", 30_000, 20_000)  # [30 s, 50 s] = 40 s +/- 25 %
    assert step.state.sent == 0  # not on the air yet
    sent = SCHED.step(step.state, FrameSent(frame.frame), 137_000)
    assert sent.actions == ()
    assert (sent.state.sent, sent.state.sent_at_ms, sent.state.ttl_ms) == (1, 137_000, 1_200_000)


def test_more_stations_and_status_change_the_beacon() -> None:
    first = beacon_at(started(), 0)
    state = SCHED.step(replace(first, sent=2), StationsHeard(4), 0).state
    state = SCHED.step(state, StatusChanged(StationStatus.BUSY), 0).state
    frame, timer = SCHED.step(state, TimerFired("beacon", 200_000), 200_000).actions
    assert isinstance(frame, SendFrame) and isinstance(frame.frame.body, Beacon)
    assert frame.frame.body.status == 1 and frame.frame.body.presence_ttl == 500  # T_i 200 s
    assert timer == StartBackoff("beacon", 150_000, 100_000)
    assert SCHED.step(state, StationsHeard(0), 0).state.stations == 1


def test_a_beacon_too_soon_for_the_stations_heard_since_waits() -> None:
    # Decision 0129. The last beacon, the third, reckoned with this station alone: T_i 40 s.
    alone = beacon_at(replace(started(), sent=2, sent_at_ms=-100_000), 0)
    assert (alone.sent, alone.sent_at_ms, alone.ttl_ms) == (3, 0, 100_000)
    two = SCHED.step(alone, StationsHeard(1), 0).state  # T_i 80 s: from 60 s on
    due = SCHED.step(two, TimerFired("beacon", 45_000), 45_000)
    assert due.state == two  # nothing sent; up to 80 s, four fifths of the TTL
    assert due.actions == (StartBackoff("beacon", 15_000, 20_000),)
    assert beacon_at(two, 60_000).sent == 4
    # However many are heard, it goes out before its presence ends.
    many = SCHED.step(alone, StationsHeard(30), 0).state
    assert SCHED.step(many, TimerFired("beacon", 45_000), 45_000).actions == (
        StartBackoff("beacon", 35_000, 0),
    )
    assert beacon_at(many, 80_000).sent == 4


def test_after_the_first_beacon_a_station_that_hears_others_reckons_with_twelve() -> None:
    # Decision 0129. T_i for 12 stations is 480 s, the TTL of the first beacon 1200 s.
    first = beacon_at(started(), 0)
    assert first.ttl_ms == 1_200_000
    # Nobody heard: the station keeps its own pace.
    assert beacon_at(first, 40_000).sent == 2
    heard = SCHED.step(first, StationsHeard(1), 0).state
    assert SCHED.step(heard, TimerFired("beacon", 40_000), 40_000).actions == (
        StartBackoff("beacon", 320_000, 240_000),
    )
    second = beacon_at(heard, 360_000)
    assert second.sent == 2 and second.ttl_ms == 200_000  # from here on, those heard: two
    third = beacon_at(second, 420_000)
    assert third.sent == 3


SPARSE = BeaconScheduler(replace(CFG, shortest_ms=600_000))


def test_no_two_beacons_are_closer_than_the_shortest_time() -> None:
    # Decision 0148. By 6.2 a station alone would send one every 40 s.
    on = SPARSE.step(SPARSE.step(BeaconState(), StationStarted(), 0).state, BeaconsOn(), 200_000)
    assert on.actions == (StartBackoff("beacon", 0, 40_000),)  # the first one does not wait
    frame, timer = SPARSE.step(on.state, TimerFired("beacon", 210_000), 210_000).actions
    assert timer == StartBackoff("beacon", 600_000, 400_000)
    assert isinstance(frame, SendFrame) and isinstance(frame.frame.body, Beacon)
    assert frame.frame.body.presence_ttl == 2_000  # 2.5 x T_i, T_i being 800 s
    # From its time on the air: one that waited moves the next one on, and switching
    # beacons off and on does not get around it.
    sent = SPARSE.step(on.state, FrameSent(frame.frame), 400_000).state
    assert SPARSE.step(sent, TimerFired("beacon", 810_000), 810_000).actions == (
        StartBackoff("beacon", 190_000, 400_000),
    )
    off = SPARSE.step(sent, BeaconsOff(), 410_000).state
    again = SPARSE.step(off, BeaconsOn(), 420_000).state
    assert SPARSE.step(again, TimerFired("beacon", 430_000), 430_000).actions == (
        StartBackoff("beacon", 570_000, 400_000),
    )
    assert beacon_at(sent, 1_000_000, SPARSE).sent == 2
    # With many stations the formula asks for more, and holds.
    many = SPARSE.step(sent, StationsHeard(29), 400_000).state
    assert SPARSE.interval_ms(many) == beacon_interval_ms(30, 2_000, 0.05) == 1_200_000


def test_a_beacon_that_did_not_get_on_the_air_is_tried_again_sooner() -> None:
    on = SPARSE.step(SPARSE.step(BeaconState(), StationStarted(), 0).state, BeaconsOn(), 200_000)
    frame, _ = SPARSE.step(on.state, TimerFired("beacon", 210_000), 210_000).actions
    assert isinstance(frame, SendFrame)
    failed = SPARSE.step(on.state, FrameNotSent(frame.frame), 240_000)
    assert failed.state == replace(on.state, missed=True)
    assert failed.actions == (StartBackoff("beacon", 30_000, 20_000),)
    assert beacon_at(failed.state, 275_000, SPARSE).sent == 1
    off = SPARSE.step(on.state, BeaconsOff(), 230_000).state
    assert SPARSE.step(off, FrameNotSent(frame.frame), 240_000).actions == ()


def test_beacons_off_stops_them() -> None:
    step = SCHED.step(started(), BeaconsOff(), 10)
    assert step.actions == (CancelTimer("beacon"),)
    assert SCHED.step(step.state, TimerFired("beacon", 200_000), 200_000).actions == ()
    assert SCHED.step(step.state, TimerFired("other", 1), 1).actions == ()


def test_startup_silence_blocks_discovery_frames_only() -> None:
    silence = StartupSilence(started_ms=10_000)
    beacon = Frame(
        DiscoveryHeader(FrameType.BEACON, 0, "SV1TEU", None), Beacon(0, Capability(0), 1, 0, ())
    )
    probe = Frame(SessionHeader(FrameType.LINK_PROBE, 1, 0, False, True), LinkProbe(1, 0, 0))
    assert silence.until_ms == 130_000
    assert not silence.allows(beacon, 129_999) and silence.allows(beacon, 130_000)
    assert silence.allows(probe, 10_000)


# ----------------------------------------------------------------- presence


def test_presence_recent_stale_expired() -> None:
    table = PresenceTable(default_ttl_s=300, retention_ms=3_600_000)
    assert table.presence("QD1ABC", 0) is Presence.EXPIRED  # never heard
    table.heard("QD1ABC", 1_000, beacon_ttl_s=100)
    assert table.presence("QD1ABC", 100_999) is Presence.RECENT
    assert table.presence("QD1ABC", 101_000) is Presence.STALE
    assert table.presence("QD1ABC", 3_601_000) is Presence.EXPIRED
    table.heard("QD1ABC", 150_000)  # any valid frame refreshes; the beacon's TTL stays
    assert table.presence("QD1ABC", 249_999) is Presence.RECENT
    table.heard("QK1A", 0)  # never beaconed: the default TTL
    assert table.presence("QK1A", 299_999) is Presence.RECENT
    assert table.presence("QK1A", 300_000) is Presence.STALE
    table.heard("QK1A", 0)  # an older report never moves it back
    assert table.recent(200_000) == ["QD1ABC", "QK1A"]
    table.expire(3_650_000)
    assert len(table) == 1  # QK1A forgotten, QD1ABC heard later is still listed


def test_reachable_only_after_a_two_way_exchange() -> None:
    table = PresenceTable()
    table.heard("QD1ABC", 0, beacon_ttl_s=100)
    assert not table.reachable("QD1ABC", 1)
    table.exchanged("QD1ABC", 10)
    assert table.reachable("QD1ABC", 20)
    assert not table.reachable("QD1ABC", table.retention_ms + 10)
    assert not table.reachable("QK1A", 0)


# ----------------------------------------------------------- channel access

ACCESS = ChannelAccess(listen_ms=300, backoff_ms=2_000, max_deferral_ms=30_000)
# A channel the busy detector reported quiet long ago (decision 0078): channel
# access needs an assessment before it listens.
QUIET = ACCESS.step(AccessState(), ChannelQuiet(-1_000), 0).state


def test_quiet_channel_listen_backoff_clear() -> None:
    s = ACCESS.step(QUIET, WantToSend(), 1_000)
    assert s.state.phase is Access.LISTENING
    assert s.actions == (StartTimer("deferral", 31_000), StartTimer("listen", 1_000))
    s = ACCESS.step(s.state, TimerFired("listen", 1_000), 1_000)
    assert s.state.phase is Access.BACKING_OFF and s.actions == (StartBackoff("backoff", 0, 2_000),)
    s = ACCESS.step(s.state, TimerFired("backoff", 2_200), 2_200)
    assert s.state.phase is Access.CLEAR
    assert s.actions == (CancelTimer("deferral"), Notify("clear_to_send"))
    s = ACCESS.step(s.state, Sent(), 3_000)
    assert s.state.phase is Access.IDLE


def test_recent_activity_extends_the_listen_period() -> None:
    state = ACCESS.step(AccessState(), ChannelQuiet(5_000), 5_000).state
    s = ACCESS.step(state, WantToSend(), 5_100)
    assert StartTimer("listen", 5_300) in s.actions  # quiet for 300 ms first


def test_busy_restarts_listening_and_quiet_resumes() -> None:
    s = ACCESS.step(QUIET, WantToSend(), 0)
    s = ACCESS.step(s.state, TimerFired("listen", 0), 0)
    s = ACCESS.step(s.state, ChannelBusy(500), 500)  # heard a station during backoff
    assert s.state.phase is Access.LISTENING and s.actions == (CancelTimer("backoff"),)
    assert ACCESS.step(s.state, TimerFired("backoff", 900), 900).state.phase is Access.LISTENING
    assert ACCESS.step(s.state, TimerFired("listen", 900), 900).state.phase is Access.LISTENING
    s = ACCESS.step(s.state, ChannelQuiet(4_000), 4_000)
    assert s.actions == (StartTimer("listen", 4_300),)
    busy_while_listening = ACCESS.step(s.state, ChannelBusy(4_100), 4_100)
    assert busy_while_listening.actions == (CancelTimer("listen"),)


def test_want_while_busy_waits_for_quiet() -> None:
    busy = ACCESS.step(AccessState(), ChannelBusy(0), 0).state
    s = ACCESS.step(busy, WantToSend(), 100)
    assert s.actions == (StartTimer("deferral", 30_100),)
    assert ACCESS.step(AccessState(), ChannelQuiet(0), 0).state.phase is Access.IDLE


def test_busy_deferral_is_bounded() -> None:
    # Spec 6.2: after the maximum deferral the attempt fails and the operator
    # is told; it never transmits just because it waited long enough.
    s = ACCESS.step(ACCESS.step(AccessState(), ChannelBusy(0), 0).state, WantToSend(), 0)
    s = ACCESS.step(s.state, TimerFired("deferral", 30_000), 30_000)
    assert s.state.phase is Access.FAILED
    assert Notify("channel_busy") in s.actions
    assert ACCESS.step(s.state, TimerFired("backoff", 30_001), 30_001).state.phase is Access.FAILED
    retry = ACCESS.step(s.state, WantToSend(), 40_000)  # the next try under 6.2 backoff
    assert retry.state.phase is Access.LISTENING
    clear = ACCESS.step(
        ACCESS.step(ACCESS.step(QUIET, WantToSend(), 0).state, TimerFired("listen", 0), 0).state,
        TimerFired("backoff", 10),
        10,
    ).state
    assert ACCESS.step(clear, TimerFired("deferral", 30_000), 30_000).state.phase is Access.CLEAR


def test_other_events_change_nothing() -> None:
    state = ACCESS.step(QUIET, WantToSend(), 0).state
    assert ACCESS.step(state, StationsHeard(3), 1).state == state
    assert ACCESS.step(state, WantToSend(), 1).actions == ()  # already trying


def test_heard_and_two_way_contact_are_kept_apart() -> None:
    # Hearing a station is not reaching it (decision 0068).
    from pyrsos.state.presence import PresenceTable

    table = PresenceTable()
    table.heard("QD1ABC", 1_000)
    assert table.last_heard("QD1ABC") == 1_000 and table.last_exchanged("QD1ABC") is None
    assert not table.reachable("QD1ABC", 2_000)
    table.exchanged("QD1ABC", 5_000)
    assert table.last_exchanged("QD1ABC") == 5_000 and table.reachable("QD1ABC", 6_000)
    table.heard("QD1ABC", 9_000)  # heard again: the two-way contact keeps its own time
    assert (table.last_heard("QD1ABC"), table.last_exchanged("QD1ABC")) == (9_000, 5_000)
    assert table.last_heard("Q1A") is None and table.last_exchanged("Q1A") is None
    stale_at = 9_000 + table.default_ttl_s * 1000
    assert (
        table.known(stale_at) == ["QD1ABC"] and table.recent(stale_at) == []
    )  # stale, still listed
    assert table.known(9_000 + table.retention_ms) == []


# ------------------------------------------------------- decision 0078


def test_an_unknown_channel_is_never_clear() -> None:
    # Finding 30: with a busy detector the station starts UNKNOWN and listens only
    # from a QUIET assessment; it never clears by waiting.
    s = ACCESS.step(AccessState(), WantToSend(), 0)
    assert s.actions == (StartTimer("deferral", 30_000),)  # no listen timer
    for name in ("listen", "backoff"):
        assert ACCESS.step(s.state, TimerFired(name, 1_000), 1_000).state.phase is Access.LISTENING
    failed = ACCESS.step(s.state, TimerFired("deferral", 30_000), 30_000)
    assert failed.state.phase is Access.FAILED  # bounded, never clear
    quiet = ACCESS.step(s.state, ChannelQuiet(2_000), 2_000)
    assert StartTimer("listen", 2_300) in quiet.actions  # now it listens


def test_late_assessments_are_ignored_and_a_lost_adapter_is_unknown() -> None:
    # Finding 29: each assessment carries its time; an older one arriving after a
    # newer one changes nothing; losing the adapter makes the channel unknown.
    from pyrsos.state import ChannelUnknown
    from pyrsos.state.access import Assessment

    busy = ACCESS.step(QUIET, ChannelBusy(5_000), 5_000).state
    late = ACCESS.step(busy, ChannelQuiet(4_000), 5_100)  # made before the BUSY
    assert late.state == busy and late.actions == ()
    s = ACCESS.step(QUIET, WantToSend(), 0)
    s = ACCESS.step(s.state, TimerFired("listen", 300), 300)  # backing off
    lost = ACCESS.step(s.state, ChannelUnknown(), 400)
    assert lost.state.channel is Assessment.UNKNOWN and lost.state.phase is Access.LISTENING
    assert lost.actions == (CancelTimer("backoff"),)


def test_without_a_detector_listening_and_backoff_alone_decide() -> None:
    # Spec 6.2: busy detection "where available". An adapter that declares none
    # is not stuck: the listen period runs from the wish to send, then backoff.
    blind = ChannelAccess(listen_ms=300, backoff_ms=2_000, sensing=False)
    s = blind.step(AccessState(), WantToSend(), 1_000)
    assert StartTimer("listen", 1_300) in s.actions
    s = blind.step(s.state, TimerFired("listen", 1_300), 1_300)
    assert s.state.phase is Access.BACKING_OFF
