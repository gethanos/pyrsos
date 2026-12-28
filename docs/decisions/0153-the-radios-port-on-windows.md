<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0153 The radio's port on Windows

- Task: T7.22, part of Windows on real radios (decision 0095)
- Status: accepted; not checked on a radio yet
- Wire impact: none

## Context

The gateway owns the radio's serial port and gives `rigctld` a pseudo-terminal in its place (decision 0087). Windows has no
pseudo-terminals for serial ports, no `HUPCL`, and no signal that ends a process with its parent.

## Decisions

1. **The gateway owns the port on Windows too.** Windows opens a serial port for one program only, so no other can open it meanwhile;
   one that another program holds is refused.
2. **Opening.** The first action lowers RTS and DTR. The port is then set up so that its driver holds them low, and they are read back:
   a port on which they read high is closed again and refused. A model with hardware handshake holds RTS high, as on Linux.
3. **`rigctld` reaches the radio over TCP,** on an address of the same computer that no other computer can reach. Hamlib takes such an
   address in place of a serial port. The relay goes on when `rigctld` is started again.
4. **PTT on RTS or DTR is keyed on the real port, and read from its driver,** as on Linux. PTT by CAT goes through `rigctld`. The
   transmit controller and the readback of 0088 are the same code.
5. **The port is found by what the station file has:** its instance ID (0152), and if that is gone, its name, when exactly one port has
   it (Guide 4.1). A port written by hand as `COM5` is taken as it is.
6. **Closing lowers both lines first.** When the gateway ends without warning, Windows closes the port, and the lines are then the
   driver's.
7. **`rigctld` ends with the gateway,** however that ends: it is in a job object that Windows ends with it. It has no console, so Ctrl-C
   goes to the gateway alone.
8. **A lost port** is noticed by its reads, its writes, or the driver's own answer when it is asked twice a second, and turns the radio
   unhealthy as on Linux.

## Evidence

With Windows' Python and Hamlib 4.7.1's `rigctld.exe` under Wine: an emulated TS-480 behind a serial port was read, keyed and released
by CAT, with the readback of 0088, and set to another rate with the port open. An emulated G90 did the same over the relay alone. The
relay also runs with Linux's `rigctld` in the tests. CI runs the port's reads and writes, its loss, and the end of a child process on
Windows, with a pipe in place of a port.

## Limits

- **Not tried with a real serial port or radio on Windows.** What the driver does with RTS and DTR when the port opens, when the gateway
  is killed and when the cable is pulled is not known. Until it is measured, a station on Windows is not to be used with a radio.
- Hamlib before 4.6 speaks UDP to a radio of the Icom family at such an address, the G90 among them, and does not reach it this way.
- No sound yet: a station on Windows has no modem on a radio.

*Added since: a G90 was tried on Windows 10 (docs/radios/xiegu-g90.md). Its CH340 driver kept RTS and DTR low when the port was opened
and closed, and gave them back when read. With PTT by RTS the radio returned to receive at once when the gateway's process was killed,
and when the USB cable was pulled. Other radios and other drivers are not tried.*
