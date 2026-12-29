<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0163 No setup code

- Task: T7.25; changes point 3 of 0094
- Status: accepted
- Wire impact: none

## Context

A gateway without a station file printed a one-time code in its terminal, and its page asked for it before setup (0094). Since then the
page of a gateway with a station needs no token on its own computer: the gateway tells its operator by the connection (0145). An installed
Pyrsos has no terminal to print a code in (0162).

## Decisions

1. **Setup opens for whom the station's page opens without a token:** the user the gateway runs as, at the same computer, by the checks of
   0094 point 2 and 0145 point 2. The page gets its token from `POST /api/v1/local`, as there. It is good for this run of setup, and the
   store does not have it.
2. **The setup code, its claim and its counting of wrong codes are gone,** on every system.
3. **Everybody else gets a page that says where setup opens.** An SSH tunnel of the gateway's user counts as this computer.
4. **Setup listens on 127.0.0.1 alone, as before,** and every setup endpoint still needs an operator's token.

## Limits

- A gateway that runs as a user of its own, as a service would, is not set up in the browser by another user, also not through a tunnel.
  The terminal wizard does it: `pyrsos.gateway.setup`.
- On macOS, where a connection's user is not known, every user of the computer counts as the operator (0145).
