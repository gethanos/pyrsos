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
