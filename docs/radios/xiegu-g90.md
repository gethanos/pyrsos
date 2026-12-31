<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Xiegu G90

Profile `xiegu-g90`, Hamlib model 3088.

## SV1TEU, 2026-12-08 and 2026-12-09

- Station: Raspberry Pi running Linux, Hamlib 4.6.2; the radio's CAT cable through a CH340 USB
  serial bridge (USB 1a86:7523) behind a USB hub; the cable keys the transmitter on RTS.
- Power set to 1 W, into a dummy load. The radio tunes at about 5 W, whatever the power setting.
- Pyrsos: the gateway as merged for T5.8 stages 2b and 2c (decisions 0089 and 0090).

| Step | PTT by RTS | PTT by CAT |
|---|---|---|
| PTT test, 2 s | Transmitted, returned to receive, read back released | Transmitted, returned to receive, read back released |
| Process killed (SIGKILL) while keyed | Returned to receive at once | Stayed in transmit until the radio was switched off, about 5 s later |
| USB device de-authorized while keyed | Returned to receive at once; the test reported PTT not verified released | Not tested |
| Cable pulled while keyed | Returned to receive at once | Not tested |
| Gateway through a USB loss | Transmission inhibited while the radio did not answer, allowed again only after PTT read back released | Not tested |

- The G90 has no transmit time-out timer. With PTT by CAT, a gateway that dies while the radio
  transmits leaves it transmitting until it is switched off.
- Opening the serial port makes the transmit relay click once; no transmission was seen.
- Built-in tuner: Hamlib starts it with the VFO operation `TUNE` and offers nothing to stop it;
  a tune lasts about 1.5 s into the dummy load and PTT reads keyed during it. The radio answers
  the frequency command with a refusal (Hamlib error -9, or -5 after its retries) and takes the
  frequency all the same; the gateway goes by the dial read back. A tune outside the station
  file's bands was refused; a gateway killed during a tune left the radio to finish it; a tune
  past the key-down limit was reported and transmission allowed again once PTT read back
  released (decision 0090, point 10).
- With the tuner switched off, the radio's tune switches it on, as its TUNE key does.
- Not measured: turnaround and duty cycle (they need a modem), other operating modes, an antenna
  with a poor match.

## SV1TEU, 2026-12-16: setup in the browser

- Station as above: Raspberry Pi, Hamlib 4.6.2, the CH340 cable at USB 1-1.3.4 behind the hub
  at 1-1.3; a C-Media USB sound card at 1-1.3.1 on the same hub. Pyrsos: `main` at 78750ff,
  started with `tools/try.sh station`, set up through an SSH tunnel.
- The radio was found as a USB serial adapter; the CH340 does not name the radio, so the model
  was chosen under "Which radio?" as Xiegu G90. Advanced was not used.
- The opening statement was asked (the cable is not the radio's own USB). The transmit relay
  clicked once when Set up opened the port; no transmission was seen.
- The gateway found the CAT rate, 19200 bps, and paired the C-Media card as the only sound card
  on the cable's hub. PTT by CAT, the profile's. The station started without a modem; its Status
  read: the radio answers, PTT CAT, tuner none, transmit ready.

## SV1TEU, 2026-12-25: the modem

- Station as above, with a DE-19 interface: one USB cable for its CH340 serial bridge and its C-Media USB sound
  card; the radio in U-D (Hamlib's PKTUSB). An antenna was connected. Pyrsos: `main` at e24d722, and the busy detector of
  a1f9971 for the calls.
- The meter was read by eye and swings: the powers below are within about 1 W.

| Step | Result |
|---|---|
| Setup in the browser, Advanced not used | PTT by CAT, 19200 bps, the card paired; the station started with its modem |
| A band chosen with the radio in CW | The dial went to 14.113 MHz and the radio to U-D |
| Receive level | The gateway turned the card's capture volume from 0 up to 29 percent, where it heard -55 to -59 dB; automatic gain and the playing of the input to the output were switched off |
| Sound in other modes | None: the interface gives sound in U-D and L-D only |
| CPU | 37 to 40 percent of one core of a Raspberry Pi 4, listening |

| During a transmission | PTT | Result |
|---|---|---|
| Stop | CAT | Receive at once, about 1.1 s into the burst; Recover allowed it again |
| A call without an answer | CAT | Five transmissions, by the operator's count |
| Sound card switched off by USB | RTS | Receive; the page named the fault, and the modem came back by itself |
| USB cable pulled, twice | RTS | Receive; both faults in the log within 0.1 s; card and radio back after 7 and 19 s |
| Gateway stopped with Ctrl-C | RTS | Receive, the port closed |
| Gateway killed (SIGKILL) | RTS | Receive at once; no `rigctld` left; PTT read back released at the next start |
| Pause | RTS | The burst ended by itself, and nothing followed until Continue |

- The dial moved by 1 kHz, or another mode set on the radio, paused the station; it went on by itself when the radio was back.
- With the card set to full volume by another program, the gateway set its own level again at the next start.
- SIGKILL with PTT by CAT was not repeated: the G90 then stays in transmit, as above.

The transmit level, with the radio set to 10 W:

| Card volume | Below its loudest | Power | ALC shown |
|---|---|---|---|
| 3 % | 36 dB | 4 W | |
| 5 % | 35 dB | 5 W | |
| 8 % | 34 dB | 6 W | 12 |
| 10 % | 33 dB | 8 W | 14 |
| 15 % | 31 dB | 10 W | 18 |
| 20 % | 30 dB | 10 W | 20 |
| 30 % | 26 dB | 10 W | 30 |
| 40 % | 22 dB | 10 W | 50 |

- Between 10 and 15 percent the radio begins to limit its power. 10 percent was kept.
- Not measured: the spectrum, PTT timing, decoding over the air, the radio's own input level during the test. The
  corrections of decision 0134 followed from this session and have not been tried on the radio.

## SV1TEU, 2026-12-26: short bursts and the narrow signal

- Station as on 2026-12-25, the interface on another USB port; PTT by RTS, the radio in U-D. Pyrsos: `main` at 925f5fb. The times
  are the gateway's, from the key to the release; the powers were read by eye. An
  antenna was connected.
- CPU: 37 to 40 percent of one core of the Raspberry Pi 4, listening with six receivers.

| Step | Keyed for | Result |
|---|---|---|
| A call without an answer on 14.113 MHz, bursts of 54 bytes | 5 times 2.7 to 2.8 s | 3 to 4 W, for moments 5 W; receive after each |
| The same on 10.1295 MHz, the narrow signal | 5 times 5.7 s | 3 to 4 W, for moments 5 W; receive after each |
| Tune, on both frequencies | | As before; the radio's refusal of the frequency command is the known one |
| The longest transmission, 16.2 s on 10.1295 MHz, twice | 16.5 s | Cut by the watchdog; receive at once (decision 0140) |

These with the radio set to 10 W and the card at 3 percent. The check of the transmit level, with the radio set to 20 W, each burst 3 dB louder:

| Below the card's loudest | Power | ALC shown |
|---|---|---|
| 36 dB | 4 W | |
| 33 dB | 7 W | |
| 30 dB | 11 W | |
| 27 dB | 15 W | |
| 24 dB | 17 W | |
| 21 dB | 20 W | 55 |
| 18 dB | 20 W | 70 |

- 4 W at the lowest of these levels with the radio set to 10 W and to 20 W alike: its power setting moves the point where it limits and not
  the power below it.
- The check kept 34 percent, 24 dB below the loudest, where the radio limits already. It was corrected afterwards (decision 0140).
- Not done: Stop during the long transmission, and the bursts of 30 bytes.

## SV1TEU, 2026-12-26, evening: with the corrections of decision 0140

- The same station, the interface on another USB port; PTT by RTS, the radio in U-D and set to 10 W. Pyrsos: `main` at 6e81627, with the
  level check's burst made as long as the longest transmission. The powers were read by eye.

| Step | Result |
|---|---|
| Check of the transmit level on 14.113 MHz | From 4 to 10 W; ended by itself at 10 percent |
| The same on 10.1295 MHz, each burst 16.2 s | From 7 to 12 W; every transmission whole; ended by itself |

- Not done: Stop during the long transmission, and the bursts of 30 bytes.

## SV1TEU, 2026-12-27: received with an SDR

- The G90's calls, in C54 on 14.113 MHz and in DATAC4 on 10.1295 MHz, were decoded with an RTL-SDR V4 near the antenna.

## SV1TEU, 2026-12-28: on Windows

- Windows 10 (build 19045), Hamlib 4.7.1, the DE-19 interface: one USB cable for its CH340 serial bridge (COM3) and its C-Media USB
  sound card, on the same hub inside. The radio in U-D on 14.113 MHz, PTT by RTS. Pyrsos: `main` at be346e3, its port and PTT run by a
  check program and not by the gateway. No sound was played.

| Step | Result |
|---|---|
| The interface found | Serial port and sound card paired |
| Port opened and closed, three times | No transmission; RTS and DTR read low |
| PTT for 2 s, `rigctld` running | Transmitted, returned to receive, read back released |
| Process killed while keyed | Returned to receive at once |
| USB cable pulled while keyed | Returned to receive at once; the loss was noticed. Put back, the port was found again |

- While the radio was keyed by RTS, `rigctld` answered that it was not transmitting. For PTT by RTS the state of the line is what
  confirms the release; the radio's answer by CAT adds nothing to it here.
- Only PTT by RTS was tried.

## SV1TEU, 2026-12-29: a whole station on Windows

- The same computer, interface and radio as on the day before, with an antenna; PTT by RTS. Installed by the one line of TESTING.md and set up
  in the browser. Pyrsos: `main` at 144be9e, then at ffb3cb1 and 4ef40e3, with what was corrected in between (decisions 0156 to 0159). The
  results are the operator's and those of the station's record.

| Step | Result |
|---|---|
| Installation, setup, start | Good; modem ready two seconds after the start. In one start it was not ready for 98 s, for a reason not known (0158) |
| Check of the transmit level | No power, then 12 W and 15 W; ended by itself at 10 percent |
| Calls and beacons on 14.113, 7.116 and 3.606 MHz, 2.7 s each | Whole; receive after each |
| Stop during a transmission, then Recover | Cut after 1.0 s; transmitting allowed again after Recover |
| USB cable pulled during a transmission | Cut after 1.4 s; radio and sound card back 13 s after the cut, by themselves |
| Dial turned away, then "Back to" | Paused, and back on the frequency |
| Window closed during a transmission | Receive at once; the gateway did not finish its end (corrected in 0158, not repeated since) |
| Ctrl+C | Ended in its order |
| Tune on 14.113, 7.116 and 3.606 MHz | 2.6 to 5.6 s. Once the tuner's command was answered with Hamlib's error -5 and PTT read keyed, which blocked transmitting until Recover (0159) |

- The radio answers the frequency command before a tune with Hamlib's error -9 or -5 here too, and takes the frequency.
- Nobody answered a call in this test, so no message was exchanged.

## SV1TEU, 2026-12-29: from the installer on Windows

- The same computer, interface and radio, with an antenna; PTT by RTS. Installed by the Windows installer (decision 0162), built from
  dcbf614, over a station that the one line had set up. The results are the operator's and those of the station's record.

| Step | Result |
|---|---|
| Installation and the Pyrsos icon | The station of before was taken over, with its settings; the page opened in the browser |
| A call, 2.7 s | Whole; receive after it |
| Exit at the flame, during a transmission | Cut after 0.6 s; the radio's port closed 1.6 s after that |
| Started again, and the report | Good |

- In the very first start the gateway was once more than a second behind the sound card, for 5.7 s, and recovered by itself. The cause is not
  known.
- Nobody answered a call in this test, so no message was exchanged. Setup of a new station was not tried with it.

## SV1TEU, 2026-12-30: from the package on a Raspberry Pi

- Raspberry Pi OS, 64-bit, Hamlib 4.6.2, PTT by RTS. The nightly build of 98fe9a7 (version 0.4.0), installed with `apt` over a station that the one
  line had set up, and started from its icon. The results are those of the station's record.

| Step | Result |
|---|---|
| Start | The station file, the frequency and the transmit level of before were taken over |
| The sound card in another USB port than at setup | The page said which card was missing; **Use it** brought the modem back at once |
| Tune, twice on 14.113 MHz | 2.6 s each |
| Stop during a call | Cut after 0.9 s; nothing was sent until Recover |
| A beacon and a call, 2.7 s each | Whole |
| **End Pyrsos** on the page, during a transmission | Cut after 0.3 s; the radio's port closed 1.9 s after that |

- Nobody answered a call in this test, so no message was exchanged.

## SV1TEU, 2026-12-31: before release 0.5.0

- The same Raspberry Pi, interface and radio; PTT by RTS. Commit 3e621ee, started by the one line over the station of before. The results are the operator's and
  those of the station's record.

| Step | Result |
|---|---|
| Start | The station of before was taken over |
| Locator, by the pin in Status, Settings, Station | The right one, and it was in the next beacon |
| Beacons with the locator, 2.7 s each, and one of 5.6 s with the narrow signal on 30 m | Whole |
| Three calls that nobody answered, on 40 m and 20 m, up to all five attempts, 2.7 s each | Whole |
| Tune: eleven times, on 40 m, 20 m and 30 m, once 1.5 s after the last | Each good, 2.5 or 2.6 s |
| Another band chosen and Tune pressed at once, twice | Wrong: the tune was for the band just left. Nothing was sent. After the second, transmitting was blocked for 3 s and allowed again by itself. Corrected since (decision 0130) |
| The check of the transmit level, with the radio set to 20 W | It ended by itself after five bursts of 3.6 s, with the card at 18 percent and about 9 W on the radio |

- The carrier of a tune began 0.4 to 0.5 s after the request, or 1.5 to 1.7 s when the radio took longer to refuse the frequency it was on already. It is no longer
  set where it is there. The corrections were not yet on the radio.
- When an app was added, the gateway was once more than a second behind the sound card and recovered by itself after 1.1 s.
- Nobody answered a call in this test, so no message was exchanged.
