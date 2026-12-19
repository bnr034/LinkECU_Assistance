"""Safety governor: every write passes through here. Fails closed."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .config import SafetyConfig
from .engine import Proposal
from .sample import CAN_LAMBDA_OPERATING, Sample
from .table import FuelTable


@dataclass
class Decision:
    allowed: bool
    value: float
    reason: str = ""


class SafetyGovernor:
    def __init__(self, cfg: SafetyConfig, baseline: FuelTable, resolution: float | None = 0.1) -> None:
        """resolution: the table's stored step (PCLink VE shows 0.1). Allowed values are snapped
        onto that grid *inside* the step/session limits, so the writer's rounding can never push
        a cell past them. None disables snapping."""
        self.cfg = cfg
        self.resolution = resolution
        self.baseline = baseline.copy()
        self._last_write: dict[tuple[int, int], float] = {}
        self._last_knock: int | None = None
        self._last_rx: float | None = None
        self._lambda_was_ok = False
        self._lean_since: float | None = None
        self.frozen_reason = ""
        self.paused = False

    # ---- live monitoring -------------------------------------------------
    def observe(self, s: Sample) -> None:
        """Call for every received sample. Sets a freeze on any hazard."""
        c = self.cfg
        if self._last_rx is not None and s.t - self._last_rx > c.can_timeout_s:
            self.freeze("CAN data gap")
        self._last_rx = s.t
        if self._last_knock is not None and s.knock_count > self._last_knock:
            self.freeze("knock detected")
        elif self._last_knock is not None and s.knock_count < self._last_knock:
            self.freeze("knock counter went backwards (ECU reset?)")
        self._last_knock = s.knock_count
        # Sensor warm-up at key-on is normal; only a drop out of "Operating" is a fault.
        if s.lambda_status == CAN_LAMBDA_OPERATING:
            self._lambda_was_ok = True
        elif self._lambda_was_ok:
            self.freeze("CAN Lambda fault")
        if s.ect_c > c.max_ect_c:
            self.freeze("ECT too high")
        if s.iat_c > c.max_iat_c:
            self.freeze("IAT too high")
        # Lean under load must persist briefly, so overrun air still in the exhaust after a
        # sudden tip-in does not trip it. Fuel-cut samples are excluded.
        lean = (s.load >= c.enrich_only_load and s.lambda1 > c.lean_abort_lambda_at_load
                and s.lambda_status == CAN_LAMBDA_OPERATING and s.inj_pw_ms > 0)
        if not lean:
            self._lean_since = None
        else:
            if self._lean_since is None:
                self._lean_since = s.t
            if s.t - self._lean_since >= c.lean_abort_hold_s:
                self.freeze("lean under load")

    def check_link(self, now: float) -> None:
        if self._last_rx is None or now - self._last_rx > self.cfg.can_timeout_s:
            self.freeze("CAN data timeout")

    def freeze(self, reason: str) -> None:
        if not self.frozen_reason:
            self.frozen_reason = reason

    def clear_freeze(self) -> None:
        """Only by explicit operator action after the car is safe."""
        self.frozen_reason = ""

    # ---- write gate ------------------------------------------------------
    def review(self, p: Proposal, now: float) -> Decision:
        c = self.cfg
        if self.paused:
            return Decision(False, p.old, "paused")
        if self.frozen_reason:
            return Decision(False, p.old, f"frozen: {self.frozen_reason}")
        if not (p.old > 0) or not (p.factor > 0):
            return Decision(False, p.old, "invalid value")
        last = self._last_write.get((p.row, p.col))
        if last is not None and now - last < c.cell_cooldown_s:
            return Decision(False, p.old, "cell cooldown")

        factor = p.factor
        # The cell's own load breakpoint counts too: a cell at >= enrich_only_load that was only
        # reached by blending from a lower load would otherwise be leaned for when it is driven.
        cell_load = max(p.max_load_seen, self.baseline.load_axis[p.row])
        if cell_load >= c.enrich_only_load and factor < 1.0:
            return Decision(False, p.old, "enrich-only zone: lean correction refused")
        step = c.max_step_pct / 100.0
        factor = min(max(factor, 1.0 - step), 1.0 + step)
        new = p.old * factor

        base = self.baseline.values[p.row][p.col]
        lim = c.max_total_pct / 100.0
        lo, hi = base * (1.0 - lim), base * (1.0 + lim)
        new = min(max(new, lo), hi)
        if self.resolution:
            s_lo, s_hi = max(lo, p.old * (1.0 - step)), min(hi, p.old * (1.0 + step))
            if s_lo > s_hi:  # old already outside the session band (external edit): band wins
                s_lo, s_hi = lo, hi
            new = self._snap_inside(new, s_lo, s_hi)
        if abs(new - p.old) < 1e-9:
            return Decision(False, p.old, "session limit reached for cell")
        return Decision(True, new, "")

    def _snap_inside(self, x: float, lo: float, hi: float) -> float:
        res, eps = self.resolution, 1e-9
        q = round(x / res) * res
        if q > hi + eps:
            q = math.floor(x / res + eps) * res
        elif q < lo - eps:
            q = math.ceil(x / res - eps) * res
        q = round(q, 9)
        if lo - eps <= q <= hi + eps:
            return q
        return x if lo - eps <= x <= hi + eps else min(max(x, lo), hi)

    def record_write(self, row: int, col: int, now: float) -> None:
        self._last_write[(row, col)] = now
