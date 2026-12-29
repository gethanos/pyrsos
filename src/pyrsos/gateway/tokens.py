# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issuing and revoking API tokens (decision 0054).

    python -m pyrsos.gateway.tokens STATION_FILE add NAME ROLE
    python -m pyrsos.gateway.tokens STATION_FILE revoke NAME

A new token is printed once; only its hash is stored.
"""

from __future__ import annotations

import socket
import sys

from pyrsos.gateway import packaged
from pyrsos.gateway.api.auth import ROLES, Clients
from pyrsos.gateway.config import ConfigError, GatewayConfig, load_config
from pyrsos.gateway.reach import reach
from pyrsos.gateway.store import Store

USAGE = f"usage: tokens STATION_FILE add NAME ROLE | revoke NAME\nroles: {', '.join(ROLES)}"
WORDS = {"add": 4, "revoke": 3}  # the whole command line of each, station file included


def main(argv: list[str]) -> int:
    """The token alone goes to standard output, for scripts; what it is for and
    how to use it, to standard error, which the terminal shows too."""
    command = argv[1] if len(argv) > 1 else ""
    if len(argv) != WORDS.get(command) or (command == "add" and argv[3] not in ROLES):
        print(USAGE, file=sys.stderr)
        return 2
    path, name = argv[0], argv[2]
    try:
        config = load_config(path)
    except ConfigError as e:
        print(f"tokens: {e}", file=sys.stderr)
        return 1
    with Store(config.store_path) as store:
        if command == "add":
            return _add(Clients(store), config, path, name, argv[3])
        return _revoke(Clients(store), name)


def _add(clients: Clients, config: GatewayConfig, path: str, name: str, role: str) -> int:
    token = clients.issue(name, role)
    if token is None:
        print(
            f"tokens: a sign-in named {name} exists already. Choose another name, or"
            f" revoke it first:\n  {packaged.python()} -m pyrsos.gateway.tokens {path}"
            f" revoke {name}",
            file=sys.stderr,
        )
        return 1
    print(token, flush=True)
    told = [
        f"The sign-in token for {name} ({role}) at {config.callsign}, above, is shown"
        " only now: keep it.",
        "With the gateway running:",
        *(f"  {line}" for line in reach(config.api, socket.gethostname())),
        "  Sign in with the token.",
        f"To revoke it: {packaged.python()} -m pyrsos.gateway.tokens {path} revoke {name}",
    ]
    print("\n".join(told), file=sys.stderr)
    return 0


def _revoke(clients: Clients, name: str) -> int:
    if not clients.revoke(name):
        print(f"tokens: no sign-in named {name}", file=sys.stderr)
        return 1
    print(f"Revoked the sign-in token for {name}.", file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
