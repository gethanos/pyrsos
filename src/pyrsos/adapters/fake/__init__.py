# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fake modem adapter with scripted events (T2.2)."""

from pyrsos.adapters.fake.adapter import (
    SENT,
    SENT_LINK_ACKED,
    TX_FAILS,
    FakeAdapter,
    FakeJob,
    Script,
    pyrsos_sim_capabilities,
)

__all__ = [
    "SENT",
    "SENT_LINK_ACKED",
    "TX_FAILS",
    "FakeAdapter",
    "FakeJob",
    "Script",
    "pyrsos_sim_capabilities",
]
