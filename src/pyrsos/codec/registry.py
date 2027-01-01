# SPDX-License-Identifier: AGPL-3.0-or-later
"""Registries of Pyrsos v1 as enums, with the specification's numbers and names.

Every enum here is checked against the specification text by
tests/unit/test_registry_enums.py, so a renumbering on either side fails CI.
Application-profile registries (Pyrsos-IM types and reasons) live with their
profile in pyrsos.apps.
"""

import enum

from pyrsos.codec.constants import (
    DISCOVERY_TYPE_MAX,
    PROFILE_ID_INTEROPERABLE_MAX,
    PROFILE_ID_INVALID,
    PROFILE_ID_REGISTERED_MAX,
    REJECT_RETRYABLE,
)


class Envelope(enum.Enum):
    """spec 5: which envelope a frame type uses."""

    DISCOVERY = "discovery"
    SESSION = "session"


class FrameType(enum.IntEnum):
    """spec 5.5."""

    BEACON = 0x01
    SESSION_REQUEST = 0x02
    SESSION_ACCEPT = 0x03
    SESSION_REJECT = 0x04
    RESUME = 0x05
    RESUME_ACK = 0x06
    LINK_PROBE = 0x20
    LINK_PROBE_REPLY = 0x21
    CALLSIGN_ID = 0x22
    DISCONNECT = 0x23
    DISCONNECT_ACK = 0x24
    ERROR = 0x25
    CHANNEL_OPEN = 0x26
    CHANNEL_OPEN_REPLY = 0x27
    CHANNEL_CLOSE = 0x28
    RECORD_SINGLE = 0x30
    RECORD_FRAGMENT = 0x31
    RECORD_ACK = 0x32
    RECORD_CANCEL = 0x33
    DATAGRAM = 0x34
    QSY_PROPOSE = 0x40
    QSY_ACCEPT = 0x41
    QSY_REJECT = 0x42
    QSY_COMMIT = 0x43
    QSY_COMMIT_ACK = 0x44

    @property
    def envelope(self) -> Envelope:
        # spec 5.1, 5.2: the type range decides the envelope.
        return Envelope.DISCOVERY if self.value <= DISCOVERY_TYPE_MAX else Envelope.SESSION

    @property
    def is_qsy(self) -> bool:
        # spec 5.6, 12: QSY frames exist only when capability bit 0 is negotiated.
        return FrameType.QSY_PROPOSE <= self.value <= FrameType.QSY_COMMIT_ACK


class Capability(enum.IntFlag):
    """spec 5.6: transport capability bits (16 bits; 4-15 reserved, zero)."""

    QSY = 1 << 0
    DATAGRAM = 1 << 1
    UTC_SYNCHRONIZED = 1 << 2
    PACKED_RECORDS = 1 << 3


CAPABILITIES_DEFINED = (
    Capability.QSY | Capability.DATAGRAM | Capability.UTC_SYNCHRONIZED | Capability.PACKED_RECORDS
)


class TlvType(enum.IntEnum):
    """spec 5.7: base TLV types (bit 7 of the type byte marks a critical TLV)."""

    MAIDENHEAD_LOCATOR = 0x01
    LINK_PROFILES = 0x02
    APPLICATION_PROFILES = 0x03


TLV_APP_PARAMETER_MIN = 0x10  # spec 5.7: application-profile parameters
TLV_APP_PARAMETER_MAX = 0x3F
TLV_EXPERIMENTAL_MIN = 0x70  # spec 5.7: local only
TLV_EXPERIMENTAL_MAX = 0x7F


class ProfileClass(enum.Enum):
    """spec 5.8: registry class of a profile ID."""

    INVALID = "invalid"
    INTEROPERABLE = "interoperable"
    REGISTERED = "registered"
    EXPERIMENTAL = "experimental"

    @classmethod
    def of(cls, profile_id: int) -> "ProfileClass":
        if not 0 <= profile_id <= 0xFFFF:
            raise ValueError(f"profile ID out of 16-bit range: {profile_id}")
        if profile_id == PROFILE_ID_INVALID:
            return cls.INVALID
        if profile_id <= PROFILE_ID_INTEROPERABLE_MAX:
            return cls.INTEROPERABLE
        if profile_id <= PROFILE_ID_REGISTERED_MAX:
            return cls.REGISTERED
        return cls.EXPERIMENTAL


class LinkProfileId(enum.IntEnum):
    """docs/registry/link-profiles.toml."""

    PYRSOS_DATAC = 0x0001
    PYRSOS_SIM = 0x8001
    TEST_ARDOP = 0x8003  # for tests only


class AppProfileId(enum.IntEnum):
    """docs/registry/app-profiles.toml; spec 5.8."""

    PYRSOS_IM = 0x0001
    WEATHER_REPORT = 0x0100
    FOUR_IN_A_ROW = 0x0101
    EMCOMM_FORMS = 0x0102
    FILE_TRANSFER = 0x0103
    EMCOMM_MAP = 0x0104


class StationStatus(enum.IntEnum):
    """spec 6.1: BEACON station status; unknown values display as UNAVAILABLE."""

    AVAILABLE = 0
    BUSY = 1
    AWAY = 2
    UNAVAILABLE = 3


class SessionRejectReason(enum.IntEnum):
    """spec 6.5."""

    UNSPECIFIED = 0
    BUSY = 1
    NO_COMMON_LINK_PROFILE = 2
    UNSUPPORTED_CAPABILITY_COMBINATION = 3
    OPERATOR_DECLINED = 4
    INVALID_REQUEST = 5
    RADIO_OR_CHANNEL_UNAVAILABLE = 6
    RESOURCE_LIMIT = 7
    POLICY = 8


class ChannelStatus(enum.IntEnum):
    """spec 7.1: channel results in SESSION_ACCEPT and CHANNEL_OPEN_REPLY."""

    ACCEPTED = 0
    UNSUPPORTED_APPLICATION_PROFILE = 1
    UNSUPPORTED_VERSION = 2
    RESOURCE_LIMIT = 3
    DECLINED = 4
    CHANNEL_NUMBER_IN_USE_OR_OUT_OF_RANGE = 5


class ChannelCloseReason(enum.IntEnum):
    """spec 7.1: CHANNEL_CLOSE reason."""

    NORMAL = 0
    APPLICATION_ERROR = 1
    RESOURCE_LIMIT = 2
    SESSION_CLOSING = 3


class RecordStatus(enum.IntEnum):
    """spec 7.4: RECORD_ACK entry status."""

    PARTIAL = 0
    RECEIVED = 1
    ACCEPTED = 2
    REJECTED = 3


class RecordRejectReason(enum.IntEnum):
    """spec 7.4: transport reject reasons; bit 7 set = retryable.

    0x10-0x3F (with or without bit 7) belong to the channel's application profile.
    """

    EXCEEDS_MAXIMUM_SIZE = 0x01
    INCONSISTENT_FRAGMENTS = 0x02
    CHANNEL_CLOSED = 0x03
    RESOURCES_EXHAUSTED = 0x84
    CANCELLED_OR_EXPIRED = 0x05

    @property
    def retryable(self) -> bool:
        return bool(self.value & REJECT_RETRYABLE)


class ResumeCause(enum.IntEnum):
    """spec 8.3."""

    LINK_LOSS = 0
    QSY_FAILURE = 1


class ResumeStatus(enum.IntEnum):
    """spec 8.3."""

    RESUMED = 0
    UNKNOWN_SESSION = 1
    CLOSING = 2


class DisconnectReason(enum.IntEnum):
    """spec 8.5."""

    NORMAL = 0
    OPERATOR_REQUEST = 1
    LINK_FAILURE = 2
    RADIO_FAILURE = 3
    PROTOCOL_INCOMPATIBILITY = 4
    IDLE_TIMEOUT = 5
    RESOURCE_LIMIT = 6


class ErrorCode(enum.IntEnum):
    """spec 5.9: ERROR frame codes (16 bits)."""

    MALFORMED_FRAME = 0x0001
    UNSUPPORTED_FEATURE = 0x0002
    INVALID_CHANNEL = 0x0003
    INVALID_STATE = 0x0004
    INVALID_RECORD = 0x0005
    RESOURCE_UNAVAILABLE = 0x0006
    RADIO_UNAVAILABLE = 0x0007
    MODEM_UNAVAILABLE = 0x0008
    TIMEOUT = 0x0009
    INVALID_FREQUENCY = 0x000A
    INVALID_PROFILE = 0x000B
    FLOW_CONTROL_VIOLATION = 0x000C


class QsyRejectReason(enum.IntEnum):
    """spec 12.2."""

    NO_SUITABLE_CANDIDATE = 0
    FREQUENCY_NOT_PERMITTED = 1
    CHANNEL_OCCUPIED = 2
    LOCAL_RADIO_LIMITATION = 3
    OPERATOR_DECLINED = 4
    CONFLICTING_DUPLICATE = 5
    ANOTHER_TRANSACTION_ACTIVE = 6
