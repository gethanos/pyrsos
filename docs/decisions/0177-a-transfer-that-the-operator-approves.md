<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0177 A transfer that the operator approves

- Task: T7.32
- Status: accepted. An exception to points 17 to 19 of 0168
- Wire impact: none

## Context

An app may transmit for 5 minutes in any 60 (0168). The limit keeps an app from filling a frequency and from transmitting for long without its operator's knowledge. It also stretches
a file of 48,000 bytes, about 9 minutes on the air in mode 1 and 27 in mode 0 without repeats, over hours. A file that an operator chose, with its time in front of him, on a
frequency that is not for calling, does neither of the two things.

## Decisions

1. **An app may ask for a transfer:** so many bytes to one station, in records of a given size. The gateway's page asks the operator, each time, with the time on the air in the mode of the
   moment. Only an operator is asked.
2. **Not on a calling frequency.** The gateway refuses a transfer on one, and within 3 kHz of it, where a signal reaches into it. The two stations go elsewhere first, by QSY. If the gateway
   does not know the frequency, its page says so and the operator answers for it.
3. **The 5 minutes do not hold for it, and do not count it.** It has the time that was shown, half as much again for repeats and at least a minute more. When that is used up, no further record starts, and the
   app asks again. *Added since: what the app sends to another station meanwhile is no part of it, and counts for the 5 minutes.*
4. **It ends with its session,** and when the station is on a calling frequency again, when the app is turned off, and when the app or the operator ends it. What waits in it then is not
   sent, with the reason `transfer_over`.
5. **The radio rests.** After 5 minutes of transmitting no record starts for 1 minute. The operator may choose to transmit without resting. A record that is under way is not interrupted for it.
6. **All else stays:** Pause and Stop, the limits of the station (spec 13.3), and messages of Pyrsos-IM before records of apps.
7. **Without a transfer the 5 minutes hold for every app,** on every frequency.
8. **File Transfer, 0x0103,** is the app that uses it (`docs/profiles/files.md`). It sends nothing of a file outside a transfer, and at
   most 200,000 bytes of one: about 37 minutes on the air in mode 1 and under 2 hours in mode 0, without repeats. It comes with the gateway (0172), since both
   stations need it, and is on from the start: another station may then offer a file, and sends it once the operator has accepted it.

9. **Apps keep off the calling frequencies,** unless what they send is short and cannot wait, such as emergency traffic. An app is told whether the station is on one (`calling`, with an
   estimate). The gateway holds the rule: on a calling frequency it sends nothing for an app, except for
   those in a list of its own (`gateway/registered.py`), which the maintainer decides. It has EmComm Forms only. *Added since: and EmComm Map, 0x0104, whose points are short and may be as urgent.* Four in a row is not played and weather reports are not sent there. EmComm Forms may be sent
   there, since they are short and may be urgent; for one of more than a minute the app suggests a QSY.
10. **EmComm Forms, 0x0102, comes with the gateway too:** messages, check-ins, situation reports, requests and answers, for emergency nets and exercises. In an emergency nobody has to
    find an app first, and there may be no internet to find it on.

## Limits

- The gateway does not know what the records of an app are. Another app could send a small file within its 5 minutes, without a question to the operator.
- What another station sends to this one is not held back: each station keeps the rule for itself.
- The calling frequencies are those of Pyrsos-IM (0132). Those of other modes are not known to the gateway.
- Whether 1 minute after 5 is right for a radio depends on the radio and its power.
