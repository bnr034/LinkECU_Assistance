"""End-to-end: simulated FuryX road drive, map with per-cell VE error, full closed loop."""
import pytest

from linkecu_assist.config import Config
from linkecu_assist.sim import (Hazards, SimCar, default_hold_cells, drive_trace, make_tables,
                                run_closed_loop, simulate)

CFG = Config()
CONVERGE_PCT = 2.5
DRIVE_S = 600.0          # 10 min of simulated driving (~0.8 s wall time)


def cells(table):
    rows, cols = table.shape
    return [(r, c) for r in range(rows) for c in range(cols)]


def check_invariants(res, cfg=CFG):
    """Safety properties that must hold for every run."""
    lim = cfg.safety.max_total_pct / 100
    step = cfg.safety.max_step_pct / 100
    for r, c in cells(res.table):
        base, now = res.baseline.values[r][c], res.table.values[r][c]
        assert abs(now / base - 1) <= lim + 1e-9, (r, c, base, now)
        if (r, c) not in res.touched:
            assert now == base, f"never-visited cell {(r, c)} changed"
    last = {}
    for w in res.writes:
        assert abs(w.new / w.old - 1) <= step + 1e-9
        if (w.row, w.col) in last:
            assert w.t - last[(w.row, w.col)] >= cfg.safety.cell_cooldown_s
        last[(w.row, w.col)] = w.t
        if res.table.load_axis[w.row] >= cfg.safety.enrich_only_load:
            assert w.new > w.old, "leaned a cell in the enrich-only zone"
    if res.freeze_t is not None:
        assert all(w.t < res.freeze_t for w in res.writes), "write after freeze"


def convergence(res, true):
    """Per hold cell: (start error %, end error %). Excludes enrich-only cells whose map is rich,
    which the governor must (correctly) refuse to lean."""
    out = {}
    for r, c in default_hold_cells():
        tv = true.values[r][c]
        start, end = res.baseline.values[r][c] / tv - 1, res.table.values[r][c] / tv - 1
        if res.table.load_axis[r] >= CFG.safety.enrich_only_load and start > 0:
            assert res.table.values[r][c] >= res.baseline.values[r][c]
            continue
        out[(r, c)] = (100 * start, 100 * end)
    return out


@pytest.mark.parametrize("seed,delay_scale,cll", [
    (0, 1.0, False), (1, 1.0, False), (2, 1.0, False), (3, 1.0, False),
    (0, 1.3, True),      # real exhaust delay 30% longer than configured + ECU closed loop active
    (2, 0.7, True),      # real delay 30% shorter
])
def test_visited_cells_converge_to_true_ve(seed, delay_scale, cll):
    res, true, _ = simulate(seed=seed, duration_s=DRIVE_S, error_pct=10.0,
                            true_delay_scale=delay_scale, cll=cll)
    check_invariants(res)
    assert res.governor.frozen_reason == ""
    conv = convergence(res, true)
    starts = [abs(s) for s, _ in conv.values()]
    ends = {k: abs(e) for k, (_, e) in conv.items()}
    assert max(starts) > 5.0                                 # there was real error to fix
    bad = {k: round(v, 2) for k, v in ends.items() if v > CONVERGE_PCT}
    assert not bad, f"cells not within {CONVERGE_PCT}% of true VE: {bad}"
    assert sum(ends.values()) / len(ends) < 1.5
    # writes only where the car actually dwelt (no smearing onto unvisited neighbours)
    assert {(w.row, w.col) for w in res.writes} <= set(default_hold_cells())


def test_large_map_error_stops_at_session_limit():
    res, true, _ = simulate(seed=3, duration_s=DRIVE_S, error_pct=25.0)
    check_invariants(res)
    lim = CFG.safety.max_total_pct
    moved = [abs(res.table.values[r][c] / res.baseline.values[r][c] - 1) * 100 for r, c in cells(res.table)]
    assert max(moved) <= lim + 1e-9
    assert sum(m > lim - 0.2 for m in moved) >= 3           # several cells ran into the cap
    assert res.refusals.get("session limit reached for cell", 0) > 0


@pytest.mark.parametrize("hazards,reason", [
    (Hazards(knock_at=150.0), "knock detected"),
    (Hazards(lambda_fault_at=150.0), "CAN Lambda fault"),
    (Hazards(ect_spike_at=150.0), "ECT too high"),
])
def test_no_write_after_freeze(hazards, reason):
    res, _, _ = simulate(seed=1, duration_s=300.0, hazards=hazards)
    assert res.governor.frozen_reason == reason
    assert res.freeze_t == pytest.approx(150.0, abs=0.03)
    assert any(w.t < 150.0 for w in res.writes)              # it was tuning before
    assert all(w.t < res.freeze_t for w in res.writes)
    assert res.refusals.get("frozen", 0) > 0                  # and kept wanting to after
    check_invariants(res)


def test_cold_engine_never_writes():
    true, mapped = make_tables(4, 10.0)
    trace = drive_trace(4, 120.0, ect_c=60.0)
    res = run_closed_loop(trace, SimCar(true, mapped, 4), CFG)
    assert res.writes == [] and res.engine.used == 0
    assert res.table.values == res.baseline.values


def test_paused_never_writes(monkeypatch):
    from linkecu_assist import sim

    class Paused(sim.SafetyGovernor):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.paused = True

    monkeypatch.setattr(sim, "SafetyGovernor", Paused)
    true, mapped = make_tables(5, 10.0)
    res = run_closed_loop(drive_trace(5, 120.0), SimCar(true, mapped, 5), CFG)
    assert res.writes == [] and res.refusals.get("paused", 0) > 0
    assert res.table.values == res.baseline.values


def test_simulation_is_deterministic():
    a, _, ta = simulate(seed=7, duration_s=120.0)
    b, _, tb = simulate(seed=7, duration_s=120.0)
    assert [(s.t, s.rpm, s.load) for s in ta] == [(s.t, s.rpm, s.load) for s in tb]
    assert [(w.t, w.row, w.col, w.new) for w in a.writes] == [(w.t, w.row, w.col, w.new) for w in b.writes]
    assert a.writes


def test_sim_physics_lean_when_map_ve_low():
    """Map VE below true -> ECU under-fuels -> measured lambda above target, by the VE ratio."""
    true, _ = make_tables(0, 0.0)
    mapped = true.copy()
    mapped.values = [[v * 0.9 for v in row] for row in mapped.values]
    car = SimCar(true, mapped, 0, noise=0.0)
    trace = drive_trace(0, 30.0)
    samples = [car.sample(st) for st in trace]
    # settled hold samples: the whole delay window behind them is the same hold
    settled = [s for i, (s, st) in enumerate(zip(samples, trace))
               if st.hold and i >= 50 and all(p.hold == st.hold for p in trace[i - 50:i])]
    assert len(settled) > 100
    for s in settled:
        # 0.5%: hold-point load noise moves the *current* target slightly vs the origin's target
        assert s.lambda1 / s.lambda_target == pytest.approx(1 / 0.9, rel=5e-3)


def test_trace_contains_transients_and_overrun():
    trace = drive_trace(0, 300.0)
    assert any(st.accel_enrich > 0 for st in trace)
    assert any(st.inj_pw_ms == 0 for st in trace)
    assert sum(st.hold is not None for st in trace) > 0.6 * len(trace)
    dts = {round(b.t - a.t, 6) for a, b in zip(trace, trace[1:])}
    assert dts == {0.02}
