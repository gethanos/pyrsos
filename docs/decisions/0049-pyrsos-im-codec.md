<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0049 The Pyrsos-IM codec

- Task: T5.1
- Status: accepted
- Wire impact: none

## Decisions

1. **Where it lives.** `pyrsos.apps.im` holds Pyrsos-IM's record format and its channel
   parameter, on the application side of the layers: it imports neither the frame codec nor
   the state machines. Channel parameters reach it as (type, value) pairs.
2. **Validation order** (spec 10.3 step 1): the IM type, then the fixed fields, then empty
   text, then the receiver's maximum, then strict UTF-8. A record shorter than a MESSAGE's
   fixed fields is rejected as an unknown type (0x11), as the vector file states; the text
   length counts bytes.
3. **Strict UTF-8 is Python's own strict decoder,** which refuses overlong forms, surrogates
   and truncated sequences. The text is kept exactly as received: no normalization, no
   trimming, NUL kept.
4. **Sending refuses** empty text, text longer than the peer's maximum, a UID outside 64 bits
   and a creation time outside 32 bits, before anything reaches the transport.
5. **Message UIDs** come from `secrets` (spec 10.2); a simulation may inject a seeded source.
6. **The maximum-text parameter.** `max_text_param` writes this station's value (1 to 4096);
   `peer_max_text` reads the peer's, 4096 when absent, and a malformed or out-of-range value
   is an error the channel should refuse.
7. **Evidence.** Every IM vector, valid both ways and invalid with its reason; unit tests for
   the cases the vectors do not reach (the receiver's maximum, reserved types, truncated
   UTF-8); and the decoder fuzzed like the frame decoders, every accepted record encoding
   back to the same bytes.
