# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issuing and revoking API tokens (decision 0054).

    python -m pyrsos.gateway.tokens STATION_FILE add NAME ROLE
    python -m pyrsos.gateway.tokens STATION_FILE revoke NAME

A new token is printed once; only its hash is stored.
"""

from __future__ import annotations

import socket
import sys

from pyrsos.gateway.api.auth import ROLES, new_token, token_hash
from pyrsos.gateway.config import load_config
from pyrsos.gateway.reach import reach
from pyrsos.gateway.store import Store


def main(argv: list[str]) -> int:
    """The token alone goes to standard output, for scripts; what it is for and
    how to use it, to standard error, which the terminal shows too."""
    usage = "usage: tokens STATION_FILE add NAME ROLE | revoke NAME"
    if len(argv) < 3 or argv[1] not in ("add", "revoke"):
        print(usage, file=sys.stderr)
        return 2
    path, name = argv[0], argv[2]
    config = load_config(path)
    with Store(config.store_path) as store:
        if argv[1] == "add":
            if len(argv) != 4 or argv[3] not in ROLES:
                print(f"{usage}\nroles: {', '.join(ROLES)}", file=sys.stderr)
                return 2
            if store.client_by_name(name) is not None:
                print(
                    f"tokens: a sign-in named {name} exists already. Choose another name, or"
                    f" revoke it first:\n  uv run python -m pyrsos.gateway.tokens {path}"
                    f" revoke {name}",
                    file=sys.stderr,
                )
                return 1
            token = new_token()
            store.client_add(name, argv[3], token_hash(token), None)
            print(token, flush=True)
            told = [
                f"The sign-in token for {name} ({argv[3]}) at {config.callsign}, above, is shown"
                " only now: keep it.",
                "With the gateway running:",
                *(f"  {line}" for line in reach(config.api, socket.gethostname())),
                "  Sign in with the token.",
                f"To revoke it: uv run python -m pyrsos.gateway.tokens {path} revoke {name}",
            ]
            print("\n".join(told), file=sys.stderr)
            return 0
        if not store.client_revoke(name):
            print(f"tokens: no sign-in named {name}", file=sys.stderr)
            return 1
        print(f"Revoked the sign-in token for {name}.", file=sys.stderr)
        return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
