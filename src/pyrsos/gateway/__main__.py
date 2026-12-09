# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway for a real station (T5.8; decision 0089).

    uv run --extra gateway python -m pyrsos.gateway STATION_FILE

It runs next to the radio, in this order:

1. start-up (``startup.py``): the whole station file checked, logging, the
   store, then the radio opened through the station's radio side
   (``StationRadio``) once decision 0085's rule allows its port to be opened,
   PTT released and verified, and the radio checked; a PTT that is not
   verified, or a radio that does not answer, leaves the gateway running with
   transmission inhibited;
2. the connection manager, which watches the radio and recovers it;
3. the API on the station file's address, with the web interface and events.

No modem comes before M7, and a station without one is a station of its own
(decision 0089): no runtime starts, no discovery or beacon is sent, and nothing
is queued for a modem that does not exist. The API serves the radio, the
station's state, setup and events; sessions and message submissions answer
503 ``no_modem_configured``. The radio side authorizes only what the station
file allows: with a built-in tuner, a tune the operator asks for, within the
tuner's bands (decision 0090); nothing else keys the radio before a modem (the
PTT test is ``ptt_test.py``).

SIGINT or SIGTERM stops the API, then the connection manager; the radio's port
is closed, which drops its lines, and the store is closed.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import signal
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyrsos.codec.clock import Clock
from pyrsos.gateway.api.app import Gateway, create_app
from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.config import GatewayConfig
from pyrsos.gateway.events import EventBus
from pyrsos.gateway.logs import build_info
from pyrsos.gateway.radio.discovery import Discovery, discover
from pyrsos.gateway.radio.hamlib import Hamlib
from pyrsos.gateway.radio.profiles import load_profiles
from pyrsos.gateway.radio.ptt import RadioPtt
from pyrsos.gateway.radio.station import (
    StationRadio,
    opening_refused,
    settings,
    station_policy,
)
from pyrsos.gateway.startup import Started, StartupError, start


@dataclass
class Running:
    """A started gateway: what start-up opened, the radio side and the API's view."""

    started: Started
    radio: StationRadio
    gateway: Gateway

    async def close(self) -> None:
        await self.radio.close()  # closing the port drops its lines
        self.started.store.close()


async def open_station(
    path: str | Path,
    hamlib: Hamlib | None = None,
    find_devices: Callable[[], Discovery] | None = None,
    clock: Clock | None = None,
    to_stderr: bool = True,
    **radio_options: Any,
) -> Running:
    """Start-up on the real radio; raises StartupError when the gateway cannot
    start. Whatever ends start-up early, a failure or a cancellation such as
    Ctrl-C, closes the radio it opened."""
    clock = clock or SystemClock()
    opened: list[StationRadio] = []

    async def open_radio(config: GatewayConfig) -> RadioPtt:
        r = config.radio
        if r.kind != "rigctld" or r.hamlib_model is None or r.serial is None:
            raise ValueError(
                'the gateway runs a radio opened through rigctld; radio.kind = "sim" is the demo\'s'
            )
        caps = (hamlib or Hamlib()).caps(r.hamlib_model)
        found = (find_devices or (lambda: discover(load_profiles())))()
        refused = opening_refused(r, caps, found)
        if refused is not None:
            raise ValueError(refused)
        if config.tuner.kind == "builtin" and not caps.tune:
            raise ValueError(
                f'tuner.kind is "builtin", but Hamlib cannot start the tuner of model'
                f" {r.hamlib_model} (it offers no TUNE operation)"
            )
        policy = station_policy(config)  # tunes within the tuner's bands (decision 0090)
        station = StationRadio(settings(r, caps), clock, policy, **radio_options)
        opened.append(station)
        return await station.open()

    try:
        started = await start(path, open_radio, clock.monotonic_ms, to_stderr)
    except BaseException:
        for station in opened:
            await station.close()
        raise
    station = opened[0]
    controller = station.controller
    assert controller is not None and station.ptt is not None
    station.faults = started.faults
    if started.inhibited is not None:
        controller.inhibit(started.inhibited)  # start-up's PTT check (spec 13.3)
    events = EventBus(clock.utc_s, monotonic_ms=clock.monotonic_ms)
    events.attach(None, None, started.faults)
    version, commit = build_info()
    ptt = station.ptt
    gateway = Gateway(
        started.config,
        None,
        started.store,
        None,
        version,
        commit,
        inhibited=lambda: controller.inhibited,
        events=events,
        clock=clock,
        radio_answers=lambda: ptt.healthy,
        tune=station.tune if started.config.tuner.kind == "builtin" else None,
    )
    log = started.logger

    def told(what: str, data: dict[str, Any]) -> None:
        events.publish(what, data)
        frequency = data["frequency_hz"]
        if what == "radio.tune_started":
            log.info("tune started on %d Hz", frequency)
        elif what == "radio.tune_completed":
            if "detail" in data:
                log.warning("tune on %d Hz: %s", frequency, data["detail"])
            log.info("tune completed on %d Hz after %.1f s", frequency, data["seconds"])
        else:
            detail = f" ({data['detail']})" if "detail" in data else ""
            log.warning("tune failed on %d Hz: %s%s", frequency, data["reason"], detail)

    station.on_tune = told
    return Running(started, station, gateway)


async def serve(running: Running) -> None:
    """The connection manager and the API, until SIGINT or SIGTERM. The gateway
    takes the signals itself, so that its own shutdown always runs: the web
    server's handling of them differs between its versions."""
    import uvicorn  # part of the gateway extra

    class Server(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self) -> Iterator[None]:
            yield  # the signals are the gateway's (below)

    api = running.started.config.api
    server = Server(
        uvicorn.Config(
            create_app(running.gateway),
            host=api.listen,
            port=api.port,
            log_level="warning",
            ssl_certfile=None if api.tls_cert is None else str(api.tls_cert),
            ssl_keyfile=None if api.tls_key is None else str(api.tls_key),
        )
    )
    log = running.started.logger
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, lambda: setattr(server, "should_exit", True))
    manager = asyncio.create_task(running.radio.run())
    log.info(
        "serving on %s:%d; no modem configured: the radio side only (decision 0089)",
        api.listen,
        api.port,
    )
    try:
        await server.serve()  # returns once a signal asked it to stop
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)
        manager.cancel()
        await asyncio.gather(manager, return_exceptions=True)
        await running.close()
        log.info("stopped; the radio's port is closed")


async def run(path: str | Path) -> int:
    try:
        running = await open_station(path)
    except StartupError as e:
        print(f"gateway: {e}", file=sys.stderr)
        return 1
    await serve(running)
    return 0


def main(argv: Sequence[str]) -> int:
    p = argparse.ArgumentParser(
        prog="python -m pyrsos.gateway",
        description="The Pyrsos gateway for a real station (Guide 4.1, T5.8).",
    )
    p.add_argument("station_file", nargs="?", default="station.toml")
    args = p.parse_args(list(argv))
    return asyncio.run(run(args.station_file))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
