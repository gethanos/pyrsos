<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0152 Finding devices on Windows

- Task: T7.21, part of Windows on real radios (decision 0095)
- Status: accepted
- Wire impact: none

## Context

Setup offers the radio's serial port and sound card by itself, so that the operator only picks the radio. This worked on Linux
(decision 0084). On Windows nothing was listed.

## Decisions

1. **Windows' own list of devices is read,** through its configuration manager. It needs no administrator and no other package.
2. **A serial port is known by its instance ID,** such as `USB\VID_10C4&PID_EA60\IC-7300_02038316`. It holds the USB vendor and product
   and the serial number. `COM5` is shown to the operator and never saved: Windows can give another number.
3. **A port without a serial number is known by the USB port it is in.** Windows makes such a number itself. The same cable in another
   USB port is another device, for Windows and for Pyrsos.
4. **A sound card is known by its position in the USB tree,** as on Linux: `usb-1400-3.1` is port 1 of the hub on port 3 of a USB
   controller. Windows lists what a card plays and what it captures apart; here they are one card.
5. **Only USB devices are listed,** as on Linux. Ports and sound cards over Bluetooth are left out, though the computer's Bluetooth
   adapter is on USB.
6. **Pairing and the suggested models are the same code** as on Linux.
7. **No radio is opened on Windows yet.** The gateway refuses the port and says so.
   *Changed in 0153: it opens one.*

## Evidence

Device trees written as Windows lists them: a radio with a hub inside, a radio that is one device, an interface with a serial port and
a sound card without serial numbers, two of them, an FTDI cable, a card that only plays, a device without a position, a printer, a
port on the mainboard, and Bluetooth. CI also reads the devices of a real Windows, which has no radio.

## Limits

- Not tried on a Windows computer with a radio.
