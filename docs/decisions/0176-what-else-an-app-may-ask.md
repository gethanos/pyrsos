<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0176 What else an app may ask for

- Task: T7.31
- Status: accepted
- Wire impact: none

## Context

An app could send and receive records and keep 32 KiB of settings (0168). It could not say how long a record would take, withdraw one, show how far it was, give the operator
a file, or keep what it received.

## Decisions

### Records

1. **An estimate before sending:** the time on the air in the mode of the moment, without repeats, and whether it fits in what the app has left. It is the figure by
   which the gateway decides whether a record may start (0168, point 18), so it is short of what a poor path takes.
2. **An app may withdraw its record.** One that waits ends as `not_sent`. One that is under way is cancelled as the specification says (7.6), and ends as the transport
   reports: `rejected`, `delivery_unknown`, or `accepted` if it had arrived. The reason is `cancelled`.
3. **An app is told how many parts of a record the other station holds,** each time that the other station says so. A record in one part has no progress.

### What an app keeps

4. **An app keeps data under names of its own,** at most 48,000 bytes each, 1,000 of them and 2,000,000 bytes together. They are in the gateway's store, stay with an update of the app and
   go when it is removed. What the app has not finished with (0168, point 13) has a limit of its own.

### Files

5. **A file goes to the computer through the gateway's page, after the operator pressed a button there.** The line says which app, which name and how large. The sandbox gets no
   permission for downloads: with it, an app could ask a server on the internet for a "download" and send data out in its address.
6. **A file comes from the computer by the app's own file field,** which a browser allows in a sandboxed frame, and which opens only for the user.

### The station

7. **An app reads the frequency and how well each station was heard.** It changes neither.
8. **An app may ask for a call, and the operator decides,** each time, on the gateway's page. So an app still does not call (0168, point 16). Only an operator is asked.
9. **One question at a time.** Its buttons work after 0.7 seconds, so that a press meant for the app does not answer it. After a No, the same kind of question waits for 30 seconds. Closing the app
   is a No.

## Limits

- The gateway does not look into a file that an app gives, and says nothing about whether it is safe to open.
- An app can put its question again after each No, 30 seconds later. The operator can close it or turn it off.
