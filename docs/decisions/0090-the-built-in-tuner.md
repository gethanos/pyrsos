<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0090 The built-in tuner

- Task: T5.8 (stage 2c)
- Status: accepted
- Wire impact: none

## Context

Spec 13.2 lets an operator ask the gateway to tune the station's antenna tuner for a frequency,
and spec 13.3 puts the tuning carrier under the transmit controller. Decision 0079 refused every
tuner setting until tuner control existed. Before designing it, the Xiegu G90's built-in tuner was
measured on 2026-12-09, with Hamlib 4.6.2, the radio set to 1 W into a dummy load, through the
gateway's own port and `rigctld`:

| | Observed |
|---|---|
| Capabilities | Hamlib 4.5.5 and 4.6.2 offer the G90's tuner only as the VFO operation `TUNE`: no tuner function to switch it on or off, and no command to stop a tune |
| `G TUNE` | Starts the same tune cycle as the radio's TUNE key. The command returns in about 0.5 s; the radio then transmits on its own, at about 5 W whatever its power setting, until its tuner finishes, about 1.5 s into the dummy load. PTT read through `rigctld` reads keyed during the tune and released after it |
| `T 0` 0.9 s into a tune | PTT still read keyed after it, and the tune ended at its usual length. Each read took about 0.5 s, so an effect of a few hundred milliseconds is not excluded |
| The process killed 0.9 s into a tune | The tune ran to its end, by eye; `rigctld` ended with the process |
| `G TUNE` with the tuner switched off | The radio switched it on and tuned, as its TUNE key does |

A tune on an antenna with a poor match lasts longer than into a dummy load; that was not measured.

## Decisions

1. **The gateway starts a tune; the radio ends it.** The gateway decides whether a tune may
   start, as it decides for any transmission. Once started, the tune is the radio's: the gateway
   sends nothing to end it and claims no control over how long it lasts.
2. **A tune is a grant.** It passes through the controller like any transmission (spec 13.3): the
   station file's tuner bands, the duty cycle, the inhibit and the radio's health, and the grant
   holds the radio, so nothing else keys while the tune lasts and a session exchange never runs
   alongside it. The command sets the dial, reads it back, and starts the tuner over CAT, whatever
   the PTT method. The dial read back decides, not the radio's answer: the G90 answers the frequency
   command with a refusal (Hamlib error -9) and takes the frequency all the same, so a refusal
   followed by the requested dial goes ahead and is reported with the tune, and any other dial fails
   the tune before the tuner starts. Setting the dial transmits nothing and is not key-down time;
   the grant holds the radio meanwhile, and a fault in that time ends the grant before the tuner is
   started, which is checked again just before it is, with the inhibit, the adapter and the radio's
   health: any of them refusing a transmission by then ends the grant without starting the tuner. An
   adapter fault during a tune leaves the tune to the radio. PTT is then read back, after the
   readback's own settling period (0088), until it reads released: that completes the tune, and its
   key-down time counts to that readback. *Added in 0159: this holds for a radio that refuses the
   tuner's command too.*
3. **The key-down limit is a fault threshold, not a cutoff.** A tune's maximum duration (spec 13.3)
   is the station file's `limits.max_key_down_s`, 30 s unless set otherwise: no tuner-specific
   setting is added. It is reserved in the duty cycle before the tune starts, and it counts from the
   tuner's start, not from the request. A tune still keyed at the limit has failed: the controller
   takes its fault path as `tune_overrun`, transmission is inhibited and PTT released by the direct
   path, while the radio may go on tuning. The 30 s is the station's operational limit for any
   key-down, not a guaranteed tuner completion time and not an RF cutoff.
4. **An overrun clears when the radio ends its tune.** A readback that finds PTT keyed keeps
   `tune_overrun`, since the radio may still be tuning; once one finds it released, the connection
   manager lifts the inhibit. A tune past its limit is reported, not treated as a radio fault.
5. **The operator asks, with a frequency.** `POST /api/v1/radio/tune` takes a frequency and
   nothing else, for the operator role; 202 says the tune has started, and the outcome comes as
   `radio.tune_started`, then `radio.tune_completed` or `radio.tune_failed`. A refusal answers
   409 with the controller's reason, `no_tuner` without a built-in tuner, or `session_active`
   while a session is open.
6. **The station file states where a tune may transmit.** `tuner.kind = "builtin"` needs a radio
   reached through `rigctld`, and `tuner.bands`, the ranges in Hz where the operator allows a
   tune; the gateway builds in no band plan. The tuning carrier is taken as 3 kHz either side of
   the dial, so a tune near a band edge is refused: its exact place is the radio's and was not
   measured. A model for which Hamlib offers no `TUNE` operation stops start-up. External tuners
   and `tune_on_new_frequency` stay refused: only the operator's request starts a tune.
7. **Completion is PTT read back released.** That is what the G90 was measured to do. For another
   radio it is established when that radio is tested.
8. **The Guide's done-when follows.** "A tune request that keys only under a grant and stops at
   its limit" becomes "a tune request that keys only under a grant; a radio still transmitting
   past the key-down limit is a fault that inhibits transmission".
9. **Evidence in CI.** Over the simulated radio: a tune completed by the readback, the radio held by
   it, refused outside its band and when the reserved limit does not fit the duty cycle, an overrun
   kept while the radio still reads keyed; a refused frequency the dial then shows tuned on, and one
   it does not show never tuned; a fault or an adapter fault while the dial is set never starting
   the tuner, with the grant released and the inhibit or the adapter's latch kept; an adapter fault
   during a tune not ending it; a dial slower than the key-down limit not counted against it. With
   Hamlib's real `rigctld` against the emulated TS-480: the tuner started by CAT on a station keyed
   by RTS, the line never raised; an overrun lifted by the connection manager once the radio ends
   its tune, with no radio fault; the station file's refusals; the API's request from the operator
   alone, with a frequency and nothing else; a tune requested through the gateway's API on the
   emulated radio.
10. **Results on the Xiegu G90 (2026-12-09).** The gateway on a Raspberry Pi with Hamlib 4.6.2,
    PTT by RTS, the station file allowing a tune on 14.000 to 14.350 MHz; 1 W set, into a dummy
    load. Each result is what the radio did.
    - A tune asked for 7.1 MHz was refused with `band`, and the radio did not transmit.
    - The G90 answers the frequency command with a refusal: `-9` when the dial was already there
      or moved quickly, `-5` after about 4 s of Hamlib's retries when it was moved by hand
      first, and once accepted it. In each of five tunes requested in a row, the dial then read
      the requested frequency, the radio tuned, and PTT read back released completed the tune;
      the log showed what the radio answered with each. In an earlier series the dial twice read
      another frequency at once and the tune was refused without starting the tuner, the radio
      showing the requested frequency only afterwards; this was not seen again.
    - The gateway killed with SIGKILL about 3 s after a tune was requested, about when the
      tuner was started: the radio finished its tune on its own, and no `rigctld` was left.
      Started again, the gateway released and verified PTT.
    - With `limits.max_key_down_s = 1`, a first run showed the tuner started after the limit had
      run out while the frequency was still being set, the tune already failed as
      `tune_overrun`: the dial and the tuner's start were then one operation. With the dial set
      first and the limit counted from the tuner's start (point 2), the frequency took about
      1.7 s with transmission still allowed, the tuner was started, the limit ran out during the
      carrier, the tune failed as `tune_overrun`, the radio finished its tune, and transmission
      was allowed again about 3 s later, once PTT read back released.
    - With the 30 s limit again, a tune completed 2.6 s after the tuner was started, the time to
      the readback that found PTT released.

*Changed in 0127: the operator's choice of frequency is not compared with a band list, and a tune does not end or need the end of a session. In the gateway a tune goes to any frequency, and `tuner.bands` is gone (0119). A session no longer refuses a tune: it waits and goes on after it (0130).*

*Changed in 0134: the page has a Tune button, setup no longer asks about the tuner, and `tuner.kind` is `"auto"` unless the station file says otherwise.*
