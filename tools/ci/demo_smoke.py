# SPDX-License-Identifier: AGPL-3.0-or-later
"""Runs the real demo as a user would and checks it works end to end (decision 0067).

    uv run python tools/ci/demo_smoke.py

Starts `python -m pyrsos.demo` with fresh stores, then, through the same HTTP and
WebSocket interfaces a browser uses: both web pages load, both event streams
authenticate and say hello, DEMO1 connects to DEMO2, a message goes from DEMO1 to
DEMO2, DEMO1 reports it Delivered, DEMO2 has it in its inbox exactly once and its
event stream announces message.received. Exits non-zero, saying why, otherwise.
Uses only the standard library and the gateway extra, so it runs the same on
Linux, macOS and Windows.
"""

from __future__ import annotations

import contextlib
import json
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from websockets.sync.client import connect as ws_connect

from pyrsos.gateway.clock import SystemClock

LIMIT_S = 180
CLOCK = SystemClock()  # the real clocks (Guide 6.1)


def now() -> float:
    return CLOCK.monotonic_ms() / 1000


# The demo binds its two ports a few seconds after this script checks them, and a free
# port is not reserved until then. Ports the operating system assigns on its own (port 0,
# outgoing connections) are the likeliest to be taken in between, so the pair comes from
# below the default dynamic ranges (Linux 32768 to 60999, macOS and Windows 49152 to
# 65535; all three can be configured otherwise).
PAIR_FIRST = range(20000, 32767)  # the pair's second port stays below 32768
PAIR_TRIES = 200


def bindable(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def free_pair(rng: random.Random | None = None) -> int:
    """First of two consecutive free ports, both outside the dynamic range."""
    pick = rng or random.Random()
    for _ in range(PAIR_TRIES):
        port = pick.choice(PAIR_FIRST)
        if bindable(port) and bindable(port + 1):
            return port
    raise SystemExit(f"demo smoke: no free pair of ports in {PAIR_TRIES} tries")


def call(port: int, token: str, method: str, path: str, body: Any = None, key: str = "") -> Any:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("Idempotency-Key", key)
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def wait(what: str, check: Any, until: float) -> Any:
    while now() < until:
        try:
            value = check()
        except OSError:
            value = None
        if value:
            return value
        time.sleep(0.5)
    raise SystemExit(f"demo smoke: timed out waiting for {what}")


def tokens_in(lines: list[str]) -> list[str] | None:
    found = [x.split("token: ")[1].strip() for x in lines if "token: " in x]
    return found[:2] if len(found) >= 2 else None


def page_loads(port: int) -> bool:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
        return bool(r.status == 200)


def check(port: int, data: Path, lines: list[str], until: float) -> None:
    tokens = wait("the demo's tokens", lambda: tokens_in(lines), until)
    ports = (port, port + 1)
    for p in ports:  # both pages load
        wait(f"the page on port {p}", lambda p=p: page_loads(p), until)
    with contextlib.ExitStack() as stack:
        check_streams(ports, tokens, stack, until)


def check_streams(
    ports: tuple[int, int], tokens: list[str], stack: contextlib.ExitStack, until: float
) -> None:
    streams = []
    for p, token in zip(ports, tokens, strict=True):  # both event streams authenticate
        ws = stack.enter_context(ws_connect(f"ws://127.0.0.1:{p}/api/v1/events", open_timeout=10))
        ws.send(json.dumps({"token": token}))
        hello = json.loads(ws.recv(timeout=10))
        if hello.get("type") != "hello" or hello.get("role") != "operator":
            raise SystemExit(f"demo smoke: unexpected first event on port {p}: {hello}")
        streams.append(ws)
    (a, b), (ta, tb) = ports, tokens
    call(a, ta, "POST", "/api/v1/sessions", {"peer": "DEMO2"})
    wait(
        "a connected session",
        lambda: any(s["state"] == "connected" for s in call(a, ta, "GET", "/api/v1/sessions")),
        until,
    )
    text = "Καλησπέρα, a message through the demo. Copy?"
    sent = call(a, ta, "POST", "/api/v1/messages", {"to": "DEMO2", "text": text}, key="smoke-1")

    def delivered() -> bool:
        outbox = call(a, ta, "GET", "/api/v1/messages")["outbox"]
        return any(m["uid"] == sent["uid"] and m["state"] == "delivered" for m in outbox)

    wait("Delivered at DEMO1", delivered, until)
    inbox = [m for m in call(b, tb, "GET", "/api/v1/messages")["inbox"] if m["uid"] == sent["uid"]]
    if len(inbox) != 1 or inbox[0]["text"] != text or inbox[0]["from"] != "DEMO1":
        raise SystemExit(f"demo smoke: DEMO2's inbox holds {inbox}")
    while True:  # DEMO2's stream announces it
        try:
            event = json.loads(streams[1].recv(timeout=max(1.0, until - now())))
        except TimeoutError:
            raise SystemExit("demo smoke: DEMO2's stream did not announce the message") from None
        if event.get("type") == "message.received" and event["data"]["uid"] == sent["uid"]:
            break


def main() -> int:
    until = now() + LIMIT_S
    port = free_pair()
    data = Path(tempfile.mkdtemp(prefix="pyrsos-demo-"))
    cmd = [sys.executable, "-u", "-m", "pyrsos.demo", "--data", str(data), "--port", str(port)]
    proc = subprocess.Popen(
        [*cmd, "--fresh"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    lines: list[str] = []

    def read() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)

    threading.Thread(target=read, daemon=True).start()
    try:
        check(port, data, lines, until)
    except BaseException:
        print("".join(lines[-40:]), file=sys.stderr)  # what the demo said
        raise
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
    print("demo smoke: pages, event streams, a session and a message all work")
    return 0


if __name__ == "__main__":
    sys.exit(main())
