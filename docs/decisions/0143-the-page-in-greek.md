<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0143 The gateway's page in other languages, Greek first

- Task: T5.7, continued
- Status: accepted
- Wire impact: none

## Context

The gateway's page, setup included, was in English only. An operator has to understand it when it says why nothing is transmitted or
asks whether a dummy load is connected.

## Decisions

1. **The page speaks the operator's language:** the one chosen in its header, or else the first of the browser's languages that it
   has, or else English. The choice stays in the browser. It is the only thing the page keeps there after the tab is closed; the access
   token still ends with the tab (decision 0059).
2. **English stays in the page and in the script.** Another language is one file, `gateway/ui/text-CODE.js`, that gives its texts by the
   English ones. A text it does not have is shown in English. It is served by the gateway like the rest, so it works offline.
3. **The controls of the transmitter keep their names** in every language, as on a radio: Pause, Continue, Stop, Recover, Tune, QSY,
   Set up and Status. PTT, CAT, SNR and the names of modes stay too.
4. **What the gateway itself says** is translated on the page, by its English sentence with the values in it. The settings that
   each radio needs are among it; what a radio's menu calls them stays. The API's answers, the log and the terminal stay in English.
5. **What another station wrote is never touched.** It is shown as it came, and never as HTML (decision 0059). The only markup in a
   language's file is italic and bold, which the page builds itself.
6. **Changing the language loads the page again,** and the operator stays signed in. While setup is under way it cannot be changed.
7. **Tests hold a language to the page:** every text is there and none that is gone, with the same values, and each sentence of the
   gateway is one that its source has. A text added in English fails them until it has its translation.

## Limits

- Greek is the only other language yet.
- The reason a radio or a sound card gives, where it comes from the system or from Hamlib, stays in English.

*Changed in 0168: the language is chosen at the foot of the page.*

*Added since in T7.36: Spanish, as a second language beside English.*

*Changed since in T7.36: Status has its name in each language.*
