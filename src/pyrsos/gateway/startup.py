# SPDX-License-Identifier: AGPL-3.0-or-later
"""Safe start-up of the gateway (spec 13.3; Guide 4.1; decision 0052; T5.4).

In this order, each step only after the one before it succeeded:

1. read and check the whole station file, and the API's TLS pair if one is
   configured; nothing else is opened before that;
2. start logging, whose first line names the version and commit;
3. open the store;
4. open the radio and audio devices;
5. release PTT and verify that it reads back released: a gateway that stopped
   in the middle of a transmission may have left it keyed (G02);
6. check that the radio answers;
7. only then start the station runtime, whose discovery frames wait out the
   start-up silence (decision 0029).

A failure in steps 1 to 4 stops the gateway. A failure in step 5 or 6, including
a command or read-back that raises, leaves it running with transmission inhibited
and the fault logged; PTT counts as released only when it reads back released,
never by default (decision 0070), so the operator can
see what is wrong; nothing was transmitted before the restart is sent again
blindly, because transmit queues live only in memory (spec 13.3).
"""

from __future__ import annotations

import logging
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pyrsos.gateway.config import ConfigError, GatewayConfig, load_config
from pyrsos.gateway.logs import FaultLog, setup_logging
from pyrsos.gateway.store import Store, StoreError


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


def tls_context(cert: Path, key: Path) -> ssl.SSLContext:
    """The API's server TLS context, loaded from the station file's pair; raises
    OSError or ssl.SSLError when the files cannot be read or do not match."""
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    return context


def _released(radio: PttRadio) -> bool | None:
    """True if PTT reads back released, False if keyed, None if it cannot be read."""
    try:
        return not radio.keyed
    except Exception:
        return None


def release_ptt(radio: PttRadio, log: logging.Logger | None = None) -> str | None:
    """Releases PTT and verifies it; returns the fault, or None only when the
    radio positively reads back released (decision 0070).

    The normal command first, then the most direct path the radio offers. A
    command or read-back that fails with an exception is never taken as
    released: the strongest release is still attempted, and if PTT cannot be
    read back the fault is "ptt_unverified", so transmission stays inhibited."""
    try:
        radio.unkey()
    except Exception as e:  # the normal path failed: still try the direct one
        if log is not None:
            log.error("PTT release command failed: %s", e)
    else:
        if _released(radio) is True:
            return None
    try:
        radio.hard_release()
    except Exception as e:
        if log is not None:
            log.error("direct PTT release failed: %s", e)
    state = _released(radio)
    if state is True:
        return None
    return "ptt_stuck" if state is False else "ptt_unverified"


def _answers(radio: PttRadio) -> bool:
    try:
        return bool(radio.healthy)
    except Exception:
        return False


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
    tls = config.api.tls_cert, config.api.tls_key
    if tls[0] is not None and tls[1] is not None:
        try:
            tls_context(tls[0], tls[1])  # 1: a TLS pair that cannot be used stops here
        except (OSError, ssl.SSLError) as e:
            raise StartupError(f"api.tls_cert and api.tls_key cannot be used: {e}") from e
    logger = setup_logging(config.log, to_stderr)  # 2
    logger.info("station %s, store %s", config.callsign, config.store_path)
    try:
        store = Store(config.store_path)  # 3
    except StoreError as e:
        logger.error("cannot start: %s", e)
        raise StartupError(str(e)) from e
    try:
        radio = open_radio(config)  # 4
    except Exception as e:
        store.close()
        logger.error("cannot open the radio: %s", e)
        raise StartupError(f"cannot open the radio: {e}") from e
    faults = FaultLog(logger, monotonic_ms)
    inhibited = release_ptt(radio, logger)  # 5
    if inhibited == "ptt_unverified":
        faults.fault("radio", "PTT release cannot be verified; transmission inhibited")
    elif inhibited is not None:
        faults.fault("radio", "PTT does not release; transmission inhibited")
    elif not _answers(radio):  # 6
        inhibited = "radio_check"
        faults.fault("radio", "the radio does not answer; transmission inhibited")
    else:
        logger.info("PTT released and verified; the radio answers")
    return Started(config, logger, store, radio, faults, inhibited)


__all__ = ["PttRadio", "Started", "StartupError", "release_ptt", "start", "tls_context"]
