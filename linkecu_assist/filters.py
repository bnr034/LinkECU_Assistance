"""Validity gate and steady-state detection for incoming samples."""
from __future__ import annotations

from collections import deque

from .config import FilterConfig
from .sample import CAN_LAMBDA_OPERATING, Sample


class SampleFilter:
    """Decides whether the operating point at a sample is fit to learn from.

    Rejects cold engine, bad sensor state, overrun/fuel cut, accel enrichment and
    non-steady operation, and holds off for `recovery_s` after any rejection cause
    that implies a transient (so the exhaust gas from that event has cleared).
    """

    def __init__(self, cfg: FilterConfig, window_s: float = 0.3) -> None:
        self.cfg = cfg
        self.window_s = window_s
        self._hist: deque[Sample] = deque()
        self._blocked_until = float("-inf")
        self.last_reason = ""

    def _rates(self, s: Sample) -> tuple[float, float, float] | None:
        while self._hist and s.t - self._hist[0].t > self.window_s:
            self._hist.popleft()
        # No recent history (gap) or a burst of near-identical timestamps: steadiness is
        # unknown, so report it as infinitely unsteady (fails closed, starts recovery hold).
        inf = float("inf")
        if not self._hist or s.t - self._hist[-1].t <= 1e-3:
            return inf, inf, inf   # start, data gap, or burst: treat as a transient (recovery hold)
        if s.t - self._hist[0].t < self.window_s / 2:
            return None            # too little history to judge yet: reject this sample only
        o = self._hist[0]
        dt = s.t - o.t
        return abs(s.rpm - o.rpm) / dt, abs(s.load - o.load) / dt, abs(s.tps - o.tps) / dt

    def accept(self, s: Sample) -> bool:
        c = self.cfg
        rates = self._rates(s)
        self._hist.append(s)
        if rates is None:
            self.last_reason = "building steady-state history"
            return False
        rpm_rate, load_rate, tps_rate = rates

        transient = None
        if s.lambda_status != CAN_LAMBDA_OPERATING:
            transient = "lambda sensor not operating"
        elif s.inj_pw_ms < c.min_inj_pw_ms:
            transient = "overrun / fuel cut"
        elif s.accel_enrich > c.max_accel_enrich:
            transient = "accel enrichment active"
        elif rpm_rate > c.max_rpm_rate or load_rate > c.max_load_rate or tps_rate > c.max_tps_rate:
            transient = "not steady"
        if transient:
            self._blocked_until = s.t + c.recovery_s
            self.last_reason = transient
            return False

        if s.ect_c < c.min_ect_c:
            self.last_reason = "engine cold"
            return False
        if not (c.lambda_min <= s.lambda1 <= c.lambda_max) or s.lambda_target <= 0:
            self.last_reason = "lambda out of range"
            return False
        if s.t < self._blocked_until:
            self.last_reason = "recovering from transient"
            return False
        self.last_reason = ""
        return True
