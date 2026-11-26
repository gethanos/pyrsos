<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0043 Datagrams

- Task: T4.7
- Status: accepted
- Wire impact: none

## Decisions

1. **One machine per session.** `Datagrams` knows whether the session negotiated
   the DATAGRAM capability (bit 1 of the agreed capabilities) and which channels
   are open; the runtime creates it with the session and keeps its channels with
   the channel machine.
2. **Sending.** A datagram goes once, in one frame, without POLL, credit or
   acknowledgement. Nothing is sent, and `send_datagram` returns false, when the
   capability was not negotiated (D01), the channel is not open, or the payload is
   empty or longer than MTU minus 14 bytes.
3. **Receiving.** A datagram from the peer on an open channel goes to the
   channel's application (`register_datagram_handler`); without the capability, or
   on a channel not open, it is discarded (D01). Duplicates never reach it: the
   anti-replay window removes them, and a datagram has no duplicate response.
4. **No transport answer.** The receiver sends nothing for a datagram; any answer is
   the application's own.
