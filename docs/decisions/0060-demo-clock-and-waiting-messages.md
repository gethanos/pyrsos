<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0060 Demo clock; messages waiting for a session; a clearer sidebar

- Task: with T5.7 (follows 0059)
- Status: accepted
- Wire impact: none

## Context

Trying the demo showed two things. The stations' times were about two minutes ahead: the demo
moves the simulator on by 125 s at start-up so the discovery silence passes at once, and the
simulated UTC clocks moved with it. And messages stayed Queued without any visible reason: a
message waits for a session, only an operator opens one, but the interface did not say so where
the message was, the Connect box was away from the conversation, and the other station did not
appear in "Stations heard" until a first exchange.

## Decisions

1. **The demo's clocks start in the past by the warm-up,** so after it the stations' UTC is the
   real time.
2. **The demo stations send beacons,** so each appears in the other's "Stations heard", with a
   Connect button, within about half a minute of start.
3. **A conversation with no session says so, and offers the way out:** "No session: messages wait
   until one opens", with a "Connect to <callsign>" button for operators beside it; while a
   session is being set up it shows that ("Calling…").
4. **A waiting message says why:** "Queued, waiting for a session" (or "Waiting to retry, waiting
   for a session") while no session with the peer is connected.
5. **A clearer sidebar.** Two sections instead of three overlapping lists. *Conversations* comes
   first, with "+ New" in its header; each shows the station and either the last message or how
   many are still waiting. *Stations* lists each station once, whether heard, in a session or
   both, with its session state and presence together ("Connected · heard recently") and one
   action, Connect or Close; "Call a station" sits at the end of the section for operators.
   Section titles are full-size, rows are cards, and long text wraps or ends with an ellipsis
   instead of pushing buttons out of view.
6. **Unchanged, deliberately:** queuing a message does not open a session by itself. Opening a
   session makes the station transmit, which stays an operator's decision (spec 13.2, Guide 4).
7. **Evidence.** After the warm-up both stations' UTC equals the real time given; with beacons
   each hears the other without any session. In a browser: a message written before any session
   shows "Queued, waiting for a session" with the real time, "Connect to DEMO2" delivers it, and
   the other station appears under "Stations" about 20 s after start; screenshots in dark and
   light checked for layout, with nothing cut off or overflowing.
