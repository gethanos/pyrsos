# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway on the local network (specification 13.2; decision 0146).

It listens on its own computer alone until the operator opens it to the local network, on
the page or in the station file. Without a certificate it then takes connections from
addresses of a local network only, so that nothing goes unencrypted over the internet."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import struct
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pyrsos.gateway.config import ApiConfig, loopback
from pyrsos.gateway.store import Store

EVERY_ADDRESS = "0.0.0.0"
LOCAL = tuple(
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)
SIOCGIFADDR = 0x8915  # Linux: the IPv4 address of an interface


def is_local(address: str) -> bool:
    """An address of this computer or of a local network."""
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in network for network in LOCAL)


def own_addresses() -> list[str]:
    """This computer's IPv4 addresses on local networks, without those of its own bridges
    for containers and virtual machines. Asked of the interfaces, so also offline."""
    return [a for a in _interfaces() if is_local(a) and not loopback(a)]


def _interfaces() -> Iterator[str]:
    if sys.platform == "win32":
        from pyrsos.gateway import windows_network

        yield from windows_network.interfaces()
    if sys.platform == "darwin":
        from pyrsos.gateway import mac_network

        yield from mac_network.interfaces()
    if sys.platform != "linux":
        return
    import fcntl

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for _, name in socket.if_nameindex():
            if Path("/sys/class/net", name, "bridge").exists():
                continue
            try:
                found = fcntl.ioctl(s, SIOCGIFADDR, struct.pack("256s", name.encode()[:15]))
            except OSError:  # it has none
                continue
            yield socket.inet_ntoa(found[20:24])


def _has_no_other(port: int) -> None:
    """Raises OSError if a program listens on this computer alone: macOS would give another
    the port on the network beside it, and the page here would be the first one's."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))


class Network:
    """Where the gateway listens, and the operator's choice of it."""

    def __init__(self, api: ApiConfig, store: Store) -> None:
        self.api, self.store = api, store
        self.changed = asyncio.Event()  # the operator chose: listen anew
        self.open = not loopback(api.listen)  # as it listens now

    @property
    def by_file(self) -> bool:
        """The station file opens it, so the page does not close it."""
        return not loopback(self.api.listen)

    @property
    def encrypted(self) -> bool:
        return self.api.tls_cert is not None

    def choose(self, open_: bool) -> None:
        self.store.set_on_network(open_)
        if open_ != self.open:
            self.changed.set()

    def sockets(self) -> list[socket.socket] | None:
        """Where to listen now; None: where the station file says. Raises OSError if
        another program has the port on the network."""
        self.changed.clear()
        if self.by_file or not self.store.on_network():
            self.open = self.by_file
            return None
        self.open = False
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform == "win32":  # where the other would take a port in use
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if sys.platform == "darwin":
                _has_no_other(self.api.port)
            s.bind((EVERY_ADDRESS, self.api.port))
        except OSError:
            s.close()
            raise
        self.open = True
        return [s]

    def give_up(self) -> None:
        """The port could not be had: this computer alone, until the operator chooses."""
        self.store.set_on_network(False)

    def urls(self) -> list[str]:
        """What another device opens."""
        scheme = "https" if self.encrypted else "http"
        return [f"{scheme}://{a}:{self.api.port}/" for a in own_addresses()] if self.open else []

    def view(self) -> dict[str, Any]:
        return {
            "open": self.open,
            "by_file": self.by_file,
            "encrypted": self.encrypted,
            "urls": self.urls(),
        }


class LocalOnly:
    """Refuses, without TLS, whoever is not on a local network: 403 ``https_required``."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        kind, client = scope["type"], scope.get("client")
        plain = kind in ("http", "websocket") and scope["scheme"] not in ("https", "wss")
        if not plain or (client is not None and is_local(client[0])):
            await self.app(scope, receive, send)
        elif kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            headers = [(b"content-type", b"application/json")]
            await send({"type": "http.response.start", "status": 403, "headers": headers})
            await send({"type": "http.response.body", "body": b'{"detail":"https_required"}'})


__all__ = ["LocalOnly", "Network", "is_local", "own_addresses"]
