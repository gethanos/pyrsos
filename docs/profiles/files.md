<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Application profile 0x0103 v1: File Transfer

Status: registered (decision 0173). A file from one station to another, in pieces. Section numbers refer to the Pyrsos Protocol Specification v1.0.

- **Channel.** Its opening and the answer have one critical parameter, base type `0x10`: the identity `61cd4a4154c05db8`, 8 bytes. A station whose
  application has another refuses the channel with status 2 (7.1).
- **Records.** The first byte says what a record is. Offers and answers are UTF-8 text, their parts separated by the character U+001F. At most 200,000 bytes of a file
  go on the air.

**Offer,** from the station that has the file:

| Part | Value |
| --- | --- |
| `O` | |
| Number of the file | 8 hexadecimal digits in lower case, chosen at random |
| Name | At most 80 characters, without a folder |
| Size | Of the file, in bytes, at most 2,000,000 |
| Sent | How many bytes go on the air, at most 200,000 |
| Piece | Bytes of them in each piece but the last, at most 3,994 |
| Check | CRC-32 of the file (ISO 3309), 8 hexadecimal digits in lower case |
| Packed | `z` if what is sent is the file in the zlib format (RFC 1950), else empty |

**Answer,** from the other station:

| Part | Value |
| --- | --- |
| `A` | |
| Number of the file | |
| Answer | `y`: send it. `n`: refused. `d`: it is here, whole, and the check is right. `w`: all pieces came and the check is wrong; they were discarded |
| Pieces | With `y`, the numbers of the pieces that are here already, separated by commas; else empty |

**Piece:**

| Bytes | Value |
| --- | --- |
| 1 | `P`, 0x50 |
| 4 | Number of the file |
| 1 | Number of the piece, from 0 |
| The rest | Its bytes |

**How it goes.** The station offers the file, and sends pieces only after `y`, those that the other station does not have. The operator of the other station answers the first offer.
After an interruption the same offer is sent again, and the other station answers it by itself with what it has. When it has all pieces it unpacks the file,
checks its size and its CRC-32, and answers `d` or `w`.

**What a receiver does.** It ignores an offer that is not as above, and one with the number of a file that it has from the same station with another size, piece or check.
It ignores a piece of a file that it did not accept, one that it has, and one of another length than its place has. It stops unpacking at the size that was offered. Nothing
of a file is opened or run.

**When it may be sent.** Not on a calling frequency. The gateway sees to this and asks its operator (decision 0177).

**Implementation:** [`files.html`](../../src/pyrsos/gateway/stationapps/files.html), AGPL-3.0-or-later. It comes with the gateway (decision 0172).
