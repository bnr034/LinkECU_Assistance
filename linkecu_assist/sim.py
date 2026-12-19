"""Deterministic synthetic car for testing the tuning loop without an ECU.

Physics (Link modelled fuel mode, fuel table = VE):
    The ECU computes fuel from the *map* VE; the engine actually breathes the *true* VE.
    produced_lambda = target * true_VE(rpm, load) / map_VE(rpm, load) / (1 + CLL%/100) / (1 + AE%/100)
    Both VE values use the same bilinear lookup the ECU uses. The wideband sees produced_lambda
    after an RPM-dependent exhaust transport delay (which may differ from the config's estimate),
    plus gaussian noise.

Everything is seeded: same arguments -> same trace, same numbers.
"""
from __future__ import annotations

import bisect
import math
import random
from collections import deque
from dataclasses import dataclass, field, replace

from .config import Config, DelayConfig
from .delay import interp
from .engine import CorrectionEngine
from .safety import SafetyGovernor
from .sample import CAN_LAMBDA_OPERATING, Sample
from .table import FuelTable
from .writers import MemoryWriter

RPM_AXIS = [1000.0, 1500, 2000, 2500, 3000, 3500, 4000, 4500, 5000, 5500, 6000, 6500]
LOAD_AXIS = [30.0, 40, 50, 60, 70, 80, 90, 100, 120, 140]   # MAP kPa

AIR_LAMBDA = 1.6          # what the wideband reports in fuel cut (beyond the filter's trusted range)


# ---------------------------------------------------------------- tables
def true_ve(rpm: float, load: float) -> float:
    """Smooth, plausible VE surface (~45..95 %)."""
    torque_peak = math.exp(-((rpm - 4500.0) / 2600.0) ** 2)
    return 45.0 + 35.0 * torque_peak + 12.0 * (load / 140.0)


def target_lambda(load: float) -> float:
    """Lambda target table vs load: ~stoich at cruise, rich at boost."""
    return interp([30, 60, 100, 120, 140], [1.00, 1.00, 0.90, 0.84, 0.80], load)


def make_tables(seed: int = 0, error_pct: float = 10.0, rpm_axis=None, load_axis=None,
                decimals: int = 1) -> tuple[FuelTable, FuelTable]:
    """(true VE table, map VE table) with map = true * (1 + U(-error_pct, +error_pct)%) per cell."""
    rng = random.Random(seed)
    ra, la = list(rpm_axis or RPM_AXIS), list(load_axis or LOAD_AXIS)
    true = FuelTable(ra, la, [[true_ve(r, l) for r in ra] for l in la])
    err = error_pct / 100.0
    mapped = FuelTable(list(ra), list(la), [[round(v * (1.0 + rng.uniform(-err, err)), decimals) for v in row]
                                            for row in true.values])
    return true, mapped


def default_hold_cells() -> list[tuple[int, int]]:
    """Cells (row, col) a typical road-tune drive dwells on, incl. two in the enrich-only zone."""
    cells = [(r, c) for r in range(0, 8, 2) for c in range(1, 9, 2)]   # 16 cruise/part-throttle cells
    cells += [(8, 6), (9, 7)]                                         # 120 / 140 kPa
    return cells


# ---------------------------------------------------------------- drive trace
@dataclass
class DriveState:
    t: float
    rpm: float
    load: float
    tps: float
    accel_enrich: float = 0.0
    inj_pw_ms: float = 3.0
    ect_c: float = 88.0
    iat_c: float = 30.0
    lambda_status: int = CAN_LAMBDA_OPERATING
    knock_count: int = 0
    hold: tuple[int, int] | None = None    # (row, col) being held, None while moving


@dataclass
class Hazards:
    knock_at: float | None = None
    lambda_fault_at: float | None = None
    lambda_fault_s: float = 1.0
    ect_spike_at: float | None = None
    ect_spike_c: float = 112.0
    ect_spike_s: float = 5.0


def _tps(load: float) -> float:
    return min(max((load - 20.0) / 1.2, 0.0), 100.0)


def _pw(load: float) -> float:
    return 0.8 + load / 25.0


def drive_trace(seed: int = 0, duration_s: float = 600.0, rate_hz: float = 50.0,
                rpm_axis=None, load_axis=None, hold_cells=None, hold_s=(4.0, 7.0),
                jitter: float = 0.02, hazards: Hazards | None = None,
                ect_c: float = 88.0) -> list[DriveState]:
    """Holds at table points with ramps, throttle tip-ins (accel enrich) and overruns between.

    jitter: hold point offset as a fraction of the local axis spacing.
    """
    rng = random.Random(seed + 1_000_003)
    ra, la = list(rpm_axis or RPM_AXIS), list(load_axis or LOAD_AXIS)
    cells = list(hold_cells or default_hold_cells())
    dt = 1.0 / rate_hz
    out: list[DriveState] = []
    t = 0.0

    def point(rc: tuple[int, int]) -> tuple[float, float]:
        r, c = rc
        def jit(axis, i):
            span = axis[i + 1] - axis[i] if i + 1 < len(axis) else axis[i] - axis[i - 1]
            return axis[i] + rng.uniform(-jitter, jitter) * span
        return jit(ra, c), jit(la, r)

    def emit(rpm, load, **kw):
        nonlocal t
        out.append(DriveState(t=round(t, 6), rpm=rpm, load=load, tps=kw.pop("tps", _tps(load)),
                              inj_pw_ms=kw.pop("inj_pw_ms", _pw(load)), ect_c=ect_c, **kw))
        t += dt

    def ramp(r0, l0, r1, l1, rpm_rate=1500.0, load_rate=60.0, ae=0.0):
        dur = max(abs(r1 - r0) / rpm_rate, abs(l1 - l0) / load_rate, 0.4)
        n = max(int(dur * rate_hz), 1)
        for i in range(1, n + 1):
            f = i / n
            l = l0 + (l1 - l0) * f
            emit(r0 + (r1 - r0) * f, l, accel_enrich=ae * max(0.0, 1.0 - f) if ae else 0.0)

    rpm, load = point(cells[0])
    while t < duration_s:
        rc = rng.choice(cells)
        r1, l1 = point(rc)
        kind = rng.random()
        if kind < 0.2 and l1 > load + 10:              # tip-in: fast, with accel enrichment
            ramp(rpm, load, r1, l1, rpm_rate=3000.0, load_rate=250.0, ae=rng.uniform(5.0, 15.0))
        elif kind < 0.4:                                # lift off: overrun / fuel cut, then back on
            r_mid = max(rpm - 800.0, ra[0])
            n = int(rng.uniform(1.0, 2.5) * rate_hz)
            for i in range(n):
                emit(rpm + (r_mid - rpm) * (i + 1) / n, 25.0, inj_pw_ms=0.0, tps=0.0)
            ramp(r_mid, 25.0, r1, l1)
        else:
            ramp(rpm, load, r1, l1)
        rpm, load = r1, l1
        for _ in range(int(rng.uniform(*hold_s) * rate_hz)):
            emit(rpm + rng.gauss(0, 5.0), load + rng.gauss(0, 0.3), hold=rc)

    h = hazards or Hazards()
    for st in out:
        if h.knock_at is not None and st.t >= h.knock_at:
            st.knock_count = 1
        if h.lambda_fault_at is not None and h.lambda_fault_at <= st.t < h.lambda_fault_at + h.lambda_fault_s:
            st.lambda_status = 3          # anything but 6 (Operating)
        if h.ect_spike_at is not None and h.ect_spike_at <= st.t < h.ect_spike_at + h.ect_spike_s:
            st.ect_c = h.ect_spike_c
    return out


# ---------------------------------------------------------------- car
class SimCar:
    """Turns DriveStates into Samples using the *live* map table (so writes change the lambda)."""

    def __init__(self, true_table: FuelTable, map_table: FuelTable, seed: int = 0,
                 true_delay: DelayConfig | None = None, noise: float = 0.006,
                 cll: bool = False, cll_rate: float = 0.5, cll_limit_pct: float = 10.0) -> None:
        self.true = true_table
        self.map = map_table
        self.rng = random.Random(seed + 7)
        self.delay = true_delay or DelayConfig()
        self.noise = noise
        self.cll = cll
        self.cll_rate = cll_rate            # trim %/s per % lambda error
        self.cll_limit = cll_limit_pct
        self.trim = 0.0
        self._hist: deque[tuple[float, float]] = deque()   # (t, produced lambda)
        self._last_t: float | None = None

    def delay_for(self, rpm: float) -> float:
        return interp(self.delay.rpm_points, self.delay.delay_s, rpm)

    def produced_lambda(self, st: DriveState) -> float:
        if st.inj_pw_ms <= 0.0:
            return AIR_LAMBDA
        tgt = target_lambda(st.load)
        ratio = self.true.lookup(st.rpm, st.load) / self.map.lookup(st.rpm, st.load)
        return tgt * ratio / (1.0 + self.trim / 100.0) / (1.0 + st.accel_enrich / 100.0)

    def sample(self, st: DriveState) -> Sample:
        trim_now = self.trim
        self._hist.append((st.t, self.produced_lambda(st)))
        while len(self._hist) > 1 and st.t - self._hist[1][0] > 3.0:
            self._hist.popleft()
        want = st.t - self.delay_for(st.rpm)
        times = [h[0] for h in self._hist]
        i = min(max(bisect.bisect_left(times, want), 0), len(times) - 1)
        if i > 0 and abs(times[i - 1] - want) <= abs(times[i] - want):
            i -= 1
        lam = self._hist[i][1]
        lam = lam * (1.0 + self.rng.gauss(0.0, self.noise))
        tgt = target_lambda(st.load)

        dt = 0.0 if self._last_t is None else st.t - self._last_t
        self._last_t = st.t
        if self.cll and st.inj_pw_ms > 0 and st.accel_enrich == 0 and lam < 1.3:
            self.trim += self.cll_rate * dt * (lam / tgt - 1.0) * 100.0
            self.trim = min(max(self.trim, -self.cll_limit), self.cll_limit)

        return Sample(t=st.t, rpm=st.rpm, load=st.load, lambda1=lam, lambda_target=tgt,
                      ect_c=st.ect_c, iat_c=st.iat_c, tps=st.tps, cll_trim_pct=trim_now,
                      accel_enrich=st.accel_enrich, inj_pw_ms=st.inj_pw_ms,
                      lambda_status=st.lambda_status, knock_count=st.knock_count)


# ---------------------------------------------------------------- closed loop
@dataclass
class Write:
    t: float
    row: int
    col: int
    old: float
    new: float


@dataclass
class LoopResult:
    table: FuelTable
    baseline: FuelTable
    engine: CorrectionEngine
    governor: SafetyGovernor
    writes: list[Write] = field(default_factory=list)
    refusals: dict[str, int] = field(default_factory=dict)
    freeze_t: float | None = None
    touched: set[tuple[int, int]] = field(default_factory=set)   # cells given any weight by any operating point


def run_closed_loop(trace: list[DriveState], car: SimCar, cfg: Config | None = None,
                    review_every: int = 5, resolution: float | None = 0.1) -> LoopResult:
    """Full assist loop without app.py: governor.observe -> engine.feed -> review -> write -> reset.

    Each review tick writes at most one cell: the largest-error proposal the governor allows
    (a proposal blocked by e.g. cooldown must not starve the others).
    """
    cfg = cfg or Config()
    table = car.map                       # engine, writer and car share the live table
    baseline = table.copy()
    engine = CorrectionEngine(table, cfg)
    gov = SafetyGovernor(cfg.safety, baseline, resolution=resolution)
    writer = MemoryWriter(table)
    res = LoopResult(table, baseline, engine, gov)

    for i, st in enumerate(trace):
        s = car.sample(st)
        for r, c, w in table.weights(s.rpm, s.load):
            if w > 0:
                res.touched.add((r, c))
        gov.observe(s)
        gov.check_link(s.t)
        if gov.frozen_reason and res.freeze_t is None:
            res.freeze_t = s.t
        engine.feed(s)
        if i % review_every:
            continue
        for p in engine.ready():
            d = gov.review(p, s.t)
            if not d.allowed:
                key = d.reason.split(":")[0]
                res.refusals[key] = res.refusals.get(key, 0) + 1
                continue
            old = table.values[p.row][p.col]
            if not writer.write_cell(p.row, p.col, d.value):
                gov.freeze("write verify failed")
                break
            gov.record_write(p.row, p.col, s.t)
            engine.reset_neighbours(p.row, p.col)
            res.writes.append(Write(s.t, p.row, p.col, old, writer.read_cell(p.row, p.col)))
            break
    return res


def simulate(seed: int = 0, duration_s: float = 600.0, error_pct: float = 10.0,
             cfg: Config | None = None, true_delay_scale: float = 1.0, cll: bool = False,
             hazards: Hazards | None = None, **trace_kw) -> tuple[LoopResult, FuelTable, list[DriveState]]:
    """One-call scenario: returns (loop result, true VE table, trace)."""
    cfg = cfg or Config()
    true, mapped = make_tables(seed, error_pct)
    d = cfg.delay
    true_delay = replace(d, delay_s=[x * true_delay_scale for x in d.delay_s])
    trace = drive_trace(seed, duration_s, hazards=hazards, **trace_kw)
    car = SimCar(true, mapped, seed, true_delay=true_delay, cll=cll)
    return run_closed_loop(trace, car, cfg), true, trace
