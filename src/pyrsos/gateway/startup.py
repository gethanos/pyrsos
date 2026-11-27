# SPDX-License-Identifier: AGPL-3.0-or-later
"""Safe start-up of the gateway (spec 13.3; Guide 4.1; decision 0052; T5.4).

In this order, each step only after the one before it succeeded:

1. read and check the whole station file; nothing is opened before that;
2. start logging, whose first line names the version and commit;
3. open the store;
4. open the radio and audio devices;
5. release PTT and verify that it reads back released: a gateway that stopped
   in the middle of a transmission may have left it keyed (G02);
6. check that the radio answers;
7. only then start the station runtime, whose discovery frames wait out the
   start-up silence (decision 0029).

A failure in steps 1 to 4 stops the gateway. A failure in step 5 or 6 leaves it
running with transmission inhibited and the fault logged, so the operator can
see what is wrong; nothing was transmitted before the restart is sent again
blindly, because transmit queues live only in memory (spec 13.3).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pyrsos.gateway.config import ConfigError, GatewayConfig, load_config
from pyrsos.gateway.logs import FaultLog, setup_logging
from pyrsos.gateway.store import Store, StoreError
from pyrsos.transport.halves import HALF_REUSE_HORIZON_MS


class StartupError(Exception):
    """The gateway cannot start; nothing that could transmit was opened."""


class PttRadio(Protocol):
    """What start-up needs from the radio: PTT control with read-back, and
    whether the radio answers (its CAT link)."""

    @property
    def keyed(self) -> bool: ...

    @property
    def healthy(self) -> bool: ...

    def unkey(self) -> None: ...

    def hard_release(self) -> None: ...


def release_ptt(radio: PttRadio) -> str | None:
    """Releases PTT and verifies it; returns the fault, or None when released.
    The normal command first, then the most direct path the radio offers."""
    radio.unkey()
    if not radio.keyed:
        return None
    radio.hard_release()
    return "ptt_stuck" if radio.keyed else None


@dataclass(slots=True)
class Started:
    config: GatewayConfig
    logger: logging.Logger
    store: Store
    radio: PttRadio
    faults: FaultLog
    inhibited: str | None  # why transmission is inhibited, or None


def start(
    config_path: str | Path,
    open_radio: Callable[[GatewayConfig], PttRadio],
    monotonic_ms: Callable[[], int],
    to_stderr: bool = True,
) -> Started:
    """Steps 1 to 6; the caller starts the runtime when ``inhibited`` allows."""
    try:
        config = load_config(config_path)  # 1: nothing opened yet
    except ConfigError as e:
        raise StartupError(str(e)) from e
    logger = setup_logging(config.log, to_stderr)  # 2
    logger.info("station %s, store %s", config.callsign, config.store_path)
    try:
        store = Store(config.store_path)  # 3
    except StoreError as e:
        logger.error("cannot start: %s", e)
        raise StartupError(str(e)) from e
    pruned = store.prune_superseded_halves(HALF_REUSE_HORIZON_MS // 1000)
    if pruned:
        logger.info("dropped %d Session ID halves past their horizon", pruned)
    try:
        radio = open_radio(config)  # 4
    except Exception as e:
        store.close()
        logger.error("cannot open the radio: %s", e)
        raise StartupError(f"cannot open the radio: {e}") from e
    faults = FaultLog(logger, monotonic_ms)
    inhibited = release_ptt(radio)  # 5
    if inhibited is not None:
        faults.fault("radio", "PTT does not release; transmission inhibited")
    elif not radio.healthy:  # 6
        inhibited = "radio_check"
        faults.fault("radio", "the radio does not answer; transmission inhibited")
    else:
        logger.info("PTT released and verified; the radio answers")
    return Started(config, logger, store, radio, faults, inhibited)


__all__ = ["PttRadio", "Started", "StartupError", "release_ptt", "start"]
