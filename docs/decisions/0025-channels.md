<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0025 Channels

- Task: T3.3
- Status: accepted
- Wire impact: none

## Decisions

1. **One machine per session.** `Channels` holds every channel of a session
   with its profile, phase, own and peer parameters and cached reply. It is
   configured with the station's role, which fixes its number range and its
   DIR, the Session ID, and the application profiles it serves.
2. **Numbers.** Setup channels are numbered 1, 2, 3 ... in request order and
   only accepted ones open. A new channel takes the lowest number in the
   station's range that is not in use; a closed number may be used again.
3. **Answering CHANNEL_OPEN**, in this order: an open channel with the same
   number and profile gets its cached reply (spec 9.3); any other number in use,
   0, 255 or a number outside the opener's range gets status 5; an application
   not served gets status 1, or status 2 if another version of it is served; a
   critical parameter the application does not read gets status 2 (spec 5.7);
   too many open channels give status 3; otherwise status 0 with this
   station's own parameters.
4. **Critical parameters in a reply or a setup result** that the application
   does not read make the opener close the channel with reason 1 (spec 5.7).
5. **Closing.** A CHANNEL_CLOSE is answered with a CLOSE for the same channel
   and the same reason. A duplicate of the peer's CLOSE is answered again; a late
   copy of the peer's answer to this station's own CLOSE is not, so CLOSEs never
   bounce between the stations. A station closing a channel retries its CLOSE
   up to 3 times, 6 s apart, then treats the channel as closed. When the
   session ends, every channel closes without frames.
6. **Opening retries.** CHANNEL_OPEN is retried like CLOSE, up to 3 times, 6 s
   apart; without a reply the channel is reported refused.
7. **Limit.** At most 8 channels are open at once by default; the ninth gets
   status 3, or is refused locally.
8. **Records on a closing channel.** Every way a channel closes, locally, by the
   peer or with the session, produces `ChannelClosed`. The record machines (T4)
   end that channel's records REJECTED 0x03 on it, and the H02 test is extended
   with them.
