<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0181 Newer files of the apps that an operator added

- Task: T7.38
- Status: accepted
- Wire impact: none

## Context

An operator who added an app from a file (0168) did not learn that there is a newer one, and had to look for the file himself. The gateway already took a file with the same identity as an
update and kept the app's data. The apps that come with the gateway are renewed with it (0172, point 6) and need nothing more.

## Decisions

1. **An app may name one address of its newest file,** as `update` in its `pyrsos-app` block: https, a host with a name, no port and no user, at most 200 characters. An app without it works as
   before. A gateway of release 0.6.0 or older ignores it.
2. **The gateway asks there, and never the app,** which has no internet as before.
3. **The operator allows it for each app.** When he adds one that names an address, the page names its server and says that it will see the station's internet address. Nobody is asked before he
   agrees, and he can take it back in the list of apps. The daily look for a newer Pyrsos stays as it is (0150).
4. **It happens with the looks for a newer Pyrsos:** when the operator presses *Check for a newer version*, and once a day unless he has turned that off. It happens also at the moment when he
   allows it. After a look without an answer it is tried again after an hour.
5. **Newer is a file that is not the one that is here.** `release` is free text and cannot be put in order, so the page shows both releases and the operator judges.
6. **The file is checked as one that is added by hand:** its size, its block, its identity and its number. One with another identity is not offered.
7. **Nothing is replaced by itself.** The operator presses *Update*. Before that the page says what changes: the release, and also the author, the licence and the server, if they do. He gets the file
   that he was shown, or none. Records that wait under another version of the data hold the update back (0168, point 10).
8. **A file that names another address is asked about anew.** What the operator allowed was the address before it.
9. **The request says nothing about the station.** It goes over https only, through at most four addresses, each of which has to be one that an app may name.
10. **It goes to the internet only.** The gateway looks at the address of the computer that it has reached, before it says anything to it, and breaks off if that is in the operator's own network or
    the gateway itself. An app could otherwise make the gateway ask a device there.
11. **No answer is no fault** (0149, point 4).

## Limits

- The identity does not prove who made a file. If the address of an app comes into other hands, another file can be offered there. It can do what any app can: no internet, no messages, no
  frequency, no PTT, and 5 minutes on the air in any hour (0168). There is no signature of the author.
- Two stations whose releases have different versions of the data do not understand each other until both are updated, as before.
- The demo looks for nothing.
- Getting a file was tried with GitHub, the rest with servers in the tests.
