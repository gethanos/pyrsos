<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0159 A tune the radio refuses, and transmitting that is blocked

- Task: T7.24
- Status: accepted
- Wire impact: none

## Context

On 2026-12-29 the G90 on Windows answered the tuner's command with Hamlib's error -5, two seconds after a change of band. The gateway took
it for a fault of the radio. Its next readback found PTT keyed, which it held as `ptt_stuck` until the operator pressed Recover. The G90
had answered the frequency command of earlier tunes with the same error and had taken the frequency (0090), so the likely reading is
that it was tuning. That was not observed directly.

For two minutes nothing could be transmitted. The page showed `ptt_stuck` in the header, and "Send anyway" was offered for a call that could
not go out.

## Decisions

1. **What PTT reads back decides whether the radio tunes,** not its answer to the tuner's command, as the dial decides for the frequency
   command (0090). If a readback finds PTT keyed, the tune goes on as any other. If PTT reads released from the first one, the radio did not
   tune: the tune ends as `tune_refused`, and the station goes on. A command without any answer from `rigctld` stays a fault.
2. **The page says in words why transmitting is blocked and what to do.** It tells apart what the gateway lifts by itself, once the radio
   answers and is in receive, and what waits for Recover.
3. **"Send anyway" is there for as long as a call waits to be sent** and the station may transmit. It was there only in the seconds in which
   something was heard, so it came and went. Asked for while transmitting is blocked, it answers `inhibited`.
4. **A call that waits because the modem is unavailable says so.** The page said that it waited for a free channel.

## Limits

- A tune shorter than the readback's settling period of a second, on a radio that also refuses the command, is reported as refused.
- Not tried on the G90 yet.
