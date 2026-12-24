<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Link profile 0x8002 v1: Pyrsos-DATAC

Status: experimental (decision 0112). It is not tested on RF. Until field testing is complete, its use there
is for testing, at the operator's responsibility. Section numbers without a document name
refer to the Pyrsos Protocol Specification v1.0. Items marked *provisional* are first values, set again
from measurement in the task named.

## 1. Parameters

| Parameter | Value |
| --- | --- |
| Profile ID, version | `0x8002`, 1 (experimental range) |
| Waveform | DATAC3 and DATAC1, the raw data modes of the codec2 library, 1.2.0 or later (LGPL-2.1), with the library's default clipping and transmit filter |
| MTU | 124 bytes |
| Maximum discovery frame | 124 bytes |
| Blocks per burst | 1 |
| Maximum burst duration | 4.4 s |
| Anti-replay window | 64 |
| Link ARQ | None (record ARQ only) |
| Soft combining | Not supported |

The waveform is defined by the library's published source. The stored waveform of
`tests/unit/adapters/datac_waveform.json` pins it (decision 0111).

## 2. Modes

| Mode | Name | Modulation and code | Payload | Net rate | Burst | Occupied audio | Use |
| --: | --- | --- | --: | --: | --: | --- | --- |
| 0 | DATAC3 | OFDM, 9 carriers, QPSK, LDPC (2048,1024) | 126 bytes | 296 bit/s | 3.41 s | 1100 to 1900 Hz | Robust mode: discovery, session control, acknowledgements, recovery, QSY, link control; every session starts here |
| 1 | DATAC1 | OFDM, 27 carriers, QPSK, LDPC (8192,4096) | 510 bytes | 927 bit/s | 4.40 s | 650 to 2350 Hz | Record and datagram frames |

- The net rate counts the block's payload over the whole burst.
- The audio is sent on upper sideband, so occupied audio is also the occupied bandwidth above the
  dial frequency. It is the band to plan with: it holds 99% of the power, measured on the waveform
  before a radio as 1140 to 1860 Hz and 660 to 2340 Hz and rounded outward to 50 Hz. The modes'
  nominal bandwidths are 500 and 1700 Hz.
- A channel profile that permits less than 1700 Hz permits mode 0 only.
- A receiver accepts a frequency difference of up to 50 Hz between the two stations.
- Mode 0 is the only mode a station may use before a session exists. A receiver listens for both
  modes at all times.
- DATAC4 is not part of this profile. A more robust mode would have to be the robust mode (11.2),
  so it belongs to a profile of its own.

## 3. Block format (below Pyrsos)

Each burst carries one block, which fills the mode's payload exactly. The waveform's own 16-bit
checksum covers the block, and a block that fails it is not received.

| Field | Size |
| --- | --: |
| Format (`0x51`) | 1 |
| Items, one after another | variable |
| Padding, all zero | rest |

An item starts with one byte:

| First byte | Item |
| --- | --- |
| `0x00` | No more items; every byte from here to the end is zero |
| `0x01` to `0x7C` (1 to 124) | A Pyrsos frame of that length follows |
| `0x80` to `0xFF` | A link control item: its body's length (1), then the body |
| `0x7D` to `0x7F` | Invalid |

The padding is absent when the items fill the block. A sender puts at least one item in a block.

| Code | Link control item | Body |
| --- | --- | --- |
| `0x81` | RATE\_REQUEST | Session ID (4), transaction ID (1), current mode (1), requested mode (1) |
| `0x82` | RATE\_CONFIRM | The same |

Multi-byte fields are big-endian. A receiver skips a link control item with a code it does not
know. It discards the whole block if the format byte differs, an item is cut off by the end of
the block, a length is invalid, a rate item's body is not 7 bytes or names an unknown mode, a
padding byte is not zero, or there is no item. Each Pyrsos frame keeps its own CRC and is checked as in
5.4.

One 124-byte frame fits a DATAC3 block, and four fit a DATAC1 block, with a
rate item beside them. Small frames share a block: a
RECORD\_ACK and a LINK\_PROBE travel together in one DATAC3 burst.

## 4. Which mode carries what

1. Discovery frames, session control, RECORD\_ACK, LINK\_PROBE, RESUME, QSY frames and all link
   control items use mode 0 (11.2).
2. RECORD\_SINGLE, RECORD\_FRAGMENT and DATAGRAM frames use mode 0, or mode 1 once the receiver has
   asked for it (section 6) and if the channel profile permits it. Frames of several sessions share
   a mode 1 block only if all of those sessions send in mode 1.
3. In mode 1, frames that would fit one DATAC3 block still go in mode 0: the burst is shorter and
   more robust.

## 5. Half-duplex timing

| Item | Value |
| --- | --- |
| PTT on latency allowance | 50 ms (*provisional*, T7.10) |
| PTT off latency allowance | 20 ms (*provisional*, T7.10) |
| Turnaround guard | 300 ms (*provisional*, T7.10) |
| Decoding | A block is delivered within 200 ms after its burst ends; mostly 50 to 70 ms, at most 101 ms, measured without a sound device |
| Response after POLL | Within 1 s of reception, after the guard |
| Airtime in the QSY transition delay (12.3) | A robust burst with PTT on, 3.5 s |
| Initial record ACK timeout | 10 s, then adapted from measured round trips as in A.4 (*provisional*, T7.7) |

Timing events are the end of the burst's audio for transmission and the delivery of its block for
reception. The adapter declares their uncertainty (3.6) from measurement (T7.4, T7.8). An adapter
that has not declared it does not offer QSY.

## 6. Rate control

Each direction of a session has its own mode, and the station that receives it decides which. It
says so with rate items in the mode 0 blocks it sends the peer anyway, such as its acknowledgements.
A change of mode therefore takes no burst of its own. All numbers here are *provisional* (T7.7).

- **A rate item belongs to the session it names,** and is sent only in a block that also carries a
  frame of that session. A station ignores an item without such a frame of one of its open sessions.
- **Upshift.** The receiver asks for mode 1 when it has received at least 4 mode 0 blocks with record or
  datagram frames since the last change, and the signal-to-noise ratio of the last 4 averages 2.5 dB
  or more. It asks only for a mode that the channel profile permits.
- **Downshift.** The receiver asks for mode 0 after 2 mode 1 blocks in a row that did not decode. A block
  lost while a second burst was being received does not count: that is a collision, and a slower
  mode would be exposed to more of them.
- **RATE\_REQUEST** carries a transaction ID, one more than the last, and is repeated with the same ID in up
  to 3 blocks. If the mode is still not seen, the receiver gives up and needs twice as many blocks
  before it asks for mode 1 again.
- **Activation.** The sender uses the requested mode from its next data block on. A request with an ID it
  has seen, or an older one, moves nothing.
- **RATE\_CONFIRM.** The receiver treats mode 1 as active when it has decoded a block in it, and says so in
  its next 3 blocks to the peer. Mode 0 needs no confirmation.
- **The sender goes back to mode 0 by itself** after 3 mode 1 blocks without a RATE\_CONFIRM, or, once it is
  confirmed, after 3 mode 1 blocks with a POLL and no block from the peer in between. This covers
  a request for mode 0 that does not arrive.
- **Hysteresis.** Each time the sender went back because of lost blocks, the receiver needs twice as many
  mode 0 blocks before it asks again, up to 16. After 8 mode 1 blocks in a row it needs 4 again.
- After link loss or recovery both directions start from mode 0, and transaction IDs go on. The same
  holds for a session when the channel profile no longer permits its mode.
- Frames not yet sent when the mode changes are packed into blocks again. Their bytes never change.

A receiver listens in both modes at all times, so mode 0 stays usable throughout.

The ratios here and in section 7 are the modem's own estimate in 3 kHz. It reads low, the more so the
stronger the signal: on the bench without fading, a true 3, 8 and 15 dB reads as about 1, 5 and 8 dB
in mode 0 (decision 0113).

## 7. Metrics

The adapter reports the signal-to-noise ratio of each received block, converted to 2500 Hz as 11.6
asks (0.8 dB above the figure in 3 kHz), decode successes, the mode and its bandwidth, and
goodput. A burst that was sensed and not decoded counts as a failure when the adapter can tell
that it was one of this profile's.

Quality classes (*provisional* and not reported yet, T7.7), by the ratio in 3 kHz: Good at or above 5 dB, Fair 1 to 5 dB,
Poor -1 to 1 dB, Very poor below -1 dB, Lost after link loss.

## 8. Test data

`vectors/pyrsos-datac-vectors.json` holds valid and invalid blocks, made by a generator that does
not use the reference implementation. `python -m tests.datac_bench` measures both modes on the
audio channel of decision 0111.
