<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0069 Release check before the repository goes public

- Task: R3 (release preparation)
- Status: accepted
- Wire impact: none

## The history

Every version of every file in the history (2,047 objects over 231 commits) and every commit
message and identity were scanned for private keys, GitHub, cloud and API tokens, gateway
access tokens, password or secret assignments, email addresses, home paths, private host
names and IP addresses. Found, and accepted:

- the address `info@gethanos.com` in the author and committer fields of 19 early commits, in
  their sign-off lines, and in earlier versions of one test file. The maintainer decided to
  keep the history unchanged: the address is about to be retired, and rewriting the history
  would change every commit and drop the pull-request record. New commits use the GitHub
  no-reply address, and no current file contains it (R1).
- loopback and documentation addresses (`127.0.0.1`, `0.0.0.0`, `203.0.113.7`) in code and
  tests, by design.

Nothing else: no key, token, password, private host, home path or large file, in any version.

## Decisions

1. **Version 0.1.0** for the package and its metadata: authors, keywords, classifiers (alpha,
   AGPL, Python 3.12 and 3.13, Ham Radio, typed) and the project's links. The Rust codec keeps
   0.1.0 and gains its repository and homepage; it is not published.
2. **Licence headers on every text file:** the root documents and the issue forms gain their
   SPDX line (documents CC BY-SA 4.0, configuration AGPL); `py.typed` stays empty, as the
   typing marker requires. `LICENSE` and `LICENSE-SPEC` hold the complete licence texts.
3. **`.gitignore`** also ignores the demo's default folder and SQLite's `-wal` and `-shm` files,
   so a tester's stores and tokens are never committed by accident.
4. **Two-way contact is defined and renewed.** It was recorded only when a session was set up,
   so during a long session its age kept growing while the stations were plainly talking. It
   now means: a session was set up, or the other station answered something this station sent
   (a RECORD_ACK or a LINK_PROBE_REPLY in a connected session). Only an answer counts, because
   only an answer shows that the other station hears this one; any other frame proves only
   that this station hears it. The help says so, and tests hold both to the code (refines 0068
   point 1).
