# SPDX-License-Identifier: AGPL-3.0-or-later
"""How an operator reaches the gateway's page, as the gateway and its tools say
it: printed on standard output, for the operator at the terminal."""

from __future__ import annotations

from pyrsos.gateway import packaged
from pyrsos.gateway.config import ApiConfig, loopback

WILDCARD = ("", "0.0.0.0", "::")  # every address of this machine


def reach(api: ApiConfig, hostname: str) -> list[str]:
    """Lines naming the page's address: on this machine only, its own address
    and the SSH tunnel from another machine; on every address, the machine's
    name; on one address, that address."""
    scheme = "https" if api.tls_cert is not None else "http"
    if loopback(api.listen):
        host = _in_url(api.listen)
        return [
            f"Open {scheme}://{host}:{api.port}/ in a browser on this machine.",
            "From another machine, open an SSH tunnel first and use the same address there:",
            f"  ssh -L {api.port}:{host}:{api.port} {hostname}",
        ]
    host = hostname if api.listen in WILDCARD else _in_url(api.listen)
    return [f"Open {scheme}://{host}:{api.port}/ in a browser."]


def own_url(api: ApiConfig) -> str:
    """The page's address in a browser on this machine."""
    scheme = "https" if api.tls_cert is not None else "http"
    host = "127.0.0.1" if api.listen in WILDCARD else _in_url(api.listen)
    return f"{scheme}://{host}:{api.port}/"


def _in_url(host: str) -> str:
    return f"[{host}]" if ":" in host else host


def token_command(station_file: str, name: str = "NAME") -> str:
    if " " in station_file:
        station_file = f'"{station_file}"'
    return f"{packaged.python()} -m pyrsos.gateway.tokens {station_file} add {name} operator"
