<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0139 Answering calls

- Task: T7.17
- Status: accepted
- Wire impact: none

## Context

A station does not accept calls by itself unless its operator wants it (Guide 4, decision 0119). The gateway had no way to ask
him, so a station that was set up as usual could call others, and refused every call to itself after a
minute. Only a line written into the station file changed that.

## Decisions

1. **The page shows a call the moment it is heard,** above everything else and in the title of the browser's tab, with
   **Accept** and **Decline**. Only an operator has the buttons. After Accept the conversation opens.
2. **A call waits for 60 s,** the specification's default (9.4), and is then refused as not answered. The caller repeats its request
   meanwhile. Declining gives the caller the same reason, 4, which the specification has for both.
3. **"Answer calls automatically" is on the page,** and off unless the station file has `modem.accept_calls = true`.
   Once the operator has chosen on the page, the choice is kept in the store and holds over a restart, whatever the file says.
4. **A missed call is kept:** one that ended without contact and that the operator did not decline. That includes a call
   refused because the station was busy, and a caller that was accepted and did not come back. There is one entry for each station, with the
   number of calls and the time of the last, for the 50 stations that called last. It goes when the operator takes it off the list, or
   when the two stations are connected.
5. **A sound while a call waits** is the operator's choice, off at first. A browser plays it only on a page that was clicked or typed
   on since it was loaded.
6. **While the station is paused no call is accepted,** since the answer could not be sent. The page says so, and the call goes on
   waiting.
7. **The caller's page says what became of the call:** declined or not answered, or no answer from the station at all.
8. **The API** has `POST /api/v1/sessions/{id}/accept`, and `GET` and `POST /api/v1/calls`, and
   `DELETE /api/v1/calls/missed/{callsign}`. A call is declined by deleting its session, as before.

## Limits

- A station that hears only the last repeats of a call may accept it when the caller has given up already. The
  session then ends by itself after two minutes and the call counts as missed.
- Not tried between two real radios.
