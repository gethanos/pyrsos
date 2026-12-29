# SPDX-License-Identifier: AGPL-3.0-or-later
"""The PTT test: keys the radio into a dummy load for a few seconds and checks
that PTT releases (Guide 4.1; T5.8; decision 0089).

    python -m pyrsos.gateway.ptt_test STATION_FILE [--seconds N] [--load-connected]

The setup wizard offers it once it has written the station file; on its own it
tests the station file the gateway will use. It runs on the station's radio
side exactly as the gateway does (``StationRadio``): the gateway's own port,
the radio's PTT and the transmit controller, with the connection manager
watching the radio while it transmits. Nothing here keys the radio except a
grant of the controller.

1. The station file is read as the gateway reads it; the radio must be one the
   gateway opens through ``rigctld``, keyed by CAT, RTS or DTR.
2. A model that keeps RTS high while its port is open is opened only as the
   gateway would open it (decision 0085, point 12).
3. The operator types that a dummy load is connected; there is no default, and
   ``--load-connected`` states it for a script.
4. The radio is opened and its frequency read; the operator types that it may
   transmit there for the test's seconds, at most ten.
5. The controller grants the test that frequency and its passband alone, for
   its seconds, with its watchdog; a port lost while keyed drops PTT at once.
6. PTT is unkeyed and read back as after every transmission (decision 0088).

Interrupted while keyed (Ctrl-C), the controller drops PTT by the most direct
path and the port is closed. The exit status is 0 only when PTT read back
released. What the radio does is what counts: watch its transmit indicator.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from pyrsos.codec.clock import Clock
from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.config import ConfigError, GatewayConfig, load_config
from pyrsos.gateway.radio.discovery import Discovery, discover
from pyrsos.gateway.radio.hamlib import Hamlib, HamlibError
from pyrsos.gateway.radio.profiles import load_profiles
from pyrsos.gateway.radio.rigctld import RigctldError
from pyrsos.gateway.radio.station import (
    StationRadio,
    authorizes_nothing,
    opening_refused,
    settings,
)
from pyrsos.gateway.setup import SetupError, Terminal, Ui, yes_no
from pyrsos.gateway.station_setup import DUMMY_LOAD_CONFIRMATION
from pyrsos.gateway.txcontrol import DutyCycle, TxDenied, TxPolicy, TxRequest

MAX_SECONDS = 10
TEST_CARRIER = -1  # the test's own channel profile: no profile of the registry
PASSBAND_HZ = (0, 3000)  # the audio passband above the dial, as any burst names its own


def policy(frequency_hz: int, seconds: int) -> TxPolicy:
    """The test, on the frequency the operator confirmed and its passband alone,
    for its seconds."""
    edges = (frequency_hz + PASSBAND_HZ[0], frequency_hz + PASSBAND_HZ[1])
    return TxPolicy(
        frozenset({TEST_CARRIER}), {TEST_CARRIER: (edges,)}, DutyCycle(seconds * 1000, 1.0)
    )


async def ptt_test(
    config: GatewayConfig,
    ui: Ui,
    seconds: int,
    load_connected: bool = False,
    hamlib: Hamlib | None = None,
    find_devices: Callable[[], Discovery] | None = None,
    clock: Clock | None = None,
    confirm: Callable[[int, int], bool] | None = None,
    **radio: Any,
) -> bool:
    """Runs the test; True only when PTT read back released. Raises SetupError
    when it stops before keying. ``confirm(frequency_hz, seconds)`` is the
    operator's confirmation that the radio may transmit on the frequency it is
    on; by default it is asked on ``ui``, and setup in the browser gives the
    frequency the operator confirmed there (decision 0094)."""
    if not 1 <= seconds <= MAX_SECONDS:
        raise SetupError(f"the PTT test lasts 1 to {MAX_SECONDS} seconds")
    r = config.radio
    if r.kind != "rigctld" or r.hamlib_model is None or r.serial is None:
        raise SetupError("the PTT test needs a radio the gateway opens through rigctld")
    if r.ptt not in ("cat", "rts", "dtr"):
        raise SetupError(f"PTT by {r.ptt} cannot be keyed or read back by the gateway")
    try:
        caps = (hamlib or Hamlib()).caps(r.hamlib_model)
    except HamlibError as e:
        raise SetupError(str(e)) from None
    refused = opening_refused(r, caps, (find_devices or (lambda: discover(load_profiles())))())
    if refused is not None:
        raise SetupError(refused)
    name = r.profile.name if r.profile is not None else f"Hamlib model {r.hamlib_model}"
    ui.say(f"PTT test: {name}, PTT by {r.ptt.upper()}, port {r.serial.id}.")
    ui.say(f"  {DUMMY_LOAD_CONFIRMATION.why}")
    if load_connected:
        ui.say("  Dummy load: connected, as stated.")
    elif not yes_no(ui, DUMMY_LOAD_CONFIRMATION.question, None):
        raise SetupError("no dummy load: the radio was not opened")
    station = StationRadio(settings(r, caps), clock or SystemClock(), authorizes_nothing(), **radio)
    try:
        try:
            ptt = await station.open()
        except RigctldError as e:
            raise SetupError(f"the radio cannot be opened: {e}") from None
        if not ptt.healthy:
            raise SetupError("the radio does not answer: nothing was transmitted")
        return await _keyed(station, ui, seconds, confirm or asked_on(ui))
    finally:
        await station.close()  # however it ends; closing the port lowers its lines


def asked_on(ui: Ui) -> Callable[[int, int], bool]:
    """The operator's confirmation, typed on ``ui``: no default."""
    return lambda hz, seconds: yes_no(
        ui, f"Transmit on this frequency into the dummy load for {seconds} s", None
    )


async def _keyed(
    station: StationRadio, ui: Ui, seconds: int, confirm: Callable[[int, int], bool]
) -> bool:
    controller = station.controller
    hz = station.frequency_hz
    assert controller is not None and hz is not None
    ui.say(f"  The radio is on {hz / 1e6:.6f} MHz.")
    if not confirm(hz, seconds):
        raise SetupError("not confirmed: nothing was transmitted")
    controller.policy = policy(hz, seconds)
    manager = asyncio.create_task(station.run())  # watches the radio while it transmits
    try:
        try:
            grant = await controller.request(
                TxRequest(TEST_CARRIER, hz, PASSBAND_HZ, seconds * 1000)
            )
            async with grant:
                # Not on the event loop, which has to unkey: a terminal can stop taking
                # output for as long as its user likes (decision 0157).
                keyed = f"  Keyed. The radio should transmit for {seconds} s: watch its indicator."
                saying = asyncio.create_task(asyncio.to_thread(ui.say, keyed))
                await asyncio.sleep(seconds)  # the watchdog ends it at the same limit
        except TxDenied as e:
            ui.say(f"  Not keyed: the transmit controller refused ({e.reason}).")
            return False
        while not controller.idle:  # unkeyed; PTT is read back
            await asyncio.sleep(0.05)
        await saying
    finally:
        manager.cancel()
        await asyncio.gather(manager, return_exceptions=True)
    if controller.inhibited is None:
        ui.say("  PTT released and read back released.")
        return True
    ui.say(f"  PTT is not verified released ({controller.inhibited}).")
    ui.say("  Check the radio now and switch it off if it still transmits.")
    return False


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m pyrsos.gateway.ptt_test",
        description="Key the radio into a dummy load and check that PTT releases (Guide 4.1).",
    )
    p.add_argument("station_file", nargs="?", default="station.toml")
    p.add_argument(
        "--seconds", type=int, default=2, help=f"how long to transmit, 1 to {MAX_SECONDS}"
    )
    p.add_argument(
        "--load-connected",
        action="store_true",
        help="you state that a dummy load is connected; checking it stays your responsibility",
    )
    args = p.parse_args(list(argv))
    if not 1 <= args.seconds <= MAX_SECONDS:
        p.error(f"--seconds must be 1 to {MAX_SECONDS}")
    return args


def main(argv: Sequence[str], ui: Ui | None = None, **test: Any) -> int:
    args = parse_args(argv)
    ui = ui or Terminal()
    try:
        config = load_config(Path(args.station_file))
        released = asyncio.run(ptt_test(config, ui, args.seconds, args.load_connected, **test))
    except ConfigError as e:
        print(f"ptt_test: {e}", file=sys.stderr)
        return 1
    except SetupError as e:
        print(f"ptt_test: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(
            "\nptt_test: interrupted; PTT was released and the port closed, without a readback:"
            " check that the radio is not transmitting",
            file=sys.stderr,
        )
        return 130
    return 0 if released else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
