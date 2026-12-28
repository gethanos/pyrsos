<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0087 The gateway owns the radio's serial port

- Task: T5.8 (stage 1)
- Status: accepted
- Wire impact: none

## Context

Until now `rigctld` opened the radio's serial port itself (0085). On the station of 0086, a Xiegu
G90 whose CAT cable keys the radio on RTS, measured with Hamlib 4.6.2:

1. **Hamlib's opening keys the radio.** A trace showed one opening and RTS cleared 54.5 ms after
   it; the G90 transmitted for about a second. Hamlib's `serial_open` pauses 50 ms and flushes
   the port before `port_open` applies `rts_state` and `dtr_state` (4.6.2 and the development
   branch). A port opened directly with RTS set low at once left at most a relay click.
2. **Holding the port first is no fix.** With the port held open and RTS low, starting `rigctld`
   still lit the transmit indicator in 2 of 5 or 6 runs.
3. **Hamlib turns off the drop on close.** Its `serial_setup` clears `HUPCL` ("close doesn't
   change modem signals"), in 4.6.2 and the development branch. With `rigctld` keying on RTS and
   killed with SIGKILL, the G90 stayed keyed, and keyed again after its own power cycle, until a
   program set RTS low.
4. **The drop works when the owner keeps it.** A process holding the port with `HUPCL` set, RTS
   high, killed with SIGKILL: the G90 unkeyed at once.

So the fail-safe PTT line (Guide 4, release path 3) and a quiet opening are possible on this
hardware, but not while `rigctld` owns the port.

## Decisions

1. **The gateway owns the radio's physical serial port**; it is the only process that opens it.
   `rigctld` opens a pseudo-terminal instead, and a relay in the gateway passes the bytes
   between the two. Every CAT protocol stays in Hamlib.
2. **Opening.** The gateway lowers RTS and DTR as its first action on the open port, then sets it
   raw at the station's speed with `HUPCL`, and RTS/CTS flow control for a model with hardware
   handshake. `HUPCL` is read back; a port that does not keep it is refused.
3. **The relay** holds the pseudo-terminal's far end open itself, so `rigctld` can be stopped and
   started again without the terminal closing. A port that fails or disappears ends the relay
   and is reported once.
4. **rigctld sets no lines** (it does not start on a pseudo-terminal with them) and is told PTT
   by CAT (`-P RIG`) for every PTT method except VOX: the backend then reads the radio's own
   transmit state for the readback, while with `-P NONE` Hamlib answers only from its cache.
   PTT on RTS or DTR is keyed by the gateway on the real port, never by Hamlib.
5. **Commands wait up to ten seconds** for rigctld's answer; connecting, one. Hamlib's backends
   wait about a second per try with three retries, and a one-second limit cut off slow radios.
6. **Linux only**, like discovery (0084). Windows needs another route, later.
   *Changed in 0153: Windows has one.*
7. **For the rest of T5.8.** Hamlib keeps the PTT state in a cache, so the controller's readback
   after unkeying must not be answered from it. A lost port turns the radio unhealthy, and the
   port is opened again only to recover. The hardware-in-the-loop tests of the killed process and
   the pulled cable, separate cases, run on the new path. With PTT by CAT a dead gateway still
   leaves the radio keyed; for such stations the radio's own time-out timer stays the last
   release path.
8. **Evidence.** The opening order, `HUPCL` and the settings on a pseudo-terminal pair standing in
   for the port; bytes both ways and a rigctld restart through the relay; a port that disappears;
   Hamlib's real rigctld against an emulated Kenwood TS-480 through the gateway's port, with CAT
   PTT and its readback, line PTT read back from the radio and never keyed by Hamlib, and the
   connection test failing when the PTT line reads high; a slow answer waited for. The real line
   control and the measurements above are checked on the station.

*Changed in 0088: switching off Hamlib's cache (point 7) is not enough, because some backends keep their own; PTT is read back after a settling period, across a confirmation window.*

*Added since: point 1 is enforced. Before opening, the gateway refuses a port another process
already holds, and names it from `/proc`; that check names a holder where it can, and is not
what keeps others out. Right after lowering RTS and DTR it takes the port for exclusive use
(`TIOCEXCL`), so a later open by another program fails, and a port that cannot be taken is
refused. A process that opened the port between the first look and `TIOCEXCL` keeps its
descriptor, so the gateway looks again once no other can come, and refuses the port then. It gives exclusive use up when it closes the port, also after a failed opening, so
recovery and setup's tests open it again as before. A process run as root is not stopped by it.
`rigctld`, the relay and the transmit controller are unchanged. Checked on the Xiegu G90 station
of 0086 on 2026-12-16: with another process holding the port, the gateway refused to start and
named it; without it, the station started; while the station ran, a second opening by the same
user failed with "Device or resource busy"; after the gateway stopped, the port opened again.*
