# SPDX-License-Identifier: AGPL-3.0-or-later
"""How an operator reaches the gateway's page, as the gateway and its tools say
it: printed on standard output, for the operator at the terminal."""

from __future__ import annotations

from pyrsos.gateway.config import ApiConfig

LOCAL = ("127.0.0.1", "localhost", "::1")


def reach(api: ApiConfig, hostname: str) -> list[str]:
    """Lines naming the page's address and, for a gateway that listens on this
    machine only, the SSH tunnel from another one."""
    scheme = "https" if api.tls_cert is not None else "http"
    if api.listen in LOCAL:
        return [
            f"Open {scheme}://127.0.0.1:{api.port}/ in a browser on this machine.",
            "From another machine, open an SSH tunnel first and use the same address there:",
            f"  ssh -L {api.port}:127.0.0.1:{api.port} {hostname}",
        ]
    return [f"Open {scheme}://{hostname}:{api.port}/ in a browser."]


def token_command(station_file: str, name: str = "NAME") -> str:
    return f"uv run python -m pyrsos.gateway.tokens {station_file} add {name} operator"
