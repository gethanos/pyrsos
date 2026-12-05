# SPDX-License-Identifier: AGPL-3.0-or-later
"""API clients, bearer tokens and roles (spec 13.2; decision 0054).

A client has a name, a role and a bearer token. The store keeps only the
token's SHA-256; the token itself is shown once, when it is issued. Roles are
ordered: viewer reads state, user also submits and reads messages, operator
also controls sessions and reads station setup. No role can key the radio: there
is no such endpoint.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass

ROLES = ("viewer", "user", "operator")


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
