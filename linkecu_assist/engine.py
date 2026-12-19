"""Accumulates delay-aligned lambda error per cell and proposes corrections.

Correction math (multiplicative, same for modelled/VE and traditional ms tables):
    ratio  = (lambda_measured / lambda_target) * (1 + CLL_trim%/100)
    factor = 1 + gain * (mean_ratio - 1)
lambda_measured > target (lean) -> ratio > 1 -> add fuel.

lambda_measured is the current sample's; lambda_target and CLL trim are taken from the
delay-aligned origin sample, because they are what governed the fuel that produced the gas
now at the sensor.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .config import Config
from .delay import DelayAligner
from .filters import SampleFilter
from .sample import Sample
from .table import FuelTable


@dataclass
class CellStats:
    w: float = 0.0
    w_ratio: float = 0.0
    w_ratio2: float = 0.0

    def add(self, ratio: float, w: float) -> None:
        self.w += w
        self.w_ratio += w * ratio
        self.w_ratio2 += w * ratio * ratio

    @property
    def mean(self) -> float:
        return self.w_ratio / self.w if self.w else 1.0

    @property
    def std(self) -> float:
        if not self.w:
            return 0.0
        var = self.w_ratio2 / self.w - self.mean ** 2
        return math.sqrt(max(var, 0.0))


@dataclass
class Proposal:
    row: int
    col: int
    old: float
    factor: float          # raw factor from data, before safety clamp
    samples: float
    std: float
    max_load_seen: float = 0.0

    @property
    def new(self) -> float:
        return self.old * self.factor


@dataclass
class CorrectionEngine:
    table: FuelTable
    cfg: Config = field(default_factory=Config)

    def __post_init__(self) -> None:
        self.filter = SampleFilter(self.cfg.filters)
        self.aligner = DelayAligner(self.cfg.delay)
        rows, cols = self.table.shape
        self.stats = [[CellStats() for _ in range(cols)] for _ in range(rows)]
        self.max_load = [[0.0] * cols for _ in range(rows)]
        self.used = 0
        self.seen = 0
        self._last_t = float("-inf")
        # Per cell: data whose origin is at/before this time was fuelled with an older cell value.
        self._valid_after = [[float("-inf")] * cols for _ in range(rows)]

    def feed(self, s: Sample) -> None:
        self.seen += 1
        self._last_t = s.t
        now_ok = self.filter.accept(s)
        aligned = self.aligner.push(s, now_ok)
        if aligned is None:
            return
        origin, origin_ok = aligned
        if not (now_ok and origin_ok):
            return
        if origin.lambda_target <= 0:
            return
        ratio = s.lambda1 / origin.lambda_target
        if self.cfg.tune.include_cll_trim:
            ratio *= 1.0 + origin.cll_trim_pct / 100.0
        for r, c, w in self.table.weights(origin.rpm, origin.load):
            if origin.t <= self._valid_after[r][c]:
                continue  # gas still in the exhaust was fuelled with the old cell value
            self.stats[r][c].add(ratio, w)
            self.max_load[r][c] = max(self.max_load[r][c], origin.load)
        self.used += 1

    def ready(self) -> list[Proposal]:
        """Cells with enough consistent data and an error outside the deadband."""
        t = self.cfg.tune
        out = []
        for r, row in enumerate(self.stats):
            for c, st in enumerate(row):
                if st.w < t.min_cell_weight or st.std > t.max_ratio_std:
                    continue
                factor = 1.0 + t.gain * (st.mean - 1.0)
                if abs(factor - 1.0) < t.deadband:
                    continue
                out.append(Proposal(r, c, self.table.values[r][c], factor, st.w, st.std, self.max_load[r][c]))
        out.sort(key=lambda p: -abs(p.factor - 1.0))
        return out

    def reset_cell(self, r: int, c: int) -> None:
        """Clear a cell after it was written: old data describes the old value."""
        self.stats[r][c] = CellStats()
        self.max_load[r][c] = 0.0
        # Margin covers PCLink/ECU write latency: gas fuelled just after "now" may still be old fuel.
        self._valid_after[r][c] = self._last_t + self.cfg.tune.post_write_hold_s

    def reset_neighbours(self, r: int, c: int) -> None:
        """A cell change shifts the blended fuel of its neighbours too; their samples are now stale."""
        rows, cols = self.table.shape
        for rr in range(max(r - 1, 0), min(r + 2, rows)):
            for cc in range(max(c - 1, 0), min(c + 2, cols)):
                self.reset_cell(rr, cc)
