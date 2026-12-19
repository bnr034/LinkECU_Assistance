"""Tuning, filter and safety settings. Defaults are conservative starting points, not vendor values."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class FilterConfig:
    min_ect_c: float = 75.0              # engine must be warm
    lambda_min: float = 0.65             # outside sensor's trustworthy range -> reject
    lambda_max: float = 1.30
    max_rpm_rate: float = 400.0          # rpm/s, steady-state limit
    max_load_rate: float = 15.0          # load units/s (kPa/s for MAP load)
    max_tps_rate: float = 20.0           # %/s
    max_accel_enrich: float = 0.1        # ECU accel fuel must be ~0
    recovery_s: float = 1.0              # ignore data after a transient / overrun / fault
    min_inj_pw_ms: float = 0.3           # below this treat as overrun/fuel cut


@dataclass
class DelayConfig:
    """Exhaust transport + sensor delay vs RPM (seconds). Tune per car by step-test."""

    rpm_points: list[float] = field(default_factory=lambda: [800, 1500, 3000, 5000, 7000])
    delay_s: list[float] = field(default_factory=lambda: [0.60, 0.35, 0.20, 0.12, 0.08])


@dataclass
class TuneConfig:
    min_cell_weight: float = 20.0        # equivalent full-weight samples before a cell is corrected
    max_ratio_std: float = 0.03          # reject cells with noisy lambda ratio
    gain: float = 0.7                    # apply 70% of the measured error per write
    deadband: float = 0.01               # ignore corrections smaller than 1%
    include_cll_trim: bool = True        # fold active closed-loop trim into correction
    post_write_hold_s: float = 0.5       # ignore data fuelled within this time after a write (write latency)


@dataclass
class SafetyConfig:
    max_step_pct: float = 5.0            # per write
    max_total_pct: float = 15.0          # per cell per session vs. starting map
    cell_cooldown_s: float = 10.0
    enrich_only_load: float = 120.0      # load at/above which only richening is allowed
    lean_abort_lambda_at_load: float = 0.95  # measured lambda above this at/above enrich_only_load -> freeze
    lean_abort_hold_s: float = 0.3       # ...if it persists this long
    max_ect_c: float = 105.0
    max_iat_c: float = 60.0
    can_timeout_s: float = 0.5           # also the max allowed gap between consecutive samples


@dataclass
class Config:
    filters: FilterConfig = field(default_factory=FilterConfig)
    delay: DelayConfig = field(default_factory=DelayConfig)
    tune: TuneConfig = field(default_factory=TuneConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)

    @classmethod
    def load(cls, path: str | Path) -> "Config":
        raw = json.loads(Path(path).read_text())
        return cls(
            filters=FilterConfig(**raw.get("filters", {})),
            delay=DelayConfig(**raw.get("delay", {})),
            tune=TuneConfig(**raw.get("tune", {})),
            safety=SafetyConfig(**raw.get("safety", {})),
        )

    def to_dict(self) -> dict:
        return asdict(self)
