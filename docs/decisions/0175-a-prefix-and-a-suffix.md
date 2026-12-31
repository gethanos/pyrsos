<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0175 A prefix and a suffix for the callsign

- Task: T7.30
- Status: accepted
- Wire impact: none. Prefixes and suffixes are part of a callsign on the air already (specification 4.1)

## Context

An operator abroad or away from home signs as `DL/SV1TEU` or `SV1TEU/P`. The callsign was asked at setup only, so he had to change the station file by hand.

## Decisions

1. **The operator sets a prefix and a suffix in *Status*, *Settings*, *Station*,** beside his callsign, which stays as setup saved it. Together they have at most 12
   characters, as on the air. Either may be empty.
2. **Each form is a station of its own,** as the specification has it. Others see a new station and have a new conversation with it. Nothing ties the forms together.
3. **The station starts anew with it, in the same program.** Its transmission is ended, PTT is read back, the radio and the sound card are closed and opened again, as when the
   gateway ends and is started. Frequency, messages, settings and apps are those of before, and it goes on with its discovery numbers (0161).
4. **Not while a session is open,** since the other station talks with the callsign it knows. The operator closes the session first.
5. **Messages that wait go out under the callsign in use when they are sent.**
6. **The choice is in the store,** so the station file is never written again (0094), and it holds over a restart. A callsign saved whole at setup, such as `SV1TEU/P`, is shown in its
   parts, and the suffix can be taken off. If the station file later gets a callsign that is too long for the choice, the file's counts alone.

## Limits

- A message that was stored by the other station but not confirmed before the change, and is sent again after it, is there twice: the other station keeps messages by callsign (specification 10).
- Tested with an emulated radio and emulated sound cards. Not tried on a radio.
