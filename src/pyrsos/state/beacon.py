# SPDX-License-Identifier: AGPL-3.0-or-later
"""Beacon scheduling (spec 6.1, 6.2, 4.4; T3.2).

The mean interval keeps beacons within the target share of channel time:
``T_i >= N x T_b / C`` for N stations, beacon airtime T_b and occupancy C,
randomized by plus or minus 25 %, and the advertised TTL is at least
2.5 x T_i. The first beacon waits for the start-up silence (spec 4.4). After it a
station knows only the stations heard so far, so until its second beacon it
reckons with more of them than it heard; and a beacon that comes due too soon for
the stations heard since the last one waits (decision 0129).
A station may set a shortest time between two of its beacons, counted from when one
was on the air; one that did not get there is tried again sooner (decision 0148).
Beacons are off unless the operator turns them on (Guide 4).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from pyrsos.codec import Beacon, DiscoveryHeader, Frame
from pyrsos.codec.registry import Capability, FrameType, StationStatus
from pyrsos.codec.tlv import BeaconTlv
from pyrsos.state.interface import CancelTimer, Event, SendFrame, StartBackoff, Step, TimerFired
from pyrsos.state.session import FrameNotSent, FrameSent

DISCOVERY_IDLE_LIMIT_MS = 120_000  # spec 4.4, 9.4: also the start-up silence
TTL_FACTOR_NUM, TTL_FACTOR_DEN = 5, 2  # spec 6.2: TTL >= 2.5 x T_i
TTL_MAX_S = 0xFFFF  # 2-byte field (spec 6.1)
# A beacon is put off for at most this share of the TTL that the last one advertised,
# so channel access has time before the station's presence runs out (decision 0129).
PUT_OFF_NUM, PUT_OFF_DEN = 4, 5


def beacon_interval_ms(stations: int, airtime_ms: int, occupancy: float) -> int:
    """Spec 6.2: the mean interval N x T_b / C, rounded up."""
    if stations < 1 or airtime_ms <= 0 or not 0.0 < occupancy <= 1.0:
        raise ValueError("need at least one station, a positive airtime and 0 < C <= 1")
    return -(-stations * airtime_ms * 1000 // round(occupancy * 1000))


def presence_ttl_s(interval_ms: int) -> int:
    """Spec 6.2: at least 2.5 x T_i, in whole seconds, rounded up."""
    ttl = -(-interval_ms * TTL_FACTOR_NUM // (TTL_FACTOR_DEN * 1000))
    return max(1, min(TTL_MAX_S, ttl))


@dataclass(frozen=True, slots=True)
class BeaconConfig:
    callsign: str
    capabilities: Capability
    channel_profile: int
    tlvs: tuple[BeaconTlv, ...]  # link profiles (mandatory), applications, locator
    airtime_ms: int = 2_000  # T_b at least (spec 16.1); the runtime knows the link profile's
    occupancy: float = 0.05  # C (spec 6.2 simulation default)
    first_stations: int = 12  # N at least, after the first beacon if anybody is heard
    startup_silence_ms: int = DISCOVERY_IDLE_LIMIT_MS
    shortest_ms: int = 0  # no two beacons are closer than this, whatever 6.2 allows (0148)


@dataclass(frozen=True, slots=True)
class BeaconState:
    enabled: bool = False
    started_ms: int | None = None
    stations: int = 1  # N: this station and the others heard recently
    status: StationStatus = StationStatus.AVAILABLE
    sent: int = 0  # beacons that were on the air
    sent_at_ms: int = 0  # the last of them
    ttl_ms: int = 0  # what it advertised
    not_before_ms: int = 0  # the first one: the last run's may have been a moment ago
    missed: bool = False  # the last one was not sent; it is tried again


@dataclass(frozen=True, slots=True)
class BeaconsOn(Event):
    """The operator turns beacons on (Guide 4: off by default). ``not_before_ms`` holds
    the first one back, for the sake of one that an earlier run sent (decision 0148)."""

    not_before_ms: int = 0


@dataclass(frozen=True, slots=True)
class BeaconsOff(Event):
    pass


@dataclass(frozen=True, slots=True)
class StationStarted(Event):
    """The station started: the start-up silence runs from now (spec 4.4)."""


@dataclass(frozen=True, slots=True)
class StationsHeard(Event):
    """Recent stations other than this one (presence, spec 6.2)."""

    count: int


@dataclass(frozen=True, slots=True)
class StatusChanged(Event):
    status: StationStatus


@dataclass(frozen=True, slots=True)
class BeaconScheduler:
    config: BeaconConfig

    def interval_ms(self, state: BeaconState) -> int:
        return self._interval_ms(state.stations)

    def _interval_ms(self, stations: int) -> int:
        """The mean, so long that three quarters of it are the shortest time at least."""
        return max(self._formula_ms(stations), -(-self.config.shortest_ms * 4 // 3))

    def _formula_ms(self, stations: int) -> int:
        return beacon_interval_ms(stations, self.config.airtime_ms, self.config.occupancy)

    def step(self, state: BeaconState, event: Event, now_ms: int) -> Step[BeaconState]:
        if isinstance(event, StationStarted):
            new = replace(state, started_ms=now_ms)
            return Step(new, self._schedule_first(new, now_ms) if new.enabled else ())
        if isinstance(event, BeaconsOn) and not state.enabled:
            new = replace(state, enabled=True, not_before_ms=event.not_before_ms)
            return Step(
                new, self._schedule_first(new, now_ms) if new.started_ms is not None else ()
            )
        if isinstance(event, BeaconsOff):
            return Step(replace(state, enabled=False), (CancelTimer("beacon"),))
        if isinstance(event, StationsHeard):
            return Step(replace(state, stations=max(1, event.count + 1)))
        if isinstance(event, StatusChanged):
            return Step(replace(state, status=event.status))
        if isinstance(event, TimerFired) and event.name == "beacon" and state.enabled:
            return self._due(state, now_ms)
        if isinstance(event, FrameSent):
            return self._sent(state, event, now_ms)
        if isinstance(event, FrameNotSent) and state.enabled:
            again = self._around(self._formula_ms(state.stations))
            return Step(replace(state, missed=True), (again,))
        return Step(state)

    @staticmethod
    def _sent(state: BeaconState, event: FrameSent, now_ms: int) -> Step[BeaconState]:
        assert event.frame is not None and isinstance(event.frame.body, Beacon)
        ttl_ms = event.frame.body.presence_ttl * 1000
        new = replace(state, sent=state.sent + 1, sent_at_ms=now_ms, ttl_ms=ttl_ms, missed=False)
        return Step(new)

    def _schedule_first(self, state: BeaconState, now_ms: int) -> tuple[StartBackoff, ...]:
        assert state.started_ms is not None
        silent_until = state.started_ms + self.config.startup_silence_ms
        wait = max(0, silent_until - now_ms, state.not_before_ms - now_ms)
        # After the silence, start anywhere within one interval, so stations
        # that start together do not beacon together. The shortest time is between
        # beacons: it holds the first one back only after one of an earlier run.
        return (StartBackoff("beacon", wait, self._formula_ms(state.stations)),)

    @staticmethod
    def _around(interval_ms: int) -> StartBackoff:
        """Spec 6.2: randomized by plus or minus 25 %, uniform in [0.75, 1.25] x T_i."""
        return StartBackoff("beacon", interval_ms * 3 // 4, interval_ms // 2)

    def _due(self, state: BeaconState, now_ms: int) -> Step[BeaconState]:
        """The beacon's time has come: it goes out, or waits if that is too soon for
        the stations heard since the last one (decision 0129)."""
        if state.sent:
            stations = state.stations
            if state.sent == 1 and stations > 1:
                stations = max(stations, self.config.first_stations)
            interval, gone = self._interval_ms(stations), now_ms - state.sent_at_ms
            early = interval * 3 // 4 - gone
            left = state.ttl_ms * PUT_OFF_NUM // PUT_OFF_DEN - gone
            if early > 0 and left > 0:
                low = min(early, left)
                return Step(state, (StartBackoff("beacon", low, min(interval // 2, left - low)),))
        # The next one is planned now, so that beacons go on whatever becomes of this one.
        again = self._around(self.interval_ms(state))
        return Step(state, (SendFrame(self.frame(state)), again))

    def frame(self, state: BeaconState) -> Frame:
        """The next beacon. The first one's TTL covers the longer wait that may follow."""
        stations = state.stations if state.sent else max(state.stations, self.config.first_stations)
        body = Beacon(
            int(state.status),
            self.config.capabilities,
            presence_ttl_s(self._interval_ms(stations)),
            self.config.channel_profile,
            self.config.tlvs,
        )
        return Frame(DiscoveryHeader(FrameType.BEACON, 0, self.config.callsign, None), body)


@dataclass(frozen=True, slots=True)
class StartupSilence:
    """Spec 4.4: no discovery-envelope frame in the first discovery idle limit
    after start-up. The runtime holds every discovery frame until ``until_ms``;
    session-envelope frames are not affected."""

    started_ms: int
    silence_ms: int = DISCOVERY_IDLE_LIMIT_MS

    @property
    def until_ms(self) -> int:
        return self.started_ms + self.silence_ms

    def allows(self, frame: Frame, now_ms: int) -> bool:
        return not isinstance(frame.header, DiscoveryHeader) or now_ms >= self.until_ms
