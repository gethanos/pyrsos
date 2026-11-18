# SPDX-License-Identifier: AGPL-3.0-or-later
"""Modem adapter contract, job lifecycle, metrics and profiles (Guide 5, 6.4)."""

from pyrsos.link_api.interface import (
    AdapterCapabilities,
    AdapterEvent,
    ErrorCategory,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    Metrics,
    ModemAdapter,
    ProfileRef,
    QueueFull,
    RxFailure,
    RxFrame,
    TimingDecl,
    TxJob,
)

__all__ = [
    "AdapterCapabilities",
    "AdapterEvent",
    "ErrorCategory",
    "Health",
    "HealthEvent",
    "JobEvent",
    "JobState",
    "Metrics",
    "ModemAdapter",
    "ProfileRef",
    "QueueFull",
    "RxFailure",
    "RxFrame",
    "TimingDecl",
    "TxJob",
]
