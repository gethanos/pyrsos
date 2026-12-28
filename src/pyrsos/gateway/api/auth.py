# SPDX-License-Identifier: AGPL-3.0-or-later
"""API clients, bearer tokens and roles (spec 13.2; decisions 0054 and 0145).

A client has a name, a role and a bearer token. The store keeps only the
token's SHA-256; the token itself is shown once, when it is issued. Roles are
ordered: viewer reads state, user also submits and reads messages, operator
also controls sessions and reads station setup. No role can key the radio: there
is no such endpoint.

The person at the computer the gateway runs on needs no token of his own: the page gets
one for this run of the gateway, which is in memory only (``Clients.here``).
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from dataclasses import dataclass, field

from pyrsos.codec.clock import Clock
from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.store import Store, StoreFailed

ROLES = ("viewer", "user", "operator")
log = logging.getLogger("pyrsos.gateway")

HOUR_MS = 3_600_000
HERE = "this computer"  # the client whose token is not stored


@dataclass(frozen=True, slots=True)
class Client:
    id: int
    name: str
    role: str

    def may(self, role: str) -> bool:
        return ROLES.index(self.role) >= ROLES.index(role)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return "pyr_" + secrets.token_urlsafe(32)


@dataclass
class Clients:
    """Who may use the gateway, and with which token."""

    store: Store
    clock: Clock = field(default_factory=SystemClock)
    _used_ms: dict[int, int] = field(default_factory=dict)  # when the store last heard of it
    _token: str = field(default_factory=new_token, repr=False)  # of this computer's page
    _here: Client | None = None

    def known(self, token: str) -> Client | None:
        if not token.isascii():  # no token of ours, and not always text that can be encoded
            return None
        if self._here is not None and secrets.compare_digest(token.encode(), self._token.encode()):
            return self._here
        found = self.store.client_by_token(token_hash(token)) if token else None
        if found is None:
            return None
        self._used(found[0])
        return Client(*found)

    def _used(self, client: int) -> None:
        """Kept once an hour, so that an operator can tell which devices are in use."""
        now, last = self.clock.monotonic_ms(), self._used_ms.get(client)
        if last is not None and now - last < HOUR_MS:
            return
        self._used_ms[client] = now
        try:
            self.store.client_used(client, self.clock.utc_s())
        except StoreFailed:  # the device may go on
            log.warning("the store failed: when a device was last used is not kept")

    def here(self) -> str:
        """The token of this run for the page on this computer, an operator's. Its client is
        in the store, for the messages it sends; its token is not."""
        if self._here is None:
            found = self.store.client_by_name(HERE)
            number = found[0] if found else self.store.client_add(HERE, "operator", HERE, None)
            self._here = Client(number, HERE, "operator")
        return self._token

    def issue(self, name: str, role: str) -> str | None:
        """A new token, returned once; None if the name is in use. A name whose token was
        revoked can be used again."""
        token = new_token()
        done = name != HERE and self.store.client_issue(
            name, role, token_hash(token), self.clock.utc_s()
        )
        return token if done else None

    def revoke(self, name: str) -> bool:
        """The client's token stops working, on its open event streams too; False if there
        is no such client."""
        found = any(c.name == name for c in self.others())
        return found and self.store.client_revoke(name)

    def others(self) -> list[Client]:
        """The clients with a token of their own that works."""
        return [Client(*c) for c in self.store.clients() if c[1] != HERE]
