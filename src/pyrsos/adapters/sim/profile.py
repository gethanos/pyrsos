# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-SIM link profile 0x8001 v1 parameters (spec Appendix A).

The values mirror docs/registry/link-profiles.toml, and a test checks that
they agree. Pyrsos-SIM has no waveform and exists only in simulation.
"""

from typing import Final

from pyrsos.link_api import AdapterCapabilities, ProfileRef, TimingDecl

PROFILE: Final = ProfileRef(0x8001, 1)
MTU: Final = 256  # A.1
DISCOVERY_MAX: Final = 128  # A.1
FRAMES_PER_BURST_MIN: Final = 1  # A.1
FRAMES_PER_BURST_MAX: Final = 8  # A.1
MAX_BURST_MS: Final = 10_000  # A.1
ANTI_REPLAY_WINDOW: Final = 64  # A.1
ROBUST_MODE: Final = 0  # A.2
RATE_BPS: Final = {0: 300, 1: 1200, 2: 2400}  # A.2: ROBUST, NORMAL, FAST
PREAMBLE_MS: Final = 500  # A.2
TIMING_UNCERTAINTY_MS: Final = 10  # A.1


def airtime_ms(burst_bytes: int, mode: int) -> int:
    """Burst airtime of A.2: 0.5 s preamble plus 8 x burst_bytes / rate, rounded up."""
    return PREAMBLE_MS + -(-8 * burst_bytes * 1000 // RATE_BPS[mode])


def capabilities(
    link_arq: str = "none", max_queue: int = 8, timing_uncertainty_ms: int = TIMING_UNCERTAINTY_MS
) -> AdapterCapabilities:
    """Adapter capabilities for Pyrsos-SIM. A test may declare another timing
    uncertainty for both events (Q05)."""
    return AdapterCapabilities(
        api_version=1,
        profiles=(PROFILE,),
        mtu=MTU,
        discovery_max=DISCOVERY_MAX,
        modes=tuple(sorted(RATE_BPS)),
        robust_mode=ROBUST_MODE,
        link_arq=link_arq,
        soft_combining=False,
        max_queue=max_queue,
        frames_per_burst=FRAMES_PER_BURST_MAX,
        timing=TimingDecl(
            "burst_end", "burst_decoded", timing_uncertainty_ms, timing_uncertainty_ms, False
        ),
    )
