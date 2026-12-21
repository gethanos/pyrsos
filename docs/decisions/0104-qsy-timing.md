<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0104 QSY timing

- Task: T6.5
- Status: accepted
- Wire impact: none

## Context

QSY depends on timing that ordinary sessions never need (spec 3.6). The initiator fixes the
transition instant from its TX completion of the first COMMIT on the air, the responder from its
RX completion of the first COMMIT it receives, each on its own monotonic clock (spec 12.3). How
far apart the two instants fall is how late the responder learns of that COMMIT after the
initiator's TX completion, plus the rounding of a repeat's remaining delay. Spec 3.6 allows QSY
only where both adapters' declared timestamp uncertainties together stay within the relative
timing bound (simulation default 2 s), and decision 0101 point 2 splits that bound between the two
stations. Until now no station checked its adapter's declaration, and no test measured what a
larger timing error does.

Q04 also found a defect of decision 0103: a moved session that lost its link could not recover
on its working frequency, because its RESUME uses the discovery envelope and the runtime held
every discovery frame off the discovery frequency.

## Decisions

1. **Recovery frames go with their session.** RESUME and RESUME_ACK use the discovery envelope
   but belong to an existing session: they go out on whatever frequency the session is on, so a
   moved session recovers on its working frequency (0101 point 19). The other discovery frames,
   BEACON, SESSION_REQUEST, SESSION_ACCEPT and SESSION_REJECT, announce a station or open a
   session and stay on the discovery frequency. Decision 0103 point 4 carries a correction
   marker, and the scenarios' check that no discovery frame goes out off the discovery frequency
   now leaves these two out.
2. **The declaration decides.** An adapter's timing declaration meets the bound when its TX and
   its RX uncertainty are each at most half the relative timing bound. A station whose adapter
   does not meet it switches QSY off when it starts: it neither offers nor accepts QSY, and its
   log says why. Its sessions are untouched (Q05). The simulated station applies this where it
   takes the burst size from the adapter; the gateway will apply it the same way when it gets
   QSY settings.
3. **The anchors.** The initiator's anchor is the TX completion its adapter reports for the
   COMMIT's job, and the responder's the moment its adapter reports the decoded COMMIT. Both are
   the events the adapter declares (spec 3.6), so a late report moves the anchor with it: Q04
   injects exactly that.
4. **Q04.** The responder's adapter reports every decoded frame late by a fixed error that it
   does not declare. Each run classifies the move: moved, recovered on the discovery frequency,
   or lost, where the initiator connected on the working frequency after the responder's
   confirmation window had closed. A lost move must end in the bounded close of 0101 point 15:
   the session closes on both sides, both radios return to the discovery frequency and none is
   stranded. Every run also checks the invariants of the QSY scenarios. CI runs the error at
   500 ms, inside the bound, where every move must succeed, and over spec 14's range of 0 to
   5 s, where no move may be lost; `python -m tests.scenarios_qsy` prints the sweep.
5. **What the sweep found**, over 200 seeds per error, with path delay up to 800 ms and jitter up
   to 300 ms:

   | Timing error | Moved | Recovered | Lost | Largest gap | Median rendezvous |
   | --: | --: | --: | --: | --: | --: |
   | 0 s | 200 | 0 | 0 | 1.0 s | 6.7 s |
   | 1 s | 200 | 0 | 0 | 2.0 s | 8.2 s |
   | 2 s | 200 | 0 | 0 | 3.0 s | 22.7 s |
   | 5 s | 200 | 0 | 0 | 6.0 s | 26.0 s |
   | 9 s | 200 | 0 | 0 | 10.0 s | 30.0 s |
   | 10 s | 192 | 1 | 7 | 10.9 s | 31.0 s |

   No move fails up to 9 s. From about 1.5 s the initiator's first probe arrives before the
   responder has retuned, so the rendezvous waits one rendezvous interval longer. At 10 s moves
   start to be lost: a responder can receive the initiator's first frame after the rendezvous
   only after its own window has closed, and every such move ended in the bounded close. At the
   same error ordinary sessions start to lose their link without any move, 14 of 60 at 10 s and
   48 of 60 at 12 s, as the lateness nears the 15 s response wait, so the sweep stops at 10 s:
   QSY fails no earlier than the session it moves. The 2 s bound keeps a wide margin in
   simulation; whether that holds on a real link profile is measured at M7 and M8.
6. **Q05.** One station's adapter declares 1.5 s of uncertainty each way. That station switches
   QSY off, the session is set up without it, a move is refused, no QSY frame is sent, and
   records go through as before. The seed chooses which station it is.
7. **The delay bound.** A test checks the delay against spec 12.3's minimum with the simulated
   link profile's own airtimes: retries times (COMMIT airtime, ACK airtime and twice the 300 ms
   turnaround guard), plus the margin, is 10.9 s; the delay of decision 0103 is 57 s, and the
   1.2 s COMMIT stays within the 2.5 s it assumes. The gap comes from spacing COMMIT repeats a
   response wait apart (0101 point 3) and costs about 46 s of interruption on each move. Whether
   to space them closer is left to the T6.7 report, which measures QSY interruption time.
