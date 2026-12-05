<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0085 Hamlib, rigctld and the setup wizard

- Task: station setup (Guide 4.1, after the first public release)
- Status: accepted
- Wire impact: none

## Decisions

1. **Hamlib is a system package.** The gateway runs Hamlib's `rigctl` and `rigctld` as separate
   programs and talks to `rigctld` over its network protocol; nothing of Hamlib is kept in the
   repository. On Linux it comes from the distribution (Arch `hamlib`, Debian and Ubuntu
   `libhamlib-utils`, Fedora `hamlib`), which brings new radios with its updates. The Windows
   installer, when it comes, ships Hamlib's own Windows release.
2. **The installed Hamlib is the only source of models.** Every model `rigctl -l` lists can be
   chosen, with or without a Pyrsos profile (0084). Nothing falls back to a list kept in Pyrsos;
   when `rigctl` is missing or fails, the error says so and how to install Hamlib.
3. **The model list is read by shape.** `rigctl -l` prints fixed-width columns that long names
   overflow, and Hamlib 4.5 prints the status before the macro name while 4.6 prints the macro
   name first, in a column narrower than most names, so the two often run together. A line is
   read as: model number, names, backend version, then status and macro name in either order,
   apart or run together. A line of another shape is counted and left out, never guessed at.
4. **A model's serial settings come from Hamlib.** `rigctl -m N -u` gives the rates and whether
   the model uses hardware handshake. Hamlib opens the port at the model's highest rate unless
   told otherwise; that rate is the wizard's default where no profile states one, and the
   checklist then asks the operator to set it on the radio.
5. **Serial lines are held low.** Linux raises RTS and DTR when a port opens; Hamlib drops only
   the PTT line and leaves the others to its `rts_state` and `dtr_state` settings. `rigctld` is
   therefore started with every line that is not the PTT line set off, so an interface that keys
   the radio on RTS does not transmit when the port opens. RTS is left alone where the model
   uses hardware handshake, because there it is flow control and Hamlib refuses to set it, and a
   model without a serial port gets no serial settings. This carries out 0084, point 10, as far
   as software can: Hamlib lowers the lines only after the port is open, so an interface keyed by
   RTS or DTR can still key the radio for a moment each time the port opens (point 11).
6. **rigctld listens on 127.0.0.1 only.** The client uses the extended protocol, in which every
   answer ends with `RPRT n`, and bounds every read by a timeout, because some commands never
   answer; a timeout closes the connection, since later answers would be out of step.
7. **The connection manager** keeps `rigctld` running, reads the PTT state at an interval as a
   check that the radio answers, and after a failure stops `rigctld` and starts it again after a
   pause that doubles up to a limit. It reports each change of health once. Feeding that health
   to the transmit controller and to the `radio.*` events comes with T5.8.
8. **The connection test sends read commands only.** It passes only when the frequency answers
   and the PTT state can be read and reads released. A radio that cannot report its PTT state
   fails the test, because the transmit controller needs that readback to verify PTT off (Guide
   4, release paths 1 and 5). The mode and the radio's own description are shown where given.
   It sends no command that keys the radio or changes a setting, and a test holds it to read
   commands. What opening the port itself can do is point 11.
9. **The setup wizard** (`python -m pyrsos.gateway.setup`) writes the first station file, before
   the gateway runs (0084, point 9). Every suggestion is confirmed by the operator: the radio
   found on USB, its CAT port, the model, the profile, the PTT method, the CAT rate and the sound
   card. A model with a profile is offered the profile, saying whether it is verified on real
   hardware; it is never applied without the operator's answer. A profile whose Hamlib model the
   installed Hamlib does not know stops the wizard with the advice to update Hamlib. A failed
   connection test writes nothing unless the operator says so. The file is never replaced
   without `--force` and is read back as the gateway reads it. `--yes` takes every default for
   scripted installs and stops where a value has none.
10. **CI requires Hamlib.** The tests job installs it and sets `PYRSOS_REQUIRE_HAMLIB`, so the
    tests against a real `rigctld` with Hamlib's dummy radio fail there instead of skipping when
    Hamlib is missing; elsewhere they skip.
11. **Confirmations before the serial port opens.** Before the connection test the wizard says
    that opening the port can key some interfaces for a moment and that no software setting can
    prevent it, and asks for an antenna or a dummy load to be connected: that protects the radio
    from a key-up into an open socket, and the wizard says it does not prevent the key-up. For a
    model with hardware handshake whose USB identity does not name the radio, it also says that
    an interface keying on RTS would transmit for as long as the port is open, and asks whether
    the interface keys on RTS. Both answers must be typed: they have no
    default, so `--yes` cannot give them (`--load-connected` states the antenna or load for
    scripted installs). Declining either leaves the port closed: rigctld is not started, and the
    file is written only if the operator then says so. A USB identity names the radio only when
    the chosen profile matched it by the model in the USB serial number string or by a vendor
    that is not a maker of generic bridge chips (Silicon Labs, WCH, FTDI, Prolific). A match by a
    bridge chip alone does not count, because an interface built on the same chip matches too:
    so the hardware-handshake Yaesu radios on their CP2105 are always asked, and so is a port
    given by hand or a model found by search.
12. **For T5.8.** The gateway's own start-up opens the same port and must not rely on the wizard
    having been run, so T5.8 carries the same rule into it: a hardware-handshake model whose USB
    identity does not name the radio does not start `rigctld` until the station file states that
    its interface does not key on RTS.
13. **Evidence.** Model lists in the 4.5 layout (all 283 models of Hamlib 4.5.5 read) and the 4.6
    layout, overflowing names and lines of other shapes; capability dumps in both formats;
    command lines for every PTT method, for hardware handshake and for a model without a serial
    port; the client against a scripted server (answers, refusals, a command that never answers);
    the connection test passing and failing on keyed or unreadable PTT and on no frequency; a
    real `rigctld` started, tested, killed and restarted by the connection manager; wizard runs
    for a radio through an interface (Xiegu G90), a radio found on USB (Icom IC-7300), a radio
    without a profile, a declined profile, a failed test, an existing file, a missing Hamlib, a
    profile the installed Hamlib does not know, and a scripted install; the confirmations before
    the port opens: declined (rigctld never started), typed only (an empty or unclear answer asks
    again, `--yes` cannot answer), the interface question asked for a hardware-handshake model
    given by hand or matched by a bridge chip, and not for one whose USB identity names it.

*Corrected in 0086: the antenna question also accepts an operator who knowingly goes on without antenna or load, and the gateway reopens the port only to recover from a failure. Point 3 is wrong about Hamlib 4.6: every release prints the status before the macro name, and the reading of the macro name first is removed.*

*Changed in 0087: the gateway owns the radio's serial port and relays it to rigctld through a pseudo-terminal; rigctld sets no lines (point 5) and is told PTT by CAT except for VOX, and commands wait up to ten seconds.*
