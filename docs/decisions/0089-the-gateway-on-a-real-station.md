<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0089 The gateway on a real station

- Task: T5.8 (stage 2b)
- Status: accepted
- Wire impact: none

## Context

Start-up (0052) and a connection manager existed and were tested, but nothing ran them: only the
demo ran a gateway, over simulated radios. T5.8's hardware test kills the gateway and unplugs the
radio's USB while it transmits, so a gateway process for a real station is part of T5.8 (0088).
No modem comes before M7, and the API gives no endpoint PTT control (spec 13.2), so until the
tuner the only path that keys a real radio is the setup wizard's PTT test (Guide 4.1). The
connection manager predated 0087: it restarted `rigctld` alone and read PTT to check the radio.

## Decisions

1. **One radio side.** `StationRadio` puts together what transmits, the same for the gateway and
   the PTT test: the radio's port owned by the gateway and relayed to `rigctld` (0087), the
   radio's PTT and the transmit controller over it (0088), and the connection manager. The PTT
   test is not a separate connection: a hardware test of it is a test of the gateway's own path.
2. **The connection manager.** At an interval it reads the radio's frequency, never PTT, on the
   one `rigctld` connection the PTT uses, and only while the controller is idle: no grant holds
   the radio and nothing is in flight. A failed read, or the port lost under the relay, makes the
   radio unhealthy at once and the controller drops PTT by its fault path; the relay reports a
   lost port itself, before any recovery. The radio is then closed and opened again by the
   station file's path, the `by-id` name that follows a replugged device to its new number, only
   to recover, after a pause that doubles up to a limit.
   *Added in 0156: a fault of the program that ends the connection manager ends the gateway.*
3. **Recovery is the controller's readback.** A reopened radio that answers is healthy, but
   transmission stays inhibited until the controller's readback finds PTT released. The connection
   manager lifts only an inhibit the radio's health explains: a radio fault, a radio that did not
   answer at start-up, or a PTT that could not be read, which the readback then verifies. A PTT
   read back keyed and an emergency stop need the operator. The radio's fault clears in the fault
   log only once the radio answers and transmission is no longer inhibited.
4. **A station without a modem.** The modem is optional. Without one the controller has no
   adapter to wait for and no busy detector; what it keys stands on the policy, the radio's health
   and the inhibit. No runtime starts, no discovery or beacon is sent and nothing is queued. The
   API serves the radio, the station's state, setup and events; opening or closing a session and
   submitting a message answer 503 `no_modem_configured`, listings of stations heard and sessions
   are empty, and stored message history stays readable. That is a state of the station file,
   apart from a configured modem that is unavailable for a while, which the runtime reports. The
   gateway's radio side authorizes nothing, so no part of the gateway keys the radio.
5. **The gateway process.** `python -m pyrsos.gateway STATION_FILE`: start-up opens the radio as
   its step 4 and reads its health as step 6, so a port or `rigctld` that cannot be opened stops
   the gateway and a radio that does not answer leaves it running with transmission inhibited.
   Start-up's PTT verdict reaches the controller through the one fault path. On SIGINT or SIGTERM
   the API stops, then the connection manager, and the port and the store are closed; the gateway
   takes the signals itself, so its shutdown runs whatever the web server's version does with
   them. Start-up that fails or is interrupted, such as by Ctrl-C before the signals are taken,
   closes what it opened: the port, `rigctld` and the store. So does the PTT test.
   *Changed since in 0180: a radio that is not connected does not stop the gateway.*
6. **The PTT test.** `python -m pyrsos.gateway.ptt_test STATION_FILE`, also offered by the setup
   wizard once the connection test passed, with no as the default, so a scripted install never
   keys the radio. The operator types that a dummy load is connected before the port is opened,
   and that the radio may transmit on the frequency it is on; the controller grants that frequency
   and its passband alone, for one to ten seconds, with its watchdog, while the connection manager
   watches the radio. PTT is then read back as after every transmission; the exit status is 0
   only when it reads back released.
7. **Decision 0085's rule** applies to whatever opens the radio's port, the gateway and the PTT
   test alike: a model that holds RTS high while its port is open is opened only when its USB
   identity names the radio or the station file states that the interface does not key the
   transmitter on RTS (`radio.rts_keys_transmitter = false`, which the wizard writes when the
   operator gives it); never when the file states that it does.
8. **Acceptance on hardware, recorded apart.** Stage 2b is complete only when the PTT test has
   run on the Xiegu G90 with PTT by RTS and with PTT by CAT, each with its result recorded: keyed,
   released, read back released, the radio back in receive. The process running the PTT test is
   killed while keyed with each method: with PTT on a line the radio is expected to release at
   once (0087); with PTT by CAT it is expected to stay keyed until the radio's own timer or a
   power-off, which is recorded as such, never as a release. The radio's USB is disconnected while
   keyed. The gateway process starts with PTT verified and the radio answering, answers
   `no_modem_configured`, and recovers after a USB loss only after the readback. Every result is
   the physical radio's state. Killing the gateway process itself while it keys comes with the
   tuner (stage 2c).
9. **Evidence in CI.** Hamlib's real `rigctld` against the emulated Kenwood TS-480: the radio
   opened through the radio side with its controller; health reads never during a grant or its
   readback, and resuming after it; a port lost while keyed dropping PTT and inhibiting before any
   reopening, the radio reopened under another device by its link and transmission back only
   after the readback; a `rigctld` that dies; an emergency stop and a PTT read back keyed not
   lifted, an unverified PTT lifted after its readback; the PTT test keyed by RTS on the port and
   by CAT, a radio that stays keyed, the refusals before opening and before keying, a radio that
   does not answer, an interruption while keyed or while the radio opens; decision 0085's rule;
   start-up on the emulated radio, the API without a modem, a radio that does not answer at
   start-up recovered, start-up interrupted after the radio opened; the gateway process served
   and stopped by SIGTERM. Without the immediate report of a lost port, the readback before
   lifting, the idle check before a health read or the limit on what is lifted, the tests that
   cover each fail.
10. **Results on the Xiegu G90 (2026-12-08).** Hamlib 4.6.2 on a Raspberry Pi; the radio's CH340
    CAT cable (USB 1a86:7523), which keys the transmitter on RTS, behind a USB hub; 1 W into a
    dummy load. Each result is what the radio did.
    - **PTT by RTS.** The PTT test keyed the radio on its dial frequency for 2 s, released it and
      read it back released; the radio returned to receive, and the test exited with status 0.
      The process running the test, killed with SIGKILL while keyed: the radio returned to receive
      at once. The cable's USB device de-authorized through sysfs while keyed: the radio returned
      to receive at once, and the test reported PTT not verified released (`radio_fault`) and
      exited with status 1 within about three seconds. The cable pulled while keyed: the radio
      returned to receive at once; the test's output and what the radio did when the cable was
      plugged back in were not recorded.
    - **PTT by CAT.** The PTT test keyed, released and read back released as with RTS; the radio
      returned to receive, and the test exited with status 0. The process killed with SIGKILL
      while keyed: the radio stayed in transmit until it was switched off, about five seconds
      later. That is not a release. The G90 has no transmit time-out timer, so with PTT by CAT a
      process that dies while keyed leaves it transmitting until the operator switches it off.
    - **The gateway, PTT by RTS.** It started with PTT released and verified and the radio
      answering; the status said `transmit` `ok` and `modem` false, and a message submission was
      answered 503 `no_modem_configured`. With the cable's USB device de-authorized, the radio view
      said that the radio does not answer and `transmit` `radio_fault`, and the fault was logged.
      Authorized again, the radio answered within a second; transmission stayed inhibited about
      three seconds more, until the readback, and the fault cleared with it. Stopped with Ctrl-C,
      it closed the port and left no `rigctld` running. The radio did not transmit.
    - **Opening the port.** In every run the radio's relay was heard to click once as the port
      opened, before any confirmation to transmit; no transmission was seen.
    - **Not addressed here.** A process killed with SIGKILL leaves its `rigctld` running. It no
      longer reaches the radio, since the relay to its pseudo-terminal ended with the process and
      the port is closed, but it stays until it is stopped.

*Changed after point 10: on Linux `rigctld` is started with a parent-death signal, so the kernel ends it when the process that started it dies, SIGKILL included.*

*Added since: `rigctld` runs in a session of its own. Ctrl-C in a terminal goes to every program started from it: `rigctld`
closed its connection, and with PTT by CAT the gateway could not unkey the radio. Shown with Hamlib 4.5.5 and an emulated radio.*
