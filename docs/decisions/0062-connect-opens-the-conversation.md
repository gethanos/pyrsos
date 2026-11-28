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
   it works without internet, and the wording claims no more than the protocol confirms.
5. **Unchanged:** "Delivered" keeps its meaning, the other station's gateway has stored the
   message (decision 0039); it never claims a person has read it.
6. **Evidence.** In a browser: Connect on a heard station opens its conversation with the cursor
   in the message box and the conversation selected; a message typed at once is delivered; the
   call box and a station's name open their conversations too; the Getting started card shows
   until a conversation is open, and the Help panel opens and closes with its button and Escape,
   in dark and light, with no page errors.
