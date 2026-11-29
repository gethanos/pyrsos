<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0074 The channel lifecycle: what a close leaves behind, and a number used again

- Task: after 0.1.0 (external review, findings 57, 59, 60, 61, 63, 64, 65)
- Status: accepted
- Wire impact: none; specification revision 12 (7.1)

## Decisions

The channel state machine decides when a channel or one of its exchanges is over; the runtime
enforces it on its transmit queue; the record and datagram machines reconcile their own state.
The modem adapter knows nothing of channels, records or datagrams.

1. **A closed channel sends nothing more (59, 61, 63).** On `ChannelClosed` the runtime takes
   back from its queue every record fragment and datagram of the channel, and the channel's
   entries in queued RECORD_ACKs (an ACK with entries for other channels keeps them; one left
   empty goes). Frames of other channels stay. A frame already with the modem finishes.
2. **The sender's boundary is now exact (62, with 0072).** The runtime tells the sender which
   parts it took back; those never left. A record with nothing else handed out ends REJECTED
   0x03; one with any part on the air or still with the modem ends DELIVERY_UNKNOWN.
3. **A number used again starts afresh (60).** The sender forgets the channel's record numbering
   and the receiver its whole history (finished cache, final statuses, pending changes) when the
   channel closes, so a new channel on the number starts at record ID 0 (spec 7.2) and nothing of
   the old lifetime can be taken for the new.
4. **Completed exchanges withdraw their copies (64, 65).** When an OPEN is answered (accepted or
   refused) or runs out of retries, and when a CLOSE is answered or runs out of retries, the
   channel machine emits `WithdrawControl` and the runtime drops copies of that OPEN or CLOSE
   still waiting. A CLOSE just queued is never withdrawn before it can go: withdrawal happens only
   when its exchange is over.
5. **Incoming OPEN (57).** A station refuses an OPEN for a number it closed less than 600 s ago,
   the quarantine the opener should keep anyway. A refused OPEN is remembered for 120 s and its
   duplicates get the same refusal, even if the answer would now be different (spec 9.3).
6. **Evidence.** Channel-machine tests for the quarantine, the refusal cache and both withdrawals;
   a two-station test with two channels, everything queued, one channel closed: only its frames
   go, the CLOSE itself stays, a mixed ACK keeps its other entry, and the record ends REJECTED
   0x03 because nothing of it left; and a test closing a channel while a fragment is with the
   modem, which ends DELIVERY_UNKNOWN. Record numbering restarts at 0 on a number used again.
