<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Application profile 0x0101 v1: Four in a row

Status: registered (decision 0173). A game between two stations. Section numbers refer to the Pyrsos Protocol Specification v1.0.

- **Channel.** Its opening and the answer have one critical parameter, base type `0x10`: the identity `8bdb11425ec8e73f`, 8 bytes. A station whose
  application has another refuses the channel with status 2 (7.1).
- **The game.** The board has 7 columns and 6 rows. The two stations drop a piece into a column by turns, and it falls to the lowest free row. Four pieces of
  one station in a line, across, up or on a diagonal, win. A full board without that is a draw.
- **Record.** A station sends one after each of its moves: ASCII text, the number of the game, a colon, and all the moves so far, the first one first.

| Part | Value |
| --- | --- |
| Number of the game | 6 hexadecimal digits in lower case, chosen at random by the station that begins |
| `:` | |
| Moves | 1 to 42 digits, `0` for the column at the left to `6` for the one at the right |

Example: `a3f09c:3342`, four moves, sent by the station that did not begin.

**What a receiver does.** The station that sends a record made its last move. So with an odd number of moves the sender began the game, and with an even number
the receiver did. A receiver accepts each record and ignores what is in it, unless it is a game by the rules, with no move after its end. Then:

1. **The number of the game under way with that station:** it takes the moves if they are more than it has and begin with those it has. Else it ignores them.
   A move that was lost comes with the next one, and a record that comes twice changes nothing.
2. **The number of the game before it:** it ignores the record.
3. **Another number:** it is a new game, which takes the place of the one under way. If both stations began at once, so that each has one move of its own and gets
   one of the other, the game with the smaller number counts, compared as text.

**Where.** Not on a calling frequency, since a game goes on for long: the implementation does not let its operator play there, if the gateway knows the frequency.

**Implementation:** [`four-in-a-row.html`](../../apps/four-in-a-row.html), AGPL-3.0-or-later.
