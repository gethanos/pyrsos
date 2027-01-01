<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0173 Registered apps

- Task: T7.28
- Status: accepted
- Wire impact: none

## Context

A gateway took a registered number only from an app that comes with it (0172), so an app that operators download could not have one.

## Decisions

1. **An app may be registered without coming with the gateway.** It gets a number from `0x0100` to `0x7FFF` (spec 5.8, 15.3) from the maintainer, once
   what it sends is published and it has an open implementation. The registry, `docs/registry/app-profiles.toml`, has its number, identity, definition and
   implementation. *Added since in 0177: it keeps off the calling frequencies, unless what it sends is short and cannot wait.*
2. **A registered number belongs to one app.** The gateway knows the number and the identity of each registered app (`gateway/registered.py`). A file with a
   registered number that is not its own is refused, also if nobody has the number yet. Numbers below `0x0100` are for no app.
3. **An app is known as registered from the release that has it in its list.** Until then its developer uses an experimental number.
4. **An app keeps its identity when it is registered,** so the release with the new number is an update of the experimental one, with its data. As with another version of
   the data format, it waits until no record waits, and both stations need it.
5. **The page says which is which:** "Comes with Pyrsos", "registered" or "experimental".
6. **The first two are the weather report, `0x0100`, and Four in a row, `0x0101`,** defined in `docs/profiles/`. The folder `apps` of the repository has the apps to
   download that do not come with the gateway.

## Limits

- The number and the identity prevent a mix-up and the use of a number that was not given. They do not prove who made a file: somebody may copy both. An app gets
  no more from the gateway for being registered.
