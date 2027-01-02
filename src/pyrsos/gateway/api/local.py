# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether a request comes from the person at the computer the gateway runs on
(decisions 0094 and 0145)."""

from __future__ import annotations

import ipaddress
import os
import sys
from pathlib import Path
from typing import Any

LOOPBACK_NAMES = ("127.0.0.1", "localhost", "[::1]")
PROXY_HEADERS = ("forwarded", "x-forwarded-for", "x-real-ip")
CONNECTIONS = (Path("/proc/net/tcp"), Path("/proc/net/tcp6"))  # Linux: with their owners
ESTABLISHED = "01"

Address = ipaddress.IPv4Address | ipaddress.IPv6Address


def is_loopback(address: str) -> bool:
    """127.0.0.0/8 or ::1, either also written as an IPv4-mapped IPv6 address."""
    try:
        return _plain(address).is_loopback
    except ValueError:
        return False


def _plain(address: str) -> Address:
    ip = ipaddress.ip_address(address)
    mapped = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) else None
    return ip if mapped is None else mapped


def _loopback_host(host: str, port: int | None) -> bool:
    """A loopback host name, with or without a port; with ``port``, only that one."""
    host = host.lower()
    for name in LOOPBACK_NAMES:
        if host == name and port is None:
            return True
        if host.startswith(name + ":"):
            given = host[len(name) + 1 :]
            if given.isdigit() and (port is None or int(given) == port):
                return True
    return False


def refusal(
    scope_client: Any, headers: dict[str, str], port: int, own_scheme: str = "http"
) -> str | None:
    """Why a request is not one from the person at this computer, by decision 0094's
    checks, or None when all hold. ``headers`` has lower-case names; ``port`` is the one
    the gateway serves, by ``own_scheme``."""
    peer = scope_client[0] if scope_client else None
    if peer is None or not is_loopback(peer):
        return f"the connection comes from {peer}, not from this machine"
    host = headers.get("host", "")
    if not _loopback_host(host, None):
        return f"the Host header names {host!r}, not this machine"
    for name in PROXY_HEADERS:
        if name in headers:
            return f"the request carries {name}, so a proxy relayed it"
    origin = headers.get("origin")
    if origin is not None:
        scheme, sep, rest = origin.partition("://")
        if scheme != own_scheme or not sep or not _loopback_host(rest, port):
            return f"the Origin {origin!r} is not this gateway's"
    return None


def not_the_operator(
    caller: tuple[str, int] | None, headers: dict[str, str], port: int, own_scheme: str = "http"
) -> str | None:
    """Why a request is not one from the user the gateway runs as, at this computer, or
    None if it is: that user needs no token (decisions 0145 and 0163)."""
    why = refusal(caller, headers, port, own_scheme)
    if why is None and caller is not None and not of_this_user(caller, port):
        return "the connection belongs to another user of this computer"
    return why


def of_this_user(caller: tuple[str, int], server_port: int) -> bool:
    """Whether the connection from this address and port of this computer belongs to
    the user the gateway runs as. Another user's program, or a proxy that runs as a
    service of its own, is not the operator."""
    if sys.platform == "win32":
        from pyrsos.gateway.api import windows_user

        return windows_user.of_this_user(caller, server_port)
    if sys.platform == "darwin":
        from pyrsos.gateway.api import mac_user

        return mac_user.of_this_user(caller, server_port)
    owners = {
        owner
        for table in CONNECTIONS
        for owner in _owners(table, _plain(caller[0]), caller[1], server_port)
    }
    return owners == {os.getuid()}


def _owners(table: Path, address: Address, port: int, server_port: int) -> list[int]:
    try:
        rows = [line.split() for line in table.read_text(encoding="ascii").splitlines()[1:]]
    except OSError:  # no IPv6 here, or no such file at all: nobody is known
        return []
    return [
        int(row[7])
        for row in rows
        if row[3] == ESTABLISHED
        and _end(row[1]) == (address, port)
        and _end(row[2])[1] == server_port
    ]


def _end(text: str) -> tuple[Address, int]:
    """``0100007F:1F90``: the address in words of the machine's own byte order."""
    address, _, port = text.partition(":")
    raw = bytes.fromhex(address)
    if sys.byteorder == "little":
        raw = b"".join(raw[i : i + 4][::-1] for i in range(0, len(raw), 4))
    return _plain(str(ipaddress.ip_address(raw))), int(port, 16)


__all__ = ["is_loopback", "not_the_operator", "of_this_user", "refusal"]
