<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0026 Channel number reuse and reporting each closure once

- Task: with T3.4
- Status: accepted
- Wire impact: none

## Decisions

1. **Rotating numbers.** Record IDs start at 0 on every channel (spec 7.2), and a
   record-level retry is a new frame with a new sequence number, so the
   anti-replay window does not stop a late frame of a closed channel. A new
   channel therefore takes the first usable number after the last one this
   station opened, wrapping around its range, instead of the lowest free one.
2. **Quarantine.** A closed number is not opened again for 600 s after it
   closed. With 127 numbers per station, a session practically never returns
   to a number; when every number is in use or in quarantine, opening is
   refused locally.
3. **Each closure reported once.** When the session ends, `ChannelClosed` is
   produced for channels still open or opening only; a channel already closing
   reported it when its close began. Every channel thus produces exactly one
   `ChannelClosed`, whichever way it ends.
4. **Specification.** Spec 7.1 should say that a station does not reuse a channel
   number in the same session soon after closing it. This is a sender rule with
   no wire change, for the next specification revision.
