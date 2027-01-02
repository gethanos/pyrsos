<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0182 The radio's port on macOS, and a warning before it transmits

- Task: T7.39, the first part of a station on macOS
- Status: accepted; not checked with a radio
- Wire impact: none

## Context

On macOS only the demo ran. A station there is for Macs with Apple chips. The project has no Mac with a radio, so what a radio's driver
does there is not known, and the operator has to know that before his radio transmits.

## Decisions

1. **The gateway owns the port as on Linux,** with the same code: it lowers RTS and DTR first, takes the port for itself, sets `HUPCL`
   and reads it back, and gives `rigctld` a pseudo-terminal (0087). PTT, its readback and the transmit controller are the same.
2. **The ports are read from the system's registry of devices,** through `ioreg`, which every Mac has. Only USB ports are listed.
3. **A port is known by its name in `/dev`,** such as `/dev/cu.usbserial-A10KZP45`. macOS and the drivers make the name from the serial
   number of the device or, without one, from the USB port it is in. Pairing and the suggested models are the same code as on
   Linux (0084).
4. **A port in use is refused with the name of the program that has it,** which the system's own library tells. One of another user may
   not be seen; exclusive use keeps later openings out.
5. **`rigctld` ends with the gateway.** macOS has no signal for it, so a shell starts `rigctld` and holds a pipe from the gateway. When
   the gateway ends, however it does, the pipe closes and the shell ends `rigctld`. When the gateway stops `rigctld`, it ends whatever is
   left of the two.
6. **Hamlib comes from Homebrew** for now: `brew install hamlib`.
   *Changed in 0184: the app has Hamlib in it.*
7. **On macOS the operator is asked once before anything is transmitted.** The page says that no radio was tested there, that a fault
   could leave the radio transmitting, and what to do about it. Until an operator allows it, the transmit controller refuses every
   request, his own calls and tunes too. The answer is kept in the station's store. No other system asks.
8. **Setup on macOS asks for an antenna or a dummy load before it opens any port,** also one that belongs to the radio itself, since any
   of them may key the radio for a moment.
9. **Before the page opens to the network, the gateway looks whether another program has its TCP port on the computer alone.** macOS would
   let both listen, and the page opened on this computer would be the other program's.
10. Decision 0095, point 6, no longer holds.

## Evidence

Device trees written as `ioreg` lists them: a radio with a hub inside, a device with two ports, a cable without a serial number, a
keyboard. CI runs the gateway's tests on macOS, with Hamlib's `rigctld` and an emulated radio on a pseudo-terminal, and asks that system
for its devices and for the holder of a terminal. The source of Apple's `IOSerialFamily` says that a serial port held with `TIOCEXCL`
refuses every opening but root's, and that closing one with `HUPCL` switches its lines off; a pseudo-terminal does neither, so CI does not
show it. The shell that ends `rigctld` is tested on Linux too.

## Limits

- **Not tried with a real serial port or radio on macOS.** What a driver does with RTS and DTR when the port opens, when the gateway is
  killed and when the cable is pulled is not known.
- With PTT by CAT a gateway that is killed leaves the radio transmitting, as on the other systems.
- A cable without a serial number gets another name in another USB port, and is then set up again.
- The modem library and the sound are decision 0183.
- The page opens to other devices only on Linux and Windows.
  *Changed in 0184: on macOS too.*
