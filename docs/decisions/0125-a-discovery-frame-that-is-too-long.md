<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0125 A discovery frame that is too long for the link profile

- Task: before T7.7
- Status: accepted
- Wire impact: none

## The defect

A link profile sets the longest discovery frame it carries (spec 5.1). The length of a discovery frame depends on
the callsigns, the link profiles offered and the channels asked for, and a station did not compare the two
before sending. The modem refused such a frame, but only when the radio was already keyed. A SESSION\_REQUEST that
was too long was tried five times, each time with PTT on and nothing sent, and ended as `failed` without a
reason.

## Decisions

1. **A discovery frame longer than the link profile's maximum is never queued.** The station's log names
   the frame, its length and the maximum. Nothing is keyed for it.
2. **A SESSION\_REQUEST that is too long ends the attempt at once,** as `frame_too_long`. No repeat would be
   shorter.
3. **A SESSION\_ACCEPT that is too long becomes a SESSION\_REJECT** with reason 7, resource limit, which
   always fits. The caller learns of it and does not wait.
4. **A BEACON that is too long is not sent.** The station's other work goes on.

Session frames are built within the session's MTU and cannot be too long.
