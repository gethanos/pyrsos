<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0141 The sound card in another USB port

- Task: T7.9
- Status: accepted
- Wire impact: none

## Context

A station's sound card is known by its place in the USB tree and its name (decision 0119, point 8). When it is plugged into another
USB port, the modem is unavailable until somebody corrects the station file by hand. During the sessions on the Xiegu G90 the
interface came back in another port twice, and each time the station stood still over a line that few operators would find.

The card cannot simply be followed. Many USB sound cards have the same name, often only "Device", and none of its own. A card
taken by its name alone may be a headset, or the interface of another radio.

## Decisions

1. **The operator is asked.** When there is no card at the station's place, and exactly one card of its name is at another, Status shows
   that card, with the name of its USB device and its place, and **Use it**. Nothing is opened, played or keyed before
   the operator presses it. Only an operator has the button.
2. **The choice is kept in the store** for the place in the station file, which stays as it is. It holds over a restart. A
   station file that names another place starts from there.
3. **The modem then starts at once,** without waiting for the pause between two tries.
4. **A card that comes back to the place in the station file is used without a question,** and the earlier choice ends with it.
5. **Nothing is offered** when two cards of the name are elsewhere, when the station file has no name for the card, when another
   card is at its place, or when the station plays and hears through two different cards. The reason stands in Status, as before, and the
   way out is setup or the station file.
6. **The levels stay,** since they belong to the card, the cable and the radio, and not to the port.
