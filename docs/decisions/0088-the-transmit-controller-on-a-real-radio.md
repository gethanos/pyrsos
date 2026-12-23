<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0088 The transmit controller on a real radio

- Task: T5.8 (stage 2a)
- Status: accepted
- Wire impact: none

## Context

The transmit controller existed only over a simulated radio (0022), whose commands take no time
and whose PTT state is always known. A real radio is reached through `rigctld` and the gateway's
own port (0087): its commands take time, can hang or fail, and its PTT state is read back through
Hamlib.

Hamlib's real `rigctld` (4.5.5) against the emulated Kenwood TS-480, the radio made to ignore the
unkey command:

1. **Hamlib's general cache answers the readback.** For about 500 ms after the unkey, `get_ptt`
   said released while the radio still transmitted; the radio was not asked.
2. **Switching that cache off is not enough.** With `set_cache 0` the general cache was bypassed
   (Hamlib's debug output: "cache miss"), but the Kenwood backend answered from its own
   transaction cache ("cache hit") and still said released for about 100 ms.
3. **The stale answer goes both ways.** After the radio had really released, the backend's cache
   still said keyed for a while.

So a single readback soon after an unkey can say released while the radio transmits, or keyed
after it has released.

## Decisions

1. **One controller.** The simulated controller becomes the controller (`TxController`), the same
   over a simulated radio and a real one; only the radio's PTT under it changes (`Ptt`: key,
   unkey, a direct release started at once, and a readback). The radio's commands and readback
   are async. The simulated radio never waits, so the simulator still runs the controller
   exactly. Start-up releases and verifies PTT through the same interface.
2. **A radio that takes time.** The controller's lifecycle is written down in its module: a
   grant's phases (ready, keying, keyed, unkeying, verifying, ended), the radio operations in
   flight (every key, unkey and readback, counted until it returns, whatever grant it was for),
   and one fault path. The watchdog is armed before the radio is keyed, so a key command
   that hangs is still cut at the limit. A grant stays active until PTT reads back released, so
   nothing else keys meanwhile. A key command that fails, or one that finishes after its grant
   ended, counts as a fault: PTT released by the direct path, transmission inhibited until
   recovery reads it back released. A readback that fails or times out also inhibits. While a
   key command is still out, no other grant is given and recovery is refused, even after the
   watchdog's unkey has read back released, because the command may yet key the radio. A key,
   unkey or readback that is cancelled, at a shutdown for example, counts as a fault in the same
   way, so no grant stays active with nothing left to end it; a `rigctld` command cancelled while
   its answer is due closes the connection, as a timeout does, because that answer would be read
   as the next command's. Recovery
   is also refused while a transmission or another readback is still in progress, so two
   readbacks never run at once and the first one's result decides first. A fault that arrives
   while recovery's readback runs keeps the inhibit, whatever that readback then says, because
   it began before the fault.
3. **Keying a real radio.** PTT on RTS or DTR is keyed on the gateway's port; PTT by CAT through
   `rigctld`. The direct release is the line going low, at once, or for PTT by CAT the unkey
   command started at once. A command that times out or is cancelled closes its connection to
   `rigctld`, so the unkey, the direct release and the readback open a new connection to the
   same `rigctld` when theirs is closed; keying never does, so a closed connection never leads to
   a transmission. If `rigctld` itself does not answer, the release by CAT fails and is recorded,
   and the radio's time-out timer is what remains. VOX is refused: the gateway can neither key
   nor verify it.
4. **The readback.** Hamlib's general cache is switched off when the radio is opened. After an
   unkey, PTT is not read during a settling period of one second: a read then could give a stale
   keyed state and raise a false fault. It is then read every 250 ms across a confirmation window
   of half a second, three reads, and counts as released only when every one says so; a stale
   released state somewhat longer than the settling period is still caught. With PTT on a line,
   the line, which the gateway drives and reads itself, must read low at each read as well. This
   is a verification policy, not a bound on every backend's cache: it catches stale answers
   within the interval it reads, and the settling period is longer than every cache seen, but a
   backend whose cache outlasts the window could still mislead it. Validation scope:
   - the Kenwood TS-480 emulator with Hamlib 4.5.5: automated, in CI;
   - the Xiegu G90 with Hamlib 4.6.2: the hardware test (stage 2b);
   - other radios and Hamlib backends: not verified, and not claimed by this evidence.
5. **The cost.** Every readback, after a transmission, at start-up and at recovery, takes about
   a second and a half, and the radio is not keyed again before it ends. Passing CI shows the
   controller's rules; it does not show that a real radio's PTT behaves safely, which only the
   hardware tests do.
6. **A dead gateway.** With PTT on a line the line drops when the gateway dies, because the
   gateway holds the port with `HUPCL` set (0087). With PTT by CAT nothing in software can unkey
   the radio once the gateway is gone; the radio's own time-out timer and a service manager that
   restarts the gateway, whose start-up releases and verifies PTT, are the remaining release
   paths. The hardware test kills the gateway while keyed with each method.
7. **Level calibration moves to M7.** Calibrating the transmit audio needs transmit audio, and
   only a modem gives it; a test tone made for the purpose would calibrate a path the station
   never uses. The PTT test of T5.8 checks keying and release only.
8. **The gateway process belongs to T5.8.** No gateway process for a real station exists yet:
   start-up and the connection manager are built and tested, but only the demo runs a gateway.
   T5.8's hardware test kills the gateway while keyed and asks it to tune through the API, so the
   process is part of T5.8 (stage 2b). There the connection manager shares the gateway's one
   `rigctld` connection, whose commands run one at a time, and does not read PTT while a grant or
   a readback is in progress.
9. **Evidence.** The controller's rules over the simulated radio, unchanged; a key command that
   hangs past the watchdog and then keys the radio, released and inhibited; a key command that
   fails; a readback that fails; no grant while a readback runs, nor while a key command cut by
   the watchdog is still out; recovery refused while either runs; a fault during recovery's
   readback keeping the inhibit; a cancelled key, unkey and readback; a cancelled `rigctld`
   command; the event-loop scheduler. Against a stand-in for `rigctld` with the real client: a
   key by CAT cancelled while out, then the direct release reaching `rigctld` on a new
   connection, alone and through the controller; unkey and readback reconnecting while keying
   does not; a release with `rigctld` gone, recorded. Hamlib's real `rigctld` against the
   emulated radio: its cache off; CAT and line PTT keyed, released and read back;
   a radio that stays keyed found despite the caches, and a released one found released; a line
   that stays high; a radio that transmits with its line low; the controller ending a
   transmission at its airtime and inhibiting a radio that stays keyed until it reads back
   released; a keyed read anywhere in the confirmation window. With no settling period and no
   window the tests of a stuck radio, a stuck line and the controller's stuck case fail.

*Changed in 0119: every early end of a transmission releases PTT by the direct path at once, stops the modem, and reads PTT back.*
