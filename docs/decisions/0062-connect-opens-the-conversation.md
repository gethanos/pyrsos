<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0062 Connecting opens the conversation; help in the interface

- Task: with T5.7 (follows 0060)
- Status: accepted
- Wire impact: none

## Decisions

1. **Connecting to a station opens its conversation,** empty and ready, with the cursor in the
   message box: from the station's Connect button, from "Call a station" and from "Connect to"
   in a conversation. Asking to connect is the start of talking to the station; the user should
   not have to find "+ New" next.
2. **The open conversation is listed at once,** at the top of Conversations and selected, even
   before its first message; a conversation left without any message is no longer listed.
3. **A station's name opens its conversation** for users and operators.
4. **Help where it is needed.** Right after signing in, the empty conversation area shows a
   *Getting started* card: wait for stations, Connect, write, and what the states mean. A *Help*
   button in the top bar opens a short panel: how stations appear, what Connect and Close do,
   each message state in plain words, that signing out closes only the page while the station
   keeps running and receiving, and that the demo transmits nothing. It is part of the page, so
   it works without internet, and the wording claims no more than the protocol confirms. A test
   ties the text to the code: the outbox's 24-hour expiry ("up to a day"), the one way into
   Delivered, the receiver's ACCEPTED after it has stored the message ("the other station has
   stored it"), and a sign-out that sends nothing to the gateway ("signing out closes this page
   only"). Changing any of these without the help fails the test.
   *Changed since in 0174: the panel is a menu of topics.*
5. **Unchanged:** "Delivered" keeps its meaning, the other station's gateway has stored the
   message (decision 0039); it never claims a person has read it.
6. **Evidence.** In a browser: Connect on a heard station opens its conversation with the cursor
   in the message box and the conversation selected; a message typed at once is delivered; the
   call box and a station's name open their conversations too; the Getting started card shows
   until a conversation is open, and the Help panel opens and closes with its button and Escape,
   in dark and light, with no page errors.
7. **The help is held to what the gateways do.** Each promise is tested by running the demo's
   two gateways in simulated time, beside the words that make it: a message written with no
   session is still Queued just short of a day and Failed as expired just after it, and is not
   sent by a later session; while the receiver cannot store, the sender never shows Delivered,
   and after it recovers Delivered comes with the message stored there once, with nobody at the
   receiver's interface; after the operator's page and event stream are gone, the station keeps
   its session and receives and stores a message, which is there on signing in again. Breaking
   any of these in the code (a 12-hour expiry, Delivered on a refusal, a sign-out that calls the
   gateway) makes its test fail.
