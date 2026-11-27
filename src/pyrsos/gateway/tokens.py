# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issuing and revoking API tokens (decision 0054).

    python -m pyrsos.gateway.tokens STATION_FILE add NAME ROLE
    python -m pyrsos.gateway.tokens STATION_FILE revoke NAME

A new token is printed once; only its hash is stored.
"""

from __future__ import annotations

import sys

from pyrsos.gateway.api.auth import ROLES, new_token, token_hash
from pyrsos.gateway.config import load_config
from pyrsos.gateway.store import Store


def main(argv: list[str]) -> int:
    usage = "usage: tokens STATION_FILE add NAME ROLE | revoke NAME"
    if len(argv) < 3 or argv[1] not in ("add", "revoke"):
        print(usage, file=sys.stderr)
        return 2
    config = load_config(argv[0])
    with Store(config.store_path) as store:
        if argv[1] == "add":
            if len(argv) != 4 or argv[3] not in ROLES:
                print(f"{usage}\nroles: {', '.join(ROLES)}", file=sys.stderr)
                return 2
            token = new_token()
            store.client_add(argv[2], argv[3], token_hash(token), None)
            print(token)
            return 0
        if not store.client_revoke(argv[2]):
            print(f"no client named {argv[2]}", file=sys.stderr)
            return 1
        return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
