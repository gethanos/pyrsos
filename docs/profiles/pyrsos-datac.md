<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Link profile 0x0001 v1: Pyrsos-DATAC

Status: registered (decision 0142). Signals of a real radio were decoded near its antenna; it is not field-tested. Until
field testing is complete, its use on the air
is for testing, at the operator's responsibility. Section numbers without a document name
refer to the Pyrsos Protocol Specification v1.0. Items marked *provisional* are first values, set again
from measurement in the field tests (15.2, M8).

Version 1 is settled with the field tests. Until then a release may change what goes over the air: the waveforms, the
blocks, which modes a station listens for and which mode carries what. The version stays 1 meanwhile, so two stations need
the same release of the software, unless the release notes say that nothing of this has changed. After that, such a change
takes a new version.

## 1. Parameters

| Parameter | Value |
| --- | --- |
| Profile ID, version | `0x0001`, 1 (interoperable range) |
| Waveform | DATAC3, DATAC1 and DATAC4, raw data modes of codec2; C54 and C30, shorter bursts on the carriers of DATAC3; N30, a shorter burst on those of DATAC4; all with codec2's default clipping and transmit filter |
| MTU | 124 bytes |
| Maximum discovery frame | 124 bytes |
| Blocks per burst | 1 |
| Maximum burst duration | 5.39 s |
| Maximum transmission | 16.2 s: a frame in three parts (section 3) |
| Anti-replay window | 64 |
| Link ARQ | None (record ARQ only) |
| Soft combining | Not supported |

The waveforms are defined by the published source of codec2 1.3.0 and the settings of C54, C30 and N30 in decision 0135,
point 7. Their implementation is the library of `native/modem`, with its source, under codec2's licence, LGPL-2.1. The stored waveforms of
`tests/unit/adapters/datac_waveform.json` pin them (decision 0111).

## 2. Modes

| Mode | Name | Modulation and code | Payload | Net rate | Burst | Occupied audio | Use |
| --: | --- | --- | --: | --: | --: | --- | --- |
| 0 | DATAC3 | OFDM, 9 carriers, QPSK, LDPC (2048,1024) | 126 bytes | 296 bit/s | 3.41 s | 1100 to 1900 Hz | Robust mode: discovery, session control, acknowledgements, recovery, QSY, link control; every session starts here |
| 1 | DATAC1 | OFDM, 27 carriers, QPSK, LDPC (8192,4096) | 510 bytes | 927 bit/s | 4.40 s | 650 to 2350 Hz | Record and datagram frames |
| 2 | DATAC4 | OFDM, 4 carriers, QPSK, LDPC (1472,448) | 54 bytes | 80 bit/s | 5.39 s | 1300 to 1650 Hz | Everything on a narrow channel |
| 3 | N30 | As mode 2, 25 data frames in a burst, LDPC (768,256) | 30 bytes | 81 bit/s | 2.97 s | 1300 to 1650 Hz | In place of mode 2, for what fits |
| 4 | C54 | As mode 0, 21 data frames in a burst | 54 bytes | 171 bit/s | 2.53 s | 1100 to 1900 Hz | In place of mode 0, for what fits |
| 5 | C30 | As mode 0, 11 data frames in a burst, LDPC (768,256) | 30 bytes | 168 bit/s | 1.43 s | 1100 to 1900 Hz | In place of mode 0, for what fits |

- The net rate counts the block's payload over the whole burst.
- The audio is sent on upper sideband, so occupied audio is also the occupied bandwidth above the
  dial frequency. It is the band to plan with: it holds 99% of the power, measured on the waveform
  before a radio as 1140 to 1860 Hz for DATAC3, 660 to 2340 Hz for DATAC1 and 1319 to 1618 Hz for DATAC4, and
  rounded outward to 50 Hz. The modes' nominal bandwidths are 500, 1700 and 250 Hz.
- **Modes 4 and 5 stand for the robust mode,** as 11.2 permits: they are at least as reliable. On the bench,
  over two paths 2 ms apart with a spread of 0.7 Hz, 300 bursts for each figure and
  without the filter and limiter of decision 0138, 36, 54 and 53% of the bursts of modes 0, 4 and 5 arrive at -2 dB, 73, 79 and 75% at 0 dB and 92, 92 and 93% at 2 dB. A sender uses the
  shortest of the three whose block holds what it sends.
- A channel profile that permits less than 1700 Hz permits modes 0, 4 and 5 only.
- **On a narrow channel modes 2 and 3 take the place of all the others.** A channel is narrow when its channel profile permits
  less than the 800 Hz of mode 0, or when the operator keeps the station to a narrow signal. Mode 2 is then
  the robust mode, and mode 3 stands for it where it holds what is sent. There is no faster mode there.
- A receiver accepts a frequency difference of up to 50 Hz between the two stations.
- A station uses only modes 0, 4 and 5 before a session exists, or modes 2 and 3 on a narrow channel.
- **A receiver listens for all six modes at all times,** whatever its own channel. So two stations hear each other
  when only one of them keeps to a narrow signal, and each answers in the modes of its own channel.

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
| `0x7D` | The first part of a frame, 52 bytes. Mode 2 only |
| `0x7E` | A middle part, 52 bytes. Mode 2 only |
| `0x7F` | The last part. Mode 2 only: its length (1), 0 to 51, then its bytes |

The padding is absent when the items fill the block. A sender puts at least one item in a block.

| Code | Link control item | Body |
| --- | --- | --- |
| `0x81` | RATE\_REQUEST | Session ID (4), transaction ID (1), current mode (1), requested mode (1) |
| `0x82` | RATE\_CONFIRM | The same |

Multi-byte fields are big-endian. A receiver skips a link control item with a code it does not
know. It discards the whole block if the format byte differs, an item is cut off by the end of
the block, a length is invalid, a rate item's body is not 7 bytes or names another mode than 0 or 1, a
padding byte is not zero, or there is no item. Each Pyrsos frame keeps its own CRC and is checked as in
5.4.

**Parts.** On a narrow channel a frame of 53 to 124 bytes is longer than a block. The sender cuts it into two parts, or three
from 104 bytes on, each in a DATAC4 block of its own, and sends the bursts one after another in one transmission, without a
pause. A part has its block for itself. A receiver joins a part to the one before it only if its burst ended 5.39 s after
that one's, within 0.4 s, and passes on the frame with its last part. If a burst is lost, the frame is lost. The frame's own
CRC (5.4) finds parts of two frames that were joined. A part in another mode than 2 makes its block invalid.

One 124-byte frame fits a DATAC3 block, and four fit a DATAC1 block, with a
rate item beside them. The longest frame is 52 bytes in a C54 or DATAC4 block and 28 bytes in a C30 or N30 block. Small frames
share a block: a RECORD\_ACK and a LINK\_PROBE travel together in one burst.

## 4. Which mode carries what

1. Discovery frames, session control, RECORD\_ACK, LINK\_PROBE, RESUME, QSY frames and all link
   control items use mode 0, 4 or 5 (11.2).
2. RECORD\_SINGLE, RECORD\_FRAGMENT and DATAGRAM frames use mode 0, or mode 1 once the receiver has
   asked for it (section 6) and if the channel profile permits it. Frames of several sessions share
   a mode 1 block only if all of those sessions send in mode 1.
3. In mode 1, frames that would fit one DATAC3 block still go in mode 0: the burst is shorter and
   more robust.
4. A burst in mode 0 goes in mode 5 or 4 instead when its frames, and the rate items sent with them, fit
   that block: in the shorter of those they fit. Rate items that are due are counted first, so a short
   frame with one may take the longer burst.

5. On a narrow channel every frame goes in mode 3 if its block holds the burst's frames, otherwise in mode 2. New records
   are cut into fragments of 103 bytes there, two parts each. Fragments cut before, on another channel, stay
   as they are.

## 5. Half-duplex timing

| Item | Value |
| --- | --- |
| PTT on latency allowance | 50 ms (*provisional*) |
| PTT off latency allowance | 20 ms (*provisional*) |
| Turnaround guard | 300 ms (*provisional*) |
| Decoding | A block is delivered within 200 ms after its burst ends; mostly 70 to 115 ms, at most 119 ms in 144 bursts, measured without a sound device |
| Response after POLL | Within 1 s of reception, after the guard |
| Airtime in the QSY transition delay (12.3) | The longest robust burst with PTT on, 3.5 s; on a narrow channel 5.4 s |
| Initial record ACK timeout | 10 s, then adapted from measured round trips as in A.4 (decision 0123) |

Timing events are the end of the burst's audio for transmission and the delivery of its block for
reception. The adapter declares their uncertainty (3.6) from measurement (T7.4, T7.8). An adapter
that has not declared it does not offer QSY.

## 6. Rate control

Each direction of a session has its own mode, and the station that receives it decides which. It
says so with rate items in the mode 0 blocks it sends the peer anyway, such as its acknowledgements.
A change of mode therefore takes no burst of its own. The numbers are first values, checked with many stations in simulation (decision 0123).
The ladder is modes 0 and 1. In this section a block in mode 4 or 5 counts as one in mode 0. On a narrow channel there is no choice of a mode and nothing of this is sent.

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

A receiver listens in every mode at all times, so mode 0 stays usable throughout.

The ratios here and in section 7 are the modem's own estimate in 3 kHz. It reads low, the more so the
stronger the signal: on the bench without fading, a true 3, 8 and 15 dB reads as about 1, 5 and 8 dB
in mode 0 (decision 0113).

## 7. Metrics

The adapter reports the signal-to-noise ratio of each received block, converted to 2500 Hz as 11.6
asks (0.8 dB above the figure in 3 kHz), decode successes, the mode and its bandwidth, and
goodput. A burst that was sensed and not decoded counts as a failure when the adapter can tell
that it was one of this profile's.

No quality class is reported: it would be one for the whole station, while each session has a link of its own
(decision 0123).

## 8. Test data

`vectors/pyrsos-datac-vectors.json` holds valid and invalid blocks, and the bursts of frames in parts with what a
receiver makes of them: the frame, or nothing. It is made by a generator that does not use the reference implementation.
`python -m tests.datac_bench` measures the modes on the audio channel of decision 0111.

What an implementation has to stand is in these tests of the reference implementation:

| Failure | Test |
| --- | --- |
| A block that is damaged, cut off, or names what the profile does not have | The invalid blocks of the vectors |
| A burst lost, late or doubled among the parts of a frame | The `parts` of the vectors |
| The first bursts in the faster mode lost, a channel that no longer permits it, and going back (K04 of 14.4) | `tests/sim/test_datac_stations.py`, `tests/unit/adapters/test_datac_rate.py` |
| Lost bursts, a link lost for six minutes and restarts, over fading paths (K05 of 14.4) | `tests/conformance/test_conformance_adapter_swap.py` |
| Bursts of several stations at once, and stations of which only one keeps to a narrow signal | `tests/sim/test_datac_narrow.py`, `tests/sim/test_datac_adapter.py` |

## 9. Registration

Where each item of the checklist in 11.8 is defined:

| Item | Where |
| --- | --- |
| ID and version; MTU; discovery maximum; link ARQ; soft combining | Section 1 |
| Waveform reference and licence | Section 1 |
| Robust mode; modes; occupied bandwidth above the dial | Section 2 |
| Framing, padding and segmentation | Section 3 |
| Ladder and rate control | Sections 2 and 6 |
| Half-duplex timing; timing quality | Section 5 |
| Metrics | Section 7 |
| Golden vectors and failure tests | Section 8 |
