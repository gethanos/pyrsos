<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0145 Signing in: no token on the gateway's own computer

- Task: the first release for operators; changes points of 0054 and 0059
- Status: accepted
- Wire impact: none

## Context

Every page needed a bearer token, also on the computer where the gateway runs. The page forgot it with its tab, and a new one
was made with a command in a terminal. Most operators use the gateway on its own computer.

## Decisions

1. **On the computer where the gateway runs the page needs no token.** It asks for one by itself, `POST /api/v1/local`, and gets an
   operator's. That token is good for this run of the gateway and is not stored. A page left open when the gateway starts again
   gets a new one the same way. Every other endpoint needs a token as before.
2. **Who is on this computer.** The four checks of decision 0094 point 2 hold: a loopback connection, a loopback `Host`, no header
   of a proxy, and no `Origin` but the gateway's own. On Linux the connection also has to belong to the user the gateway runs as. A
   proxy that is a service of its own, or another user, gets the sign-in page. An SSH tunnel of that user counts as this computer.
3. **Another device needs a token of its own,** which an operator makes under Status, Advanced, with a name and a role, and can
   revoke there. It is shown once; the store keeps its hash, as before. Revoking ends the device's event stream too. The name of a
   revoked token can be used again. The command `pyrsos.gateway.tokens` stays.
4. **A device stays signed in,** if its user leaves that box ticked: the token is then in the browser's `localStorage`. Signing out,
   or a token that was refused, removes it.

## Limits

- Any program of the operator's own user on this computer can use the gateway. It could read the store and the station file already.
- On Windows and macOS, where only the demo runs, every user of the computer counts as the operator.
  *Changed in 0184: on macOS only the user the gateway runs as.*
- A proxy that runs as the gateway's own user and says nothing of itself in its headers is taken for this computer.
- Another device reaches the gateway only when the station file opens it to the network, with TLS (specification 13.2).
  *Changed in 0146: on the page, and TLS is needed beyond the local network only.*
- Setup still asks for the code that the gateway prints (decision 0094). *Changed since in 0163: it does not.*

*Changed in 0155: Windows names the owner of a connection as well.*
