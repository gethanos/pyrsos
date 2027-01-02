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

With a ``[modem]`` in the station file (decision 0119) the station's runtime
and its modem on the sound card start after the radio; the card may be missing
or in use, which leaves the modem unavailable, with the reason, until it can be
opened. A station without a modem is a station of its own (decision 0089): no
runtime starts, no discovery or beacon is sent, and nothing is queued for a
modem that does not exist. The API serves the radio, the station's state, setup
and events; sessions and message submissions answer 503
``no_modem_configured``. The radio side authorizes only what the station file
allows: on a radio whose tuner Hamlib can start, a tune the operator asks for (decision
0090), and with a modem the station's bursts, on the frequency the operator chose; while the
dial is elsewhere the station is paused (the PTT test is ``ptt_test.py``).

SIGINT or SIGTERM stops the API, then whatever transmits: the modem falls silent,
PTT is released and read back. Then the sound card, the connection manager and
the radio's port are closed, which drops its lines, and the store is closed.

Started with a station file path where no file exists, the gateway runs in
setup mode instead (decision 0094; ``api/setup_mode.py``): it opens the store
the station file will name, beside it, listens on 127.0.0.1 only on ``--port``
(default 8080), prints the address, and opens no
radio. A file that exists is never replaced: one that does not load refuses
start-up as before. ``--port`` is for setup mode only; a station file names its
own port.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import socket
import sys
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pyrsos.codec.clock import Clock
from pyrsos.codec.frames import QsyCandidate
from pyrsos.gateway import station_setup
from pyrsos.gateway.api.app import Dial, Gateway, create_app
from pyrsos.gateway.api.setup_mode import SetupMode, announce, create_setup_app
from pyrsos.gateway.apps import Apps
from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.config import ApiConfig, GatewayConfig, LogConfig
from pyrsos.gateway.ending import on_signal
from pyrsos.gateway.events import EventBus
from pyrsos.gateway.im import ImService
from pyrsos.gateway.logs import build_info, setup_logging
from pyrsos.gateway.maps import Maps
from pyrsos.gateway.network import LocalOnly, Network
from pyrsos.gateway.newer import Newer
from pyrsos.gateway.newer_apps import NewerApps
from pyrsos.gateway.radio.discovery import Discovery, discover
from pyrsos.gateway.radio.hamlib import Hamlib
from pyrsos.gateway.radio.profiles import load_profiles
from pyrsos.gateway.radio.ptt import RadioPtt
from pyrsos.gateway.radio.station import (
    STATION_CHANNEL,
    StationRadio,
    data_modes,
    opening_refused,
    settings,
    station_policy,
)
from pyrsos.gateway.reach import own_url, reach, token_command
from pyrsos.gateway.record import Record, record_path
from pyrsos.gateway.startup import Started, StartupError, start
from pyrsos.gateway.station_setup import STORE_NAME, remove_stale_temporaries
from pyrsos.gateway.stationapps import station_apps
from pyrsos.gateway.stationport import StationPort
from pyrsos.gateway.store import Store, StoreError
from pyrsos.gateway.txcontrol import Grant, TxDenied

if TYPE_CHECKING:
    from pyrsos.gateway.modem import StationModem

Opens = Callable[[str], None]

SETUP_PORT = 8080
GRACE_S = 3  # for what is under way on the page when the listening ends
SHUTDOWN_S = 5.0  # for a transmission's early end and its readback


class BrokenOff(Exception):
    """A part of the gateway that runs for as long as it does has ended by itself."""

    def __init__(self, part: asyncio.Task[None]) -> None:
        why = None if part.cancelled() else part.exception()
        super().__init__(f"{part.get_name()} of the gateway broke off: {why!r}")
        self.__cause__ = why


@dataclass
class Running:
    """A started gateway: what start-up opened, the radio side and the API's view."""

    started: Started
    radio: StationRadio
    gateway: Gateway
    modem: StationModem | None = None

    async def run(self) -> None:
        """The connection manager, and the station on its modem, until cancelled. The
        radio outlives the modem: a transmission under way is ended first, and PTT
        read back. Neither ever ends by itself: if one does, that is a fault of the
        program, and the other does not go on without it (decision 0156)."""
        radio = asyncio.create_task(self.radio.run(), name="the radio's side")
        modem = None
        if self.modem is not None:
            self.modem.runtime.start()
            modem = asyncio.create_task(self.modem.run(), name="the modem's side")
        both = {radio} if modem is None else {radio, modem}
        try:  # until cancelled, which leaves both running
            ended, _ = await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
            raise BrokenOff(ended.pop())
        finally:
            controller = self.radio.controller
            if modem is not None and controller is not None:
                controller.shut_down()
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(SHUTDOWN_S):
                        while not controller.idle:
                            await asyncio.sleep(0.02)
                modem.cancel()
                await asyncio.gather(modem, return_exceptions=True)
            radio.cancel()
            await asyncio.gather(radio, return_exceptions=True)

    async def close(self) -> None:
        await self.radio.close()  # closing the port drops its lines
        self.started.store.close()


def keep_record(started: Started, events: EventBus, port: StationPort | None) -> None:
    """The station's record, beside its store (decision 0147)."""
    path = record_path(started.config.store_path)
    try:
        record = Record(path, started.config.callsign)
    except OSError as e:
        started.logger.warning("no record of the station: %s", e)
        return
    started.logger.addHandler(record)  # closed with the logger's others
    events.listeners.append(record.event)
    if port is not None:
        port.on_sent, port.on_heard = record.sent, record.heard


async def open_station(
    path: str | Path,
    hamlib: Hamlib | None = None,
    find_devices: Callable[[], Discovery] | None = None,
    clock: Clock | None = None,
    to_stderr: bool = True,
    modem_options: Mapping[str, Any] | None = None,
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
        find = find_devices or (lambda: discover(load_profiles()))
        if config.tuner.kind == "builtin" and not caps.tune:
            raise ValueError(
                f'tuner.kind is "builtin", but Hamlib cannot start the tuner of model'
                f" {r.hamlib_model} (it offers no TUNE operation)"
            )
        policy = station_policy(config, caps.tune)
        station = StationRadio(
            settings(r, caps),
            clock,
            policy,
            modem=config.modem.kind != "none",
            data_modes=data_modes(config.modem.radio_mode, caps),
            refused=lambda: opening_refused(r, caps, find),
            **radio_options,
        )
        opened.append(station)
        return await station.open()

    try:
        started = await start(path, open_radio, clock.monotonic_ms, to_stderr)
    except BaseException:
        for station in opened:
            await station.close()
        raise
    try:
        return _assembled(started, opened[0], clock, modem_options or {})
    except BaseException:
        await opened[0].close()
        started.store.close()
        raise


def _assembled(
    started: Started, station: StationRadio, clock: Clock, modem_options: Mapping[str, Any]
) -> Running:
    """The gateway around the opened radio: its modem, its API's view and its events."""
    controller, log = station.controller, started.logger
    assert controller is not None and station.ptt is not None
    station.faults = started.faults
    if started.inhibited is not None:
        controller.inhibit(started.inhibited)  # start-up's PTT check (spec 13.3)
    controller.unconfirmed = station_setup.UNTESTED and not started.store.untested_confirmed()
    events = EventBus(clock.utc_s, monotonic_ms=clock.monotonic_ms)
    modem, im, apps = None, None, None
    if started.config.modem.kind != "none":
        # Not before: the modem's audio needs NumPy, which other stations do not.
        try:
            from pyrsos.gateway.modem import Codec2Error, StationModem
        except ImportError as e:
            raise StartupError(f"the modem needs the extra 'modem': {e}") from e
        try:
            modem = StationModem(
                started.config,
                clock,
                controller,
                started.faults,
                started.store,
                **modem_options,
            )
        except Codec2Error as e:
            raise StartupError(f"cannot start the modem: {e}") from e
        im = ImService(modem.runtime, started.store, started.config.im_max_text)
        apps = Apps(modem.runtime, started.store)
        apps.place_hz = lambda: station.place_hz
        apps.bring(station_apps())
        modem.port.on_link = events.link_metrics
        modem.port.on_metrics = events.adapter_metrics
        modem.port.move = station.move
        station.transaction = lambda: modem.runtime.moving
        if modem.qsy_off is not None:
            log.warning("%s", modem.qsy_off)
        modem.on_ready = lambda: events.publish("radio.modem_ready", {})
        started.logger.warning(
            "the modem is experimental: until its field tests are complete, use it for testing"
        )
    maps = Maps(started.config.store_path.parent / "maps")
    events.attach(None if modem is None else modem.runtime, im, started.faults, apps, maps)
    if started.config.log.record:
        keep_record(started, events, None if modem is None else modem.port)

    async def use_frequency(dial_hz: int | None, narrow_only: bool) -> str:
        assert modem is not None
        result = await station.use_frequency(dial_hz)
        if result == "ok" and station.works_on_hz is not None:
            modem.port.keep_narrow(narrow_only)
            started.store.set_working_frequency(station.works_on_hz, station.works_in, narrow_only)
            log.info("the radio is in %s for the modem", station.mode or "a mode it cannot say")
        return result

    async def pause(wanted: bool) -> None:
        # A restart does not end a pause. Nothing is sent before the store knows of its
        # end, and a store that fails does not keep it from beginning.
        if wanted:
            controller.holds.add("pause")
        started.store.set_paused(wanted)
        if wanted:
            events.publish("radio.pausing", {})
            await station.pause()
        else:
            station.go_on()
        if station.paused_by_operator == wanted:  # not ended while it waited
            events.publish("radio.paused_by_operator" if wanted else "radio.continued", {})

    async def test_levels(transmit: int | None) -> bool:
        assert modem is not None
        if station.paused:
            raise TxDenied("paused")
        async with station.quiet("levels"):
            return await modem.levels.test(transmit)

    def move(key: int, frequencies_hz: tuple[int, ...]) -> str:
        assert modem is not None
        if station.paused or station.paused_by_operator:
            return "paused"
        candidates = tuple(QsyCandidate(hz, STATION_CHANNEL) for hz in frequencies_hz)
        return modem.move(key, candidates)

    def send_anyway(key: int) -> str:
        assert modem is not None
        if station.paused or station.paused_by_operator:
            return "paused"
        if controller.inhibited is not None or controller.unconfirmed:
            return "inhibited"
        return "ok" if modem.port.send_anyway(key) else "not_calling"

    def confirm_untested() -> None:
        started.store.confirm_untested()
        controller.unconfirmed = False

    version, commit = build_info()
    ptt = station.ptt
    gateway = Gateway(
        started.config,
        None if modem is None else modem.runtime,
        started.store,
        im,
        version,
        commit,
        inhibited=lambda: controller.inhibited,
        unconfirmed=lambda: controller.unconfirmed,
        confirm_untested=confirm_untested,
        events=events,
        apps=apps,
        maps=maps,
        clock=clock,
        radio_answers=lambda: ptt.healthy,
        tune=station.tune if station.can_tune else None,
        stop=controller.emergency_stop,
        recover=controller.recover,
        dial=lambda: Dial(
            station.frequency_hz,
            station.works_on_hz,
            station.paused,
            station.paused_by_operator,
            station.mode,
            station.works_in,
            station.mode_fits,
            modem is not None and modem.port.narrow_only,
            station.session_hz,
        ),
        pause=None if modem is None else pause,
        channel_busy=lambda: modem is not None and controller.channel[0] is True,
        transmitting=lambda: controller.transmitting,
        send_anyway=None if modem is None else send_anyway,
        move=None if modem is None else move,
        can_move=(lambda key: False) if modem is None else modem.can_move,
        levels=None if modem is None else modem.levels,
        test_levels=None if modem is None else test_levels,
        use_frequency=None if modem is None else use_frequency,
        go_back=None if modem is None else station.go_back,
        modem_unavailable=lambda: None if modem is None else modem.unavailable,
        sound_card=(lambda: started.config.audio.input) if modem is None else lambda: modem.card,
        moved_card=lambda: None if modem is None else modem.moved_card,
        use_card=None if modem is None else modem.use_card,
        network=Network(started.config.api, started.store),
        own_callsign=started.callsign,
        newer=Newer(version, started.store, clock.monotonic_ms),
        newer_apps=None if apps is None else NewerApps(apps, clock.monotonic_ms),
    )

    def told(what: str, data: dict[str, Any]) -> None:
        events.publish(what, data)
        frequency = data["frequency_hz"]
        if what == "radio.tune_started":
            log.info("tune started on %d Hz", frequency)
        elif what == "radio.tune_completed":
            # What the radio answered is of use only to who looks into it: it tuned.
            said = f" (the radio's answers: {data['detail']})" if "detail" in data else ""
            log.info("tune completed on %d Hz after %.1f s%s", frequency, data["seconds"], said)
        else:
            detail = f" ({data['detail']})" if "detail" in data else ""
            log.warning("tune failed on %d Hz: %s%s", frequency, data["reason"], detail)

    station.on_tune = told

    def ended(grant: Grant, why: str | None) -> None:
        assert grant.keyed_at is not None and grant.ended_at is not None
        frequency, seconds = grant.request.dial_hz, (grant.ended_at - grant.keyed_at) / 1000
        if why is None:
            log.info("transmitted on %d Hz for %.1f s", frequency, seconds)
        else:
            log.warning("transmission on %d Hz cut after %.1f s: %s", frequency, seconds, why)

    controller.on_ended = ended

    def inhibit(reason: str | None, detail: str) -> None:
        events.publish("radio.transmit", {"state": reason or "ok"})
        if reason is None:
            log.info("transmitting is possible again")
        else:
            log.warning("transmitting is blocked: %s%s", reason, f" ({detail})" if detail else "")

    controller.on_inhibit = inhibit
    if modem is not None:
        port, levels = modem.port, modem.levels

        def working(dial_hz: int | None) -> None:
            port.work_on(dial_hz)
            levels.work(dial_hz is not None)
            if dial_hz is not None and station.session_hz in (None, station.works_on_hz):
                modem.runtime.calls_on(dial_hz)
            where = {"dial_hz": station.frequency_hz, "works_on_hz": station.place_hz}
            if dial_hz is None and station.frequency_hz == station.place_hz:
                log.info("paused: the radio is in %s, not %s", station.mode, station.works_in)
            elif dial_hz is None:
                log.info("paused: the dial is at %(dial_hz)s Hz, not %(works_on_hz)s Hz", where)
            else:
                log.info("working on %d Hz", dial_hz)
            events.publish("radio.paused" if dial_hz is None else "radio.working", where)

        def elsewhere() -> None:
            where = {"dial_hz": station.frequency_hz, "works_on_hz": station.place_hz}
            events.publish("radio.paused", where)

        station.on_working, station.on_elsewhere = working, elsewhere
        port.keep_narrow(started.store.narrow_only())
        if started.store.paused():
            controller.holds.add("pause")
            log.warning("paused: the operator paused the station before it was started again")
        station.work_on(*started.store.working_frequency())
        if station.works_on_hz is None:
            log.info("paused: the operator has not chosen a frequency yet")
        elif station.paused:
            log.info(
                "paused until the radio is on %d Hz%s",
                station.works_on_hz,
                "" if station.works_in is None else f" in {station.works_in}",
            )
    return Running(started, station, gateway, modem)


async def serve_app(
    app: Any,
    api: ApiConfig,
    ends: Sequence[asyncio.Event],
    sockets: list[socket.socket] | None = None,
) -> None:
    """Serves ``app`` until one of ``ends`` is set: on ``sockets``, or where ``api`` says."""
    import uvicorn  # part of the gateway extra

    from pyrsos.gateway.api.app import MAX_BODY

    class Server(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self) -> Iterator[None]:
            yield  # the signals are the gateway's

    server = Server(
        uvicorn.Config(
            LocalOnly(app),
            host=api.listen,
            port=api.port,
            log_config=None,  # the gateway's own logging has them
            log_level="warning",
            ssl_certfile=None if api.tls_cert is None else str(api.tls_cert),
            ssl_keyfile=None if api.tls_key is None else str(api.tls_key),
            proxy_headers=False,  # who calls is who the socket says
            timeout_graceful_shutdown=GRACE_S,
            ws_max_size=MAX_BODY,
        )
    )

    async def stopped(event: asyncio.Event) -> None:
        await event.wait()
        server.should_exit = True

    watches = [asyncio.create_task(stopped(event)) for event in ends]
    try:
        await server.serve(sockets)  # returns once asked to stop
    finally:
        for watch in watches:
            watch.cancel()
        await asyncio.gather(*watches, return_exceptions=True)


def running_note(config: GatewayConfig, hostname: str, urls: Sequence[str] = ()) -> str:
    """What the gateway prints on standard output once it serves: where its page
    is, and how to get a token where it needs one. Printed, never logged."""
    station_file = str(config.source) if config.source is not None else "STATION_FILE"
    lines = [
        f"The Pyrsos gateway for {config.callsign} is running.",
        *(f"  {line}" for line in reach(config.api, hostname)),
        *(f"  On the local network: {url}" for url in urls),
        "  If the page asks for a token, make one in another terminal:",
        f"    {token_command(station_file)}",
        "  Stop the gateway with Ctrl+C, or close its window.",
    ]
    return "\n".join(lines) + "\n"


async def serve(
    running: Running,
    opens: Opens | None = None,
    reopen: Callable[[Path], Awaitable[Running]] = open_station,
) -> int:
    """Until SIGINT or SIGTERM; returns the exit status. A station that gets another callsign
    ends as it would for good, its radio released and closed, and starts anew from its file
    (decision 0175)."""
    path = running.started.config.source
    while (status := await _serve_once(running, opens)) is None:
        assert path is not None
        try:
            running = await reopen(path)
        except StartupError as e:
            print(f"gateway: {e}", file=sys.stderr)
            return 1
        opens = None  # the page is open already
    return status


async def _serve_once(running: Running, opens: Opens | None) -> int | None:
    """The connection manager and the API, until SIGINT or SIGTERM. When the operator opens
    the gateway to the local network, or closes it, only the listening starts again.
    Returns the exit status, 1 when a part of the gateway broke off; None: start anew."""
    config, log = running.started.config, running.started.logger
    api, network = config.api, running.gateway.network
    own = running.gateway.own_callsign
    assert network is not None and own is not None
    manager = asyncio.create_task(running.run())
    log.info(
        "serving on %s:%d; %s",
        api.listen,
        api.port,
        "no modem configured: the radio side only (decision 0089)"
        if running.modem is None
        else f"modem {running.started.config.modem.kind}",
    )
    app, ended, told, anew = create_app(running.gateway), asyncio.Event(), False, False
    manager.add_done_callback(lambda _: ended.set())  # broken off: it ends as a whole

    async def end_the_radio_side() -> None:
        """At once, and not after the pages are closed: a system that ends the program
        waits some seconds only, and a transmission has to be over by then."""
        await ended.wait()
        log.info("ending")
        manager.cancel()

    ending = asyncio.create_task(end_the_radio_side())
    try:
        with on_signal(ended):
            while not (ended.is_set() or anew):
                try:
                    sockets = network.sockets()
                except OSError as e:
                    log.error("not opened to the local network: port %d: %s", api.port, e)
                    network.give_up()
                    continue
                log.info("open to the local network: %s", "yes" if network.open else "no")
                if not told:
                    note = running_note(config, socket.gethostname(), network.urls())
                    print(note, flush=True)
                    told = True
                    if opens is not None:
                        opens(own_url(api))
                await serve_app(app, api, (ended, network.changed, own.changed), sockets)
                anew = own.changed.is_set() and not ended.is_set()
    finally:
        ended.set()
        await ending  # it cancels the radio's side once: a second time would cut its end short
        (result,) = await asyncio.gather(manager, return_exceptions=True)
        broken = isinstance(result, Exception)
        if broken:
            log.error("%s", result, exc_info=result)
        await running.close()
        log.info("stopped; the radio's port is closed")
    return None if anew and not broken else int(broken)


async def setup_mode(path: Path, port: int, opens: Opens | None = None) -> int:
    """Setup mode until SIGINT or SIGTERM, or until a station file is saved
    (decision 0094); then the gateway runs from that file on the same port, or
    ends with status 1 when its start-up refuses it."""
    log = setup_logging(LogConfig())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        store = Store(path.parent / STORE_NAME)
    except (OSError, StoreError) as e:
        print(f"gateway: setup mode cannot open the store beside {path}: {e}", file=sys.stderr)
        return 1
    setup = SetupMode(store, port, station_file=path, start=open_station)
    try:
        log.info("setup mode on 127.0.0.1:%d: no station file at %s (decision 0094)", port, path)
        print(announce(setup, socket.gethostname(), str(path)), flush=True)
        if opens is not None:
            opens(own_url(ApiConfig("127.0.0.1", port)))
        ended = asyncio.Event()
        with on_signal(ended):
            api = ApiConfig("127.0.0.1", port)
            await serve_app(create_setup_app(setup), api, (ended, setup.finished))
    finally:
        store.close()
    if setup.running is not None:
        return await serve(setup.running)
    if setup.refused is not None:
        print(f"gateway: {setup.refused}", file=sys.stderr)
        return 1
    log.info("setup mode stopped")
    return 0


async def run(path: str | Path, port: int = SETUP_PORT, opens: Opens | None = None) -> int:
    """``opens`` gets the address of the page when the gateway begins to serve it."""
    path = Path(path)
    for leftover in remove_stale_temporaries(path):
        print(f"gateway: removed {leftover}, left by a save that did not finish", file=sys.stderr)
    if not (path.exists() or path.is_symlink()):
        return await setup_mode(path, port, opens)
    try:
        running = await open_station(path)
    except StartupError as e:
        print(f"gateway: {e}", file=sys.stderr)
        return 1
    return await serve(running, opens)


def main(argv: Sequence[str]) -> int:
    p = argparse.ArgumentParser(
        prog="python -m pyrsos.gateway",
        description="The Pyrsos gateway for a real station (Guide 4.1, T5.8).",
    )
    p.add_argument(
        "station_file",
        nargs="?",
        default="station.toml",
        help="the station file; where it does not exist yet, setup mode (default: station.toml)",
    )
    p.add_argument(
        "--port",
        type=int,
        help=f"setup mode only (no station file yet): the port on 127.0.0.1, default {SETUP_PORT}",
    )
    args = p.parse_args(list(argv))
    path = Path(args.station_file)
    if args.port is not None:
        if path.exists() or path.is_symlink():
            p.error("--port is for setup mode only; the station file names its own port")
        if not 1 <= args.port <= 65535:
            p.error("--port must be between 1 and 65535")
    return asyncio.run(run(path, args.port or SETUP_PORT))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
