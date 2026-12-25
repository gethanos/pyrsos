<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0117 The same tests on the real modem

- Task: T7.6
- Status: accepted
- Wire impact: none

## Decisions

1. **The station tests are not written twice.** `demo/modemstation.py` builds the simulated station
   with the Pyrsos-DATAC adapter in it instead of the simulated modem. `PYRSOS_STATIONS=modem`
   selects it for every test that builds its stations with `tests/sim_runtime.py`. The transport and
   the applications are the same code in both.
2. **The simulator's channel stays in charge.** It decides for each burst who hears it, when, how
   strong, on which frequency and whether at all, as for Pyrsos-SIM. `ScenarioBench` turns that
   into sound, with noise and, where a test asks for it, fading. A burst that arrives twice is left
   out: a radio channel does not do that.
3. **An empty channel is not played.** The modem hears from the start of a burst until 2.5 s after the
   last one. Without this the session scenarios, with half an hour of silence each, would take too
   long. False detections in long silence are therefore not tested here; 0113 measures them.
   *Changed in 0131: it is also played for as long as a modem finds the channel busy.*
4. **K05 is met by Pyrsos-SIM and Pyrsos-DATAC.** Its text asks for two adapters, and the difference
   between these two is larger than between two modems with the same waveform: another MTU, other
   airtimes, several frames in a burst, and a detector that takes time. A second open modem stays
   a goal of its own, not a condition of T7.6. This replaces point 3 of decision 0110.
5. **What the timers need is declared by the adapter.** Two more values of the link profile now reach
   the transport through its capabilities: the initial record ACK timeout (10 s on Pyrsos-DATAC, 6 s on
   Pyrsos-SIM) and the airtime of a robust burst, from which the QSY transition delay is reckoned.
6. **The modes a station may use follow its channel.** The station permits the modes whose occupied
   band falls inside what the transmit controller allows at the dial, and again after each change of
   frequency. This is point 8 of decision 0116. The simulated station does it now; the gateway's
   does when the modem comes to it (T7.8).

## Found by the tests

**The QSY transition delay was too short for this modem.** Spec 12.3 asks for a delay that covers every
repeat of QSY\_COMMIT at its airtime. The code reckoned with 2.5 s, the burst of Pyrsos-SIM; a robust
burst here takes 3.5 s. When no answer came, the fourth COMMIT ended 2.1 s after the moment it named.
The airtime now comes from the adapter, and all four name one moment.

Nothing else in the transport or in Pyrsos-IM had to change. Some tests did: they assumed the MTU of
Pyrsos-SIM, waited 300 s for a loss that is noticed after 306 s, or made a station deaf with a switch
that only the simulated modem has.

## What runs

| Where | On the modem |
| --- | --- |
| Every test run | Two whole gateways, one seed: messages through the REST API over a fading channel, with lost bursts, a link lost for six minutes, and both gateways stopped dead and started again |
| CI | The station tests of the conformance catalogue and the QSY runtime tests, one seed |
| Nightly | The two gateways over four fading channels, 20 seeds; sessions, records, QSY, the shared channel and the M5 scenario, 4 seeds each |

**Before this note,** on the modem, with no failure left:

| Tests | Runs |
| --- | --- |
| Two gateways over fading: moderate at 4 and 8 dB, disturbed at 4 and 8 dB | 20 seeds, every message delivered once |
| The conformance catalogue's station tests | 1 seed; S01 to S10 with 2 |
| Records, QSY and the M5 scenario | 4 seeds each |

## Limits

- One test is left out on the modem: 270 kB in one stream, which is hours of sound. The tests of
  Pyrsos-SIM's own rate control and its invariant 10 have their counterparts in 0116.
- The station takes sizes and timers from its adapter, but not the link profile it offers: in these
  tests the sessions still name Pyrsos-SIM's. Nothing in a session depends on the name today. A station
  has to refuse a profile its adapter does not have before the modem comes to the gateway (T7.8).
  *Changed in T7.8: a station that offers, accepts or announces a link profile its adapter does not
  have is refused at start (`gateway/link.py`), and in these tests it names the modem's.*
- The twelve-station runs are T7.7's.
- Sound cards, radios and the real behaviour of PTT are T7.8 and T7.10. Nothing here was
  measured on a radio.
