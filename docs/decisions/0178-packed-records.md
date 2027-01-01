<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0178 Packed records

- Task: T7.33
- Status: accepted
- Wire impact: yes, only between two stations that both have it: capability bit 3 and the flag PACKED (spec 5.3, 5.6, 7.2)

## Context

Every byte of a record takes time on the air, and the text of messages, forms and points on a map can be written in fewer bytes. Greek text most of all: it has two bytes for each letter.

## Decisions

1. **The transport packs, and not each application.** A record goes packed as a whole and is unpacked before the application gets it. So every application has it, those of others too, and none has to do
   anything.
2. **The method is raw DEFLATE** (RFC 1951). It is published, old, and in the standard library of nearly every language. There is no dictionary of common words: both stations would need the same one.
3. **The two stations agree once, when the session opens,** with one of the capability bits that SESSION_REQUEST and SESSION_ACCEPT have anyway. That costs no byte. A station without it ignores the bit
   (5.6), so nothing changes with release 0.5.0 and earlier ones. Another method would get another bit.
4. **A record is packed only if that makes it shorter.** A flag in the header that every frame has anyway says which it is. So a record never becomes longer, and a short message, or a file that is packed
   already, goes as it is.
5. **The limits are those of the record itself.** A receiver stops unpacking at its maximum record size, so that some bytes on the air cannot fill its memory.
6. **Datagrams and the transport's own frames are not packed.**

## Result

Seconds from sending a record to the answer that the other application has it, between two whole stations on the modem of Pyrsos-DATAC in simulation, at a steady 12 dB. *Start* is the mode that a session
begins in, *fast* the one it has after some traffic. One run of each.

| Record | Bytes | Packed | Start | Start, packed | Fast | Fast, packed |
| --- | --: | --: | --: | --: | --: | --: |
| Message, 135 letters, English | 135 | 102 | 13.6 | 9.4 | 9.1 | 8.0 |
| Message, 198 letters, Greek | 358 | 202 | 23.9 | 13.1 | 8.7 | 8.7 |
| Situation report, Greek | 569 | 330 | 22.5 | 11.6 | 19.0 | 8.7 |
| 8 points of a map | 597 | 351 | 17.9 | 11.0 | 19.8 | 9.6 |

A message of 20 bytes gets no shorter.

## Limits

- The time that an application is told before it sends (`estimate`) is for the bytes as they are. The record may need less.
- A record that is packed, damaged and passes the checksums of its frames is rejected as a whole. It is not delivered in part.
- Not tried on a radio.
