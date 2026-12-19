from dataclasses import replace

import pytest

from linkecu_assist.config import Config
from linkecu_assist.engine import CellStats, CorrectionEngine
from linkecu_assist.table import FuelTable

from helpers import steady

RPM = [1000.0, 2000.0, 3000.0, 4000.0]
LOAD = [30.0, 60.0, 90.0, 120.0]


def engine(cfg=None):
    t = FuelTable(RPM, LOAD, [[50.0] * len(RPM) for _ in LOAD])
    return CorrectionEngine(t, cfg or Config())


def feed(e, samples):
    for s in samples:
        e.feed(s)


def only(props, r, c):
    [p] = [p for p in props if (p.row, p.col) == (r, c)]
    return p


def test_lean_reading_proposes_more_fuel():
    e = engine()
    feed(e, steady(0.0, 150, rpm=3000, load=60, lambda1=1.05, lambda_target=1.0))
    p = only(e.ready(), 1, 2)
    assert p.factor > 1.0
    assert p.factor == pytest.approx(1 + 0.7 * 0.05)
    assert p.new > p.old


def test_rich_reading_proposes_less_fuel():
    e = engine()
    feed(e, steady(0.0, 150, rpm=3000, load=60, lambda1=0.90, lambda_target=1.0))
    assert only(e.ready(), 1, 2).factor == pytest.approx(1 - 0.7 * 0.10)


def test_cll_trim_folded_in():
    # On target only because closed loop is adding 6% fuel -> the map is 6% short.
    e = engine()
    feed(e, steady(0.0, 150, rpm=3000, load=60, lambda1=1.0, lambda_target=1.0, cll_trim_pct=6.0))
    assert only(e.ready(), 1, 2).factor == pytest.approx(1 + 0.7 * 0.06)
    # Lean 3% while CLL is already pulling 3% -> map is right.
    e = engine()
    feed(e, steady(0.0, 150, rpm=3000, load=60, lambda1=1.03, lambda_target=1.0, cll_trim_pct=-1 / 1.03 * 3))
    assert e.ready() == []


def test_cll_trim_ignored_when_disabled():
    cfg = Config()
    cfg.tune.include_cll_trim = False
    e = engine(cfg)
    feed(e, steady(0.0, 150, rpm=3000, load=60, lambda1=1.0, lambda_target=1.0, cll_trim_pct=6.0))
    assert e.ready() == []


def test_deadband_and_min_weight():
    e = engine()
    feed(e, steady(0.0, 150, rpm=3000, load=60, lambda1=1.01, lambda_target=1.0))
    assert e.ready() == []                                  # 0.7% < 1% deadband
    e = engine()
    feed(e, steady(0.0, 20, rpm=3000, load=60, lambda1=1.10, lambda_target=1.0))
    assert e.ready() == []                                  # not enough samples yet


def test_noisy_cell_rejected():
    e = engine()
    ss = steady(0.0, 300, rpm=3000, load=60, lambda_target=1.0)
    feed(e, [replace(s, lambda1=1.10 if i % 2 else 0.98) for i, s in enumerate(ss)])
    assert e.stats[1][2].std > e.cfg.tune.max_ratio_std
    assert e.ready() == []


def test_blended_point_spreads_weight():
    e = engine()
    feed(e, steady(0.0, 150, rpm=2500, load=75, lambda1=1.05, lambda_target=1.0))
    w = {(r, c): e.stats[r][c].w for r in range(4) for c in range(4) if e.stats[r][c].w}
    assert set(w) == {(1, 1), (1, 2), (2, 1), (2, 2)}
    assert len({round(x, 9) for x in w.values()}) == 1


def test_target_and_trim_come_from_origin_sample():
    """Gas at the sensor was fuelled for the origin's target, not the current one."""
    e = engine()
    a = steady(0.0, 100, rpm=3000, load=60, lambda1=0.90, lambda_target=0.90)
    feed(e, a)
    w_before = e.stats[1][2].w
    assert e.stats[1][2].mean == pytest.approx(1.0)
    # current target jumps to 1.0 while measured gas still belongs to the 0.90-target origin
    b = steady(2.0, 5, rpm=3000, load=60, lambda1=0.90, lambda_target=1.0)
    feed(e, b)
    assert e.stats[1][2].w > w_before
    assert e.stats[1][2].mean == pytest.approx(1.0)


def test_reset_discards_gas_still_in_exhaust():
    e = engine()
    feed(e, steady(0.0, 100, rpm=3000, load=60, lambda1=1.05))     # 3000 rpm -> 0.2 s delay
    e.reset_neighbours(1, 2)
    assert all(e.stats[r][c].w == 0 for r in range(0, 3) for c in range(1, 4))
    feed(e, steady(2.0, 10, rpm=3000, load=60, lambda1=1.05))       # 0.18 s: all origins pre-reset
    assert e.stats[1][2].w == 0
    feed(e, steady(2.2, 40, rpm=3000, load=60, lambda1=1.05))   # past post_write_hold_s (0.5 s)
    assert e.stats[1][2].w > 0


def test_rejected_data_not_learned():
    e = engine()
    feed(e, steady(0.0, 150, rpm=3000, load=60, lambda1=1.05, ect_c=50.0))
    feed(e, steady(3.0, 150, rpm=3000, load=60, lambda1=1.05, inj_pw_ms=0.0))
    assert e.used == 0 and e.ready() == []


def test_cellstats():
    st = CellStats()
    assert st.mean == 1.0 and st.std == 0.0
    st.add(1.0, 1.0)
    st.add(1.2, 1.0)
    assert st.mean == pytest.approx(1.1) and st.std == pytest.approx(0.1)
