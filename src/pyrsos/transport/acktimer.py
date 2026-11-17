# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record ACK timeout estimator (Guide 6.7)."""

from dataclasses import dataclass


@dataclass(slots=True)
class AckTimer:
    """Record ACK timeout (RFC 6298 style) with Karn's rule; spec Appendix A.4."""

    initial_ms: int = 6000
    min_ms: int = 3000
    max_ms: int = 60000
    srtt: float | None = None
    rttvar: float = 0.0
    backoff: int = 0

    def timeout_ms(self) -> int:
        base = self.initial_ms if self.srtt is None else self.srtt + 4 * self.rttvar
        return int(min(self.max_ms, max(self.min_ms, base) * (2**self.backoff)))

    def on_sample(self, rtt_ms: int, retransmitted: bool) -> None:
        if retransmitted:  # Karn: never time an ambiguous ACK
            return
        if self.srtt is None:
            self.srtt, self.rttvar = float(rtt_ms), rtt_ms / 2
        else:
            self.rttvar = 0.75 * self.rttvar + 0.25 * abs(self.srtt - rtt_ms)
            self.srtt = 0.875 * self.srtt + 0.125 * rtt_ms
        self.backoff = 0

    def on_timeout(self) -> None:
        self.backoff = min(self.backoff + 1, 6)
