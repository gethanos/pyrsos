# SPDX-License-Identifier: AGPL-3.0-or-later
"""The real clocks (Guide 6.1): the only place outside the simulator that reads them."""

import time


class SystemClock:
    """``Clock`` for a running gateway: the system's monotonic and UTC clocks."""

    def monotonic_ms(self) -> int:
        return time.monotonic_ns() // 1_000_000

    def utc_s(self) -> int | None:
        return int(time.time())
