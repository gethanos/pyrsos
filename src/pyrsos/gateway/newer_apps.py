# SPDX-License-Identifier: AGPL-3.0-or-later
"""Newer files of the apps that an operator added (decision 0181).

An app may name the address of its newest file. Once the operator has allowed it for that app,
the gateway gets the file from there, with the looks for a newer Pyrsos (``newer.py``). It says
nothing about the station, and replaces an app only when the operator says so. An app that comes
with the gateway is renewed with it and is not looked for."""

from __future__ import annotations

import asyncio
import hashlib
import http.client
import ipaddress
import logging
import socket
import ssl
import urllib.parse
from collections.abc import Callable

from pyrsos.gateway.appfile import FILE_MAX, AppFile, NotAnApp, is_address, read_app
from pyrsos.gateway.apps import AppRefused, Apps
from pyrsos.gateway.newer import AGAIN_MS, DAY_MS
from pyrsos.gateway.store import StoredApp

log = logging.getLogger("pyrsos.gateway")

WAIT_S = 10
HOPS = 4  # addresses that one look may lead through
REDIRECTS = (301, 302, 303, 307, 308)


class _Outside(http.client.HTTPSConnection):
    """Speaks with a computer on the internet only. An app names the address, so without this it
    could make the gateway ask a device of the operator's own network."""

    def connect(self) -> None:
        sock = socket.create_connection((self.host, self.port), self.timeout)
        try:
            at = ipaddress.ip_address(str(sock.getpeername()[0]).partition("%")[0])
            if isinstance(at, ipaddress.IPv6Address) and at.ipv4_mapped:
                at = at.ipv4_mapped
            if not at.is_global:
                raise OSError(f"{self.host} is not on the internet")
            self.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def fetch(address: str) -> bytes:
    """What is at ``address``, or OSError. Blocks for some seconds: not for the event loop."""
    for _ in range(HOPS):
        if not is_address(address):
            raise OSError("it leads to an address that is not taken")
        at = urllib.parse.urlsplit(address)
        connection = _Outside(at.netloc, timeout=WAIT_S)
        try:
            path = (at.path or "/") + (f"?{at.query}" if at.query else "")
            connection.request("GET", path, headers={"User-Agent": "pyrsos"})
            answer = connection.getresponse()
            if answer.status == 200:
                return answer.read(FILE_MAX + 1)  # one more than an app may have
            if answer.status not in REDIRECTS:
                raise OSError(f"{at.netloc} answered {answer.status}")
            address = urllib.parse.urljoin(address, answer.getheader("Location", ""))
        except http.client.HTTPException as e:
            raise OSError(f"{type(e).__name__}: {e}") from None
        finally:
            connection.close()
    raise OSError("it leads through too many addresses")


def host_of(address: str) -> str:
    return urllib.parse.urlsplit(address).netloc.lower()


def digest_of(file: AppFile) -> str:
    """Names the file that an operator saw, so that he gets no other."""
    return hashlib.sha256(file.page.encode()).hexdigest()


class NewerApps:
    def __init__(
        self, apps: Apps, now_ms: Callable[[], int], ask: Callable[[str], bytes] = fetch
    ) -> None:
        self._apps, self._now, self._ask = apps, now_ms, ask
        self._found: dict[int, tuple[str, AppFile]] = {}  # and where
        self._due: dict[int, int] = {}  # when the next look of the day is
        self._one = asyncio.Lock()

    def newer(self, app: StoredApp) -> AppFile | None:
        """The file found at the app's address, if it is not the one that is here."""
        address, file = self._found.get(app.id, (None, None))
        if file is None or not self._may(app) or address != app.address:
            return None
        return None if self._apps.store.app_page(app.id) == file.page else file

    async def look(self) -> None:
        async with self._one:
            await self._look([a for a in self._apps.all() if self._may(a)])

    async def look_if_due(self) -> None:
        """The looks of the day, unless the operator has turned them off."""
        async with self._one:
            if self._apps.store.looks_daily():
                now = self._now()
                apps = [a for a in self._apps.all() if self._may(a)]
                await self._look([a for a in apps if self._due.get(a.id, now) <= now])

    async def allow(self, number: int, looks: bool) -> StoredApp:
        """The operator lets the gateway look at the app's address, which it then does, or no
        longer lets it."""
        app = self._apps.get(number)
        if looks and (app.ours or app.address is None):
            raise AppRefused("no_address")
        self._apps.store.app_looks(number, looks)
        self._apps.changed(number)
        if looks:
            async with self._one:
                await self._look([self._apps.get(number)])
        return self._apps.get(number)

    def update(self, number: int, digest: str) -> StoredApp:
        """Replaces the app by the file that was found, if it is the one the operator saw."""
        file = self.newer(self._apps.get(number))
        if file is None or digest_of(file) != digest:
            raise AppRefused("nothing_newer")
        return self._apps.add(file, update=True)

    @staticmethod
    def _may(app: StoredApp) -> bool:
        return app.looks and app.address is not None and not app.ours

    async def _look(self, apps: list[StoredApp]) -> None:
        await asyncio.gather(*(self._look_at(a) for a in apps))

    async def _look_at(self, app: StoredApp) -> None:
        assert app.address is not None
        wait = AGAIN_MS
        try:
            file = read_app(await asyncio.to_thread(self._ask, app.address))
            if file.identity != app.identity:
                raise NotAnApp("it is another app")
            before = self._found.get(app.id)
            self._found[app.id] = app.address, file
            wait = DAY_MS
            if before != self._found[app.id]:
                self._apps.changed(app.id)
        except (OSError, NotAnApp) as e:  # no fault of the station
            log.info("no newer file of the app %r from %s: %s", app.name, host_of(app.address), e)
        self._due[app.id] = self._now() + wait
