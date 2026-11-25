<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0028 DISCONNECT, ERROR and CALLSIGN_ID

- Task: T3.5
- Status: accepted
- Wire impact: none

## Decisions

1. **DISCONNECT** stays in the session machines (decision 0023): retries every
   6 s up to 3 times, an acknowledgement for every copy received, including a
   duplicate after closing, and no effect from a DISCONNECT whose callsign is
   not the stored peer. L06 tests this across two stations with a lost
   acknowledgement.
2. **ERROR.** `ErrorReporter` turns an `Offence`, a frame of this session whose
   validation asked for ERROR, into one ERROR naming the offending type and
   sequence number, with this station's DIR. It remembers the last 64 offending
   sequence numbers, as many as the anti-replay window, and never answers the
   same one twice. It never sends an ERROR for an ERROR frame, malformed or not
   (L07). A received ERROR is reported to the operator and changes nothing.
3. **CALLSIGN_ID.** `Identification` starts its interval when the session comes
   up and restarts it whenever a frame carrying the callsign goes out (any
   discovery frame, DISCONNECT, CALLSIGN_ID). When the interval passes without
   one, it sends CALLSIGN_ID. When the session ends, normally or with the link
   lost, it sends one more if the station is configured to.
4. **Local configuration.** The identification interval (10 minutes by default)
   and the end-of-session rule are station settings for the operator's
   licence conditions; the protocol makes no claim about what any regulator
   requires (spec 8.4).
5. **Quarantine and frame lifetime.** The 600 s channel-number quarantine of
   decision 0026 protects against frames already transmitted on a closed
   channel. When a channel closes both stations stop sending on it, so such
   frames are only those still in flight: one burst of at most 10 s on
   Pyrsos-SIM plus link delay and link-level repeats, far below the
   quarantine. It does not protect against delays of arbitrary length, which
   the link profiles do not produce.
