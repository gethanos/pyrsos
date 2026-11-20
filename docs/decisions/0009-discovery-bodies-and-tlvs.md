<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0009 Discovery frame bodies and TLVs

- Task: T1.4
- Status: accepted
- Wire impact: none

## Context

T1.4 adds `codec/tlv.py` and `codec/frames.py`: the TLV codec, the bodies of
the six discovery-envelope frames (BEACON, SESSION\_REQUEST, SESSION\_ACCEPT,
SESSION\_REJECT, RESUME, RESUME\_ACK) and validation step 8 of spec 5.4 for
them. Several spec rules say what a field may hold but not who rejects a
violation, and the vectors need some of them answered.

## Decisions

1. **Bodies and codec.** Each body is a frozen dataclass named after its frame
   type with the vector field names (`request_id`, `initiator_half`,
   `max_record`, `credit`, `link_offers`, `channels`, `tlvs`, ...).
   `decode_frame` runs `decode_envelope` and then the body decoder;
   `encode_frame` is its inverse and `FrameCodec` implements the Guide 6.2
   `Codec` contract. Session-envelope types raise `NotImplementedError` until
   T1.5 adds their bodies.
2. **`ProfileRef` moves to the codec.** Frames carry (profile ID, version)
   pairs, and the codec may not import `link_api`. `ProfileRef` is now defined
   in `codec/interface.py` and re-exported unchanged by `link_api` and
   `transport.api`, so there is one type for one concept. Guide 6.2 and 6.4
   say so.
3. **TLVs are kept in wire order.** A BEACON's TLVs are a tuple of
   `MaidenheadLocator`, `LinkProfiles`, `ApplicationProfiles` and `Tlv` (an
   unknown optional TLV, "skipped" by keeping it unread), so every accepted
   frame re-encodes byte for byte (V-TLV-OPTIONAL-001, V-BEACON-001 whose TLVs
   are not in type order). Known TLVs carry their critical mark.
4. **Known depends on where a TLV is.** Following the "Allowed in" column of
   spec 5.7: BEACON knows 0x01-0x03; the session TLVs of SESSION\_REQUEST and
   SESSION\_ACCEPT know none in v1, so 0x01-0x03 are unknown there; a
   per-channel parameter block passes 0x10-0x3F, critical or not, to the
   channel's application profile as raw `Tlv` values and treats every other
   base type as unknown. Experimental types 0x70-0x7F are unknown, as
   experimental frame types are (decision 0007).
5. **A known TLV with a bad value rejects the frame** whether or not it is
   marked critical: C09 and both X-LOCATOR vectors use an optional locator TLV.
   Profile lists must be whole 3-byte entries.
6. **What the codec rejects.** It rejects what it cannot parse (truncated,
   trailing, TLV structure), counts and values outside the range their spec
   table states (BEACON TTL 0, no Link profiles TLV, Request ID or initiator
   half 0, 0 or more than 8 offers, more than 8 requested channels,
   parameters on a channel result whose status is not 0), and codes the
   receiver cannot act on: an unknown RESUME cause or RESUME\_ACK status, and a
   transition ID that does not fit the cause (0 for link loss; nonzero for a
   QSY failure, since transition ID 0 means none, spec 8.1). It keeps codes
   whose handling does not depend on the exact value: BEACON status (spec 6.1
   says so), SESSION\_REJECT reason, channel status (anything but 0 is a
   refusal), and reserved capability bits, which are never in effect because a
   capability needs both stations (spec 5.6).
7. **SESSION\_ACCEPT checks belong to the initiator.** Spec 6.4 has the
   initiator verify the echoed Request ID and initiator half, that the profile
   was offered, the capability subset and the channel count, and fail the
   setup on a mismatch. The codec therefore decodes such an ACCEPT, including
   a zero responder half (X-SESSION-HALF-001, "initiator fails setup") and a
   channel count above 8; T3.1 implements the checks.
8. **Rule strings.** `"5.4/8"` for truncated or trailing bytes and for a
   parameter block running past the payload, `"5.7"` for TLV structure,
   unknown critical TLVs and invalid TLV values, and the defining section for
   field rules: `"6.1"`, `"6.3"`, `"6.4"`, `"8.3"`. Every rejection of a
   discovery frame is a silent discard, because ERROR exists only in a session
   (spec 8.6).
9. **Allocation.** Body decoders read from the envelope's read-only view and
   check every length before slicing; the objects they build are bounded by
   the frame, which step 1 already limited to the discovery maximum.
10. **Encoder symmetry.** The encoders raise `ValueError` for any body the
    decoder would reject or read back differently, including a raw `Tlv` for a
    type that has a typed class and an unknown critical TLV. Reserved
    capability bits are encoded as given, so that decoding and re-encoding
    stays exact; the state machines set only defined bits.

## Open points for the specification

Settled in spec rev 8 (decision 0011), which supersedes this list where the two differ.

None of these changes a valid vector; each would change spec text and some
would add invalid vectors (and the counts in 14), so they are left for a spec
revision rather than settled here.

- Spec 5.7 does not say whether a TLV may appear twice in one list (two
  locators, two Link profiles TLVs), nor whether a Link profiles TLV may be
  empty, which would make the 6.1 "MUST be present" rule empty. The codec
  accepts and keeps both cases.
- Spec 5.7 does not say what a receiver does with a critical
  application-profile parameter it does not understand: reject the whole
  SESSION\_REQUEST, or refuse that channel (status 1 or 2). The codec passes
  it to the application layer.
- Spec 5.6 marks capability bits 3-15 "Reserved, zero" but does not say that
  a receiver ignores them; decision 6 assumes it does.
- Spec 6.5 and 7.1 do not say how an unknown SESSION\_REJECT reason or channel
  status is handled; decision 6 assumes "unspecified" and "refused".
- Spec 8.3 says the transition ID is 0 for cause 0 but not that it is nonzero
  for cause 1.
