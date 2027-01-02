# SPDX-License-Identifier: AGPL-3.0-or-later
"""Two Pyrsos gateways on one machine, linked by the simulator (T5.7; decision 0059).

    uv run --extra gateway python -m pyrsos.demo [--data DIR] [--loss 0.1]

Each station has its own store, runtime, Pyrsos-IM and web interface on its own
port (http://127.0.0.1:8081 and :8082 by default). The simulator runs in real
time; nothing is transmitted and no radio is used. An example app, a weather report, is on
at both, beside the apps of every gateway. On start the demo prints a
sign-in token for each station's operator; open both addresses in two browser
windows and talk from one to the other.
"""

from __future__ import annotations

import argparse
import asyncio
import secrets
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from pyrsos.codec import ProfileRef
from pyrsos.codec.registry import Capability
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.demo.simstation import RuntimeStation, runtime_station
from pyrsos.gateway.api.app import MAX_BODY, Gateway, create_app
from pyrsos.gateway.api.auth import new_token, token_hash
from pyrsos.gateway.appfile import read_app
from pyrsos.gateway.apps import Apps
from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.config import GatewayConfig, RadioConfig
from pyrsos.gateway.events import EventBus
from pyrsos.gateway.im import PYRSOS_IM, ImService
from pyrsos.gateway.logs import build_info
from pyrsos.gateway.maps import Maps
from pyrsos.gateway.stationapps import station_apps
from pyrsos.gateway.store import Store
from pyrsos.sim import Simulation
from pyrsos.sim.channel import PathModel
from pyrsos.state import AppSupport, BeaconConfig, StationConfig
from pyrsos.transport.runtime import Priority, RuntimeConfig

SIM_PROFILE = ProfileRef(0x8001, 1)  # Pyrsos-SIM (Appendix A)
CALLS = ("DEMO1", "DEMO2")  # not the format of any real callsign
PLACES = {"DEMO1": "KN10", "DEMO2": "JO62"}  # Maidenhead locators
STEP_S = 0.05  # how often the simulator catches up with real time
WARM_UP_MS = 125_000  # past the discovery silence after start-up (spec 4.4)


@dataclass
class DemoStation:
    call: str
    station: RuntimeStation
    store: Store
    im: ImService
    events: EventBus
    gateway: Gateway
    token: str


CAPABILITIES = Capability.DATAGRAM | Capability.PACKED_RECORDS


def station_config(call: str) -> RuntimeConfig:
    station = StationConfig(call, (SIM_PROFILE,), CAPABILITIES, 20_000, 64)
    # Beacons on, so each station appears in the other's list of stations heard.
    beacon = BeaconConfig(call, CAPABILITIES, 1, (LinkProfiles((SIM_PROFILE,)),))
    return RuntimeConfig(
        station,
        (AppSupport(PYRSOS_IM),),
        priorities={PYRSOS_IM: Priority.INTERACTIVE},  # before the records of apps
        auto_accept=True,
        beacon=beacon,
        beacons_on=True,
    )


def store_files(data: Path, call: str) -> list[Path]:
    """The demo's own files for one station: its store and SQLite's companions."""
    base = data / f"{call.lower()}.sqlite3"
    return [base, base.with_name(base.name + "-wal"), base.with_name(base.name + "-shm")]


def reset(data: Path) -> int:
    """Removes the demo's own store files in ``data``, and nothing else; returns
    how many it removed."""
    removed = 0
    for call in CALLS:
        for path in store_files(data, call):
            if path.is_file():
                path.unlink()
                removed += 1
    return removed


def add_example(apps: Apps, new: bool) -> None:
    """The example app: on in a ``new`` store, and brought up to date in one that has it. An
    operator who removed it does not get it again."""
    file = read_app(resources.files("pyrsos.demo").joinpath("weather-report.html").read_bytes())
    here = next((a for a in apps.all() if a.identity == file.identity), None)
    if here is None and new:
        apps.turn(apps.add(file).id, True)
    elif here is not None and here.release != file.release and not here.records:
        apps.add(file, update=True)


def build(
    data: Path, seed: int, loss: float, utc_s: int | None = None
) -> tuple[Simulation, list[DemoStation]]:
    """The two stations, ready to start; the simulator has not run yet."""
    data.mkdir(parents=True, exist_ok=True)
    sim = Simulation(
        seed, PathModel(loss=loss, snr_spread_db=3.0)
    )  # the modem measures SNR per burst
    version, commit = build_info()
    stations, maps = [], Maps(data / "maps")  # one folder for both
    for call in CALLS:
        new = not store_files(data, call)[0].is_file()
        store = Store(data / f"{call.lower()}.sqlite3")
        # The warm-up below moves the simulated clocks on by WARM_UP_MS at once, so
        # they start that much in the past and show real time after it.
        utc_base = None if utc_s is None else utc_s - WARM_UP_MS // 1000
        adapter_station = runtime_station(
            sim, station_config(call), half_store=store, utc_base_s=utc_base
        )
        runtime = adapter_station.runtime
        # Message UIDs come from the secure generator (spec 10.2), never from the
        # seed: the stores outlive a run, and a seeded sequence would hand a new
        # message the UID of one an earlier run already sent (decision 0082).
        im = ImService(runtime, store)
        events = EventBus(runtime.clock.utc_s, monotonic_ms=runtime.clock.monotonic_ms)
        apps = Apps(runtime, store)
        add_example(apps, new)
        apps.bring(station_apps())
        if new:
            store.set_locator(PLACES[call])
        events.attach(runtime, im, apps=apps, maps=maps)
        adapter_station.port.on_link = events.link_metrics
        adapter_station.port.on_metrics = events.adapter_metrics
        config = GatewayConfig(
            call, RadioConfig("sim", "Pyrsos-SIM"), data / f"{call.lower()}.sqlite3"
        )
        gateway = Gateway(
            config, runtime, store, im, version, commit, events=events, apps=apps, maps=maps
        )
        store.client_revoke_prefix("demo operator")  # a new token every run
        token = new_token()
        store.client_add(
            f"demo operator {secrets.token_hex(4)}", "operator", token_hash(token), None
        )
        stations.append(DemoStation(call, adapter_station, store, im, events, gateway, token))
    return sim, stations


async def run_realtime(sim: Simulation, stop: asyncio.Event, clock: SystemClock) -> None:
    """Advances the simulator to keep up with the real monotonic clock."""
    started, base = clock.monotonic_ms(), sim.now_ms
    while not stop.is_set():
        sim.run(until_ms=base + clock.monotonic_ms() - started)
        await asyncio.sleep(STEP_S)


async def main(argv: list[str] | None = None) -> None:
    import uvicorn  # part of the gateway extra

    parser = argparse.ArgumentParser(
        prog="python -m pyrsos.demo",
        description="Two Pyrsos gateways on one machine, linked by the simulator.",
    )
    parser.add_argument(
        "--data", type=Path, default=Path("pyrsos-demo"), help="where the stores live"
    )
    parser.add_argument(
        "--port", type=int, default=8081, help="the first station's port; the second uses the next"
    )
    parser.add_argument("--loss", type=float, default=0.0, help="share of bursts lost, 0 to 0.5")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument(
        "--fresh", action="store_true", help="start with empty stores (removes only the demo's own)"
    )
    args = parser.parse_args(argv)
    if not 0.0 <= args.loss <= 0.5:
        parser.error("--loss must be 0 to 0.5")
    clock = SystemClock()
    data = args.data.resolve()
    if args.fresh:
        reset(data)
    earlier = any(store_files(data, call)[0].is_file() for call in CALLS)
    sim, stations = build(data, args.seed, args.loss, clock.utc_s())
    for s in stations:
        s.station.runtime.start()
    # A station keeps silent on discovery for two minutes after it starts (4.4);
    # the demo lets that pass in simulated time at once.
    sim.run(until_ms=sim.now_ms + WARM_UP_MS)
    print("\nPyrsos demo: two gateways, linked by the Pyrsos simulator. Nothing is transmitted.")
    if earlier:
        print(f"Stores in {data}: reopened, with the conversations of earlier runs.")
        print("Start with --fresh to begin with empty ones.\n")
    else:
        print(f"Stores in {data}: new.\n")
    servers = []
    for n, s in enumerate(stations):
        port = args.port + n
        print(f"  {s.call}: http://127.0.0.1:{port}\n    token: {s.token}\n")
        config = uvicorn.Config(
            create_app(s.gateway),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            ws_max_size=MAX_BODY,
        )
        servers.append(uvicorn.Server(config))
    print("Open both addresses in a browser here, connect one station to the other")
    print("and send a message. Messages written before a session opens wait for it.")
    print("If a page asks for a token, it is the one above.\n")
    stop = asyncio.Event()
    ticking = asyncio.create_task(run_realtime(sim, stop, clock))
    try:
        await asyncio.gather(*(server.serve() for server in servers))
    finally:
        stop.set()
        await ticking
        for s in stations:
            s.store.close()


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(main())
