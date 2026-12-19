"""Transport delay compensation: pair each lambda reading with the operating point that produced it."""
from __future__ import annotations

import bisect
from collections import deque

from .config import DelayConfig
from .sample import Sample


def interp(xs: list[float], ys: list[float], x: float) -> float:
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    i = bisect.bisect_right(xs, x) - 1
    f = (x - xs[i]) / (xs[i + 1] - xs[i])
    return ys[i] + f * (ys[i + 1] - ys[i])


class DelayAligner:
    """Buffers samples; for each new sample returns the earlier sample whose exhaust gas is now at the sensor."""

    def __init__(self, cfg: DelayConfig, max_buffer_s: float = 3.0, max_match_err_s: float = 0.05) -> None:
        if len(cfg.rpm_points) != len(cfg.delay_s) or len(cfg.rpm_points) < 2:
            raise ValueError("delay table needs matching rpm_points/delay_s with >=2 points")
        self.cfg = cfg
        self.max_buffer_s = max_buffer_s
        self.max_match_err_s = max_match_err_s  # no buffered sample this close to now-delay -> no pairing
        self._buf: deque[tuple[Sample, bool]] = deque()

    def delay_for(self, rpm: float) -> float:
        return interp(self.cfg.rpm_points, self.cfg.delay_s, rpm)

    def push(self, s: Sample, valid: bool) -> tuple[Sample, bool] | None:
        """Add a sample (and whether its operating point passed the filter).

        Returns (origin_sample, origin_valid) — the buffered sample closest to
        now - delay — or None if the buffer does not reach back far enough yet.
        The lambda to use is the *current* sample's; the cell is the origin's.
        """
        self._buf.append((s, valid))
        while self._buf and s.t - self._buf[0][0].t > self.max_buffer_s:
            self._buf.popleft()
        want = s.t - self.delay_for(s.rpm)
        if self._buf[0][0].t > want:
            return None
        best = min(self._buf, key=lambda e: abs(e[0].t - want))
        if abs(best[0].t - want) > self.max_match_err_s:
            return None  # data gap around the origin time: cannot tell which cell made this gas
        return best
