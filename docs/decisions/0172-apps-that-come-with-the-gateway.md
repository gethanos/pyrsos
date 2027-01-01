<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0172 Apps that come with the gateway

- Task: T7.28
- Status: accepted
- Wire impact: none

## Context

Every app was a file that the operator had to find and add (0168). A gateway had none of its own, and an app could not have a registered
number, although the specification has room for them (5.8, 15.3).

## Decisions

1. **There are two kinds of apps.** A station app comes with the gateway. Any other is a file that the operator adds, as 0168 says.
2. **The maintainer chooses the station apps.** They are in the repository, in `src/pyrsos/gateway/stationapps/`, are reviewed and tested as the
   rest of it is, and a release brings its own.
3. **A station app has an OSI-approved licence that is compatible with AGPL-3.0-or-later.** AGPL-3.0-or-later is preferred, not required. The app keeps its
   copyright and licence notices, and its developer signs his contribution off as every contributor does. No proprietary code comes into Pyrsos: the app
   is readable source, with every library that is in it. The maintainer checks the licences of each app and of what is in it before he takes it; the
   name of a licence alone does not decide. An app that does not come with the gateway has whatever licence its developer gives it.
4. **A station app that exchanges data gets a registered number** (spec 15.3), and so a published definition of its data. One that sends nothing needs none
   and keeps an experimental number. A file that an operator adds can have an experimental number only: with a registered one it is refused.
   *Changed since in 0173: or the registered number that was given to that app.*
5. **A station app is on from the start.** The operator can turn it off, and it stays off over a restart and an update. He cannot remove it, nor
   replace it by a file: it is part of the release.
6. **It is updated with the gateway** and keeps its data. If the new release has another version of the data format while records wait, the
   earlier one stays until they are finished with, as with every app (0168 point 10), and the update follows at the next start.
7. **An app that was added from a file before it came with the gateway becomes the station app,** by its identity and number, with its data, on or
   off as it was. One that a later release no longer has stays as the operator's own, who may then remove it.
8. **The box is the same for both.** A station app gets no more than any other: no internet, token, message, frequency or PTT, and the same time on the air.
9. **The page says which is which:** "Comes with Pyrsos", or the release, the author and "experimental".
   *Added since in 0173: or "registered".* *Added since: EmComm Forms and EmComm Map are one group in the list, EmComm. The operator can close it, and it then says how many
   new messages wait in it. He can put the list in an order of his own, which the browser keeps.*
10. **The station map (0171) is the first station app.** *Added since in 0177: File Transfer and EmComm Forms. And EmComm Map (T7.34), for the same reason as the forms.* The weather report stays an example, in the demo only.
    *Added since: apps to download and try, which do not come with the gateway, are in the folder `apps` of the repository.*

## Limits

- No app has a registered number yet. *Two have since (0173).*
