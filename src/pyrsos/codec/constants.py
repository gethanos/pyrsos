# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wire constants of Pyrsos v1 (Guide 5.1: magic numbers live here or in a profile).

Simulation defaults for timers and budgets are not wire constants; they belong
to the state machines and link profiles that use them.
"""

from typing import Final

# spec 1, 5.1, 5.2: the wire version byte.
WIRE_VERSION: Final = 0x01

# spec 4.1: callsigns.
CALLSIGN_MIN_LEN: Final = 1
CALLSIGN_MAX_LEN: Final = 12
CALLSIGN_ALPHABET: Final = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/")

# spec 4.3: CRC-32C (Castagnoli), reflected.
CRC_SIZE: Final = 4
CRC32C_POLY_REFLECTED: Final = 0x82F63B78
CRC32C_INIT: Final = 0xFFFFFFFF
CRC32C_XOROUT: Final = 0xFFFFFFFF
CRC32C_CHECK: Final = 0xE3069283  # CRC-32C of ASCII "123456789"

# spec 4.2: Session ID, two 16-bit halves.
SESSION_ID_MODULUS: Final = 1 << 32

# spec 4.4: sequence numbers and the anti-replay window.
SEQUENCE_MODULUS: Final = 1 << 16
SEQUENCE_HALF: Final = 1 << 15  # 0 < d < 32768 means "newer"
ANTI_REPLAY_WINDOW_MIN: Final = 32
ANTI_REPLAY_WINDOW_MAX: Final = 1024

# spec 5.1: discovery envelope. Version, type, flags, sequence (2), source
# length, destination length = 7 header bytes; overhead adds the CRC.
DISCOVERY_HEADER_SIZE: Final = 7
DISCOVERY_OVERHEAD: Final = DISCOVERY_HEADER_SIZE + CRC_SIZE  # plus both callsigns
DISCOVERY_TYPE_MIN: Final = 0x01
DISCOVERY_TYPE_MAX: Final = 0x1F
BROADCAST_DESTINATION_LEN: Final = 0

# spec 5.2: session envelope. Version, type, flags, Session ID (4), sequence (2).
SESSION_HEADER_SIZE: Final = 9
SESSION_OVERHEAD: Final = SESSION_HEADER_SIZE + CRC_SIZE  # 13 bytes
SESSION_TYPE_MIN: Final = 0x20
SESSION_TYPE_MAX: Final = 0xFF
EXPERIMENTAL_TYPE_MIN: Final = 0xF0  # 0xF0-0xFF, local only

# spec 5.3: flags.
FLAG_DIR: Final = 0x01  # session: 0 = sent by initiator, 1 = sent by responder
FLAG_POLL: Final = 0x02  # session: last frame of the sender's burst
FLAG_PACKED: Final = 0x04  # session, record data only: the record is packed (spec 7.2)
SESSION_FLAGS_DEFINED: Final = FLAG_DIR | FLAG_POLL | FLAG_PACKED
DISCOVERY_FLAGS_DEFINED: Final = 0x00

# spec 5.7: TLVs.
TLV_HEADER_SIZE: Final = 2
TLV_CRITICAL: Final = 0x80
TLV_BASE_MASK: Final = 0x7F
TLV_MAX_VALUE_LEN: Final = 0xFF

# spec 5.8: profile registries (16-bit ID, 8-bit version).
PROFILE_ID_INVALID: Final = 0x0000
PROFILE_ID_INTEROPERABLE_MAX: Final = 0x00FF
PROFILE_ID_REGISTERED_MAX: Final = 0x7FFF
PROFILE_ID_EXPERIMENTAL_MIN: Final = 0x8000

# spec 6.1: BEACON presence TTL is nonzero.
PRESENCE_TTL_MIN: Final = 1

# spec 6.3, 6.4: session setup limits.
MIN_LINK_OFFERS: Final = 1
MAX_LINK_OFFERS: Final = 8
MAX_SETUP_CHANNELS: Final = 8

# spec 7.1: channel numbers.
CHANNEL_CONTROL: Final = 0
CHANNEL_INITIATOR_MIN: Final = 1
CHANNEL_INITIATOR_MAX: Final = 127
CHANNEL_RESPONDER_MIN: Final = 128
CHANNEL_RESPONDER_MAX: Final = 254
CHANNEL_RESERVED: Final = 255

# spec 7.2, 7.3: records.
RECORD_ID_MODULUS: Final = 1 << 16
MAX_OUTSTANDING_RECORDS: Final = 256  # per channel, sender side
RECORD_ID_WINDOW: Final = 256  # receiver window and completed-ID cache
FRAGMENT_COUNT_MIN: Final = 2
FRAGMENT_COUNT_MAX: Final = 0xFFFF
FRAGMENT_BYTES_MIN: Final = 1
RECORD_BYTES_MIN: Final = 1  # RECORD_SINGLE, spec rev 8

# spec 7.4: RECORD_ACK.
RECORD_ACK_MIN_ENTRIES: Final = 1
RECORD_ACK_MAX_ENTRIES: Final = 16
RECORD_ACK_BITMAP_MIN_LEN: Final = 1  # bytes
RECORD_ACK_BITMAP_MAX_LEN: Final = 32  # bytes
REJECT_RETRYABLE: Final = 0x80  # bit 7 of a reject reason
APP_REJECT_REASON_MIN: Final = 0x10
APP_REJECT_REASON_MAX: Final = 0x3F

# spec 7.8: DATAGRAM payload is 1 to MTU - 14 bytes (envelope 13 + channel 1).
DATAGRAM_OVERHEAD: Final = SESSION_OVERHEAD + 1
DATAGRAM_PAYLOAD_MIN: Final = 1

# spec 8.1: SNR byte is signed dB in 2500 Hz; 0x80 means unknown.
SNR_UNKNOWN: Final = 0x80
SNR_MIN_DB: Final = -127  # signed byte without the 0x80 marker
SNR_MAX_DB: Final = 127
TRANSITION_ID_NONE: Final = 0
UTC_UNKNOWN: Final = 0

# spec 11.1: minimum session MTU any link profile may declare.
MTU_MIN: Final = 64

# spec 12.2: QSY.
QSY_MIN_CANDIDATES: Final = 1
QSY_MAX_CANDIDATES: Final = 3

# spec 5.7: Maidenhead locator TLV, 4/6/8/10 characters in pairs: field A-R,
# square 0-9, subsquare A-X, then alternating 0-9 and A-X.
LOCATOR_LENGTHS: Final = frozenset({4, 6, 8, 10})
LOCATOR_FIELD_MAX: Final = "R"
LOCATOR_SUBSQUARE_MAX: Final = "X"
