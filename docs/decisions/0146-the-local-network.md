<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0146 The gateway on the local network, without a certificate

- Task: the first release for operators; changes specification 13.2, decision 0054 point 4 and a limit of 0145
- Status: accepted
- Wire impact: none

## Context

Another device reached the gateway only over TLS. A certificate for a computer at home has to be made by hand, and browsers warn
about it, so for most operators a phone was out of reach.

## Decisions

1. **The operator opens the gateway to the local network on the page,** under Status, Advanced, Other devices. It is closed until
   then, and the choice is kept. The page shows the address for the other device, which signs in with a token as before.
2. **Without TLS only a local network is served:** private and link-local addresses, by the socket and never by a header. Everyone
   else gets 403 `https_required`. Specification 13.2 asks for TLS beyond the local network.
3. **A certificate is the operator's option.** With `tls_cert` and `tls_key` in the station file the same port speaks TLS, on this
   computer too, and addresses beyond the local network are served when the gateway is open to it.
4. **Only the listening starts again** when the choice changes: the radio, the modem and the sessions go on, and the pages connect
   again. If another program has the port on the network, the gateway stays on this computer, and the log says so.
5. A station file with a `listen` that is not this computer's opens the gateway as before, and the page then does not change it.

## Limits

- Without TLS the token and the messages can be read by whoever can listen to the local network, and the token can be used until
  it is revoked. The page says so beside the choice.
- A local network is told by its addresses: a network of a hotel or a club looks the same as one at home.
- Addresses of 100.64.0.0/10, which some VPNs use, do not count as local. An SSH tunnel works as before.
- A firewall on the computer may have to let the port in.
