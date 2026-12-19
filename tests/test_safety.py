from dataclasses import replace

import pytest

from linkecu_assist.config import SafetyConfig
from linkecu_assist.engine import Proposal
from linkecu_assist.safety import SafetyGovernor
from linkecu_assist.table import FuelTable

from helpers import steady

RPM = [1000.0, 2000.0, 3000.0, 4000.0]
LOAD = [30.0, 60.0, 90.0, 120.0]          # row 3 is at enrich_only_load (120)


def gov(base=50.0, cfg=None, **kw):
    t = FuelTable(RPM, LOAD, [[base] * len(RPM) for _ in LOAD])
    g = SafetyGovernor(cfg or SafetyConfig(), t, **kw)
    return g, t


def prop(old=50.0, factor=1.2, row=1, col=1, max_load=60.0):
    return Proposal(row, col, old, factor, samples=50, std=0.005, max_load_seen=max_load)


def test_step_clamp_both_ways():
    g, _ = gov()
    assert g.review(prop(factor=1.30), 0).value == pytest.approx(52.5)
    assert g.review(prop(factor=0.70), 0).value == pytest.approx(47.5)
    d = g.review(prop(factor=1.02), 0)
    assert d.allowed and d.value == pytest.approx(51.0)


def walk(g, base, factor, n=10):
    """Repeatedly apply a proposal, respecting cooldown, like the app would."""
    v, t, vals, reasons = base, 0.0, [], []
    for _ in range(n):
        d = g.review(prop(old=v, factor=factor), t)
        reasons.append(d.reason)
        if d.allowed:
            assert abs(d.value / v - 1) <= g.cfg.max_step_pct / 100 + 1e-12
            v = round(d.value, 1)              # what MemoryWriter stores
            g.record_write(1, 1, t)
            vals.append(v)
        t += g.cfg.cell_cooldown_s + 0.1
    return v, vals, reasons


@pytest.mark.parametrize("base", [50.0, 43.3, 61.7, 88.8])
@pytest.mark.parametrize("factor", [1.3, 0.7])
def test_session_total_clamped_vs_baseline_even_after_rounding(base, factor):
    g, _ = gov(base)
    v, vals, reasons = walk(g, base, factor)
    lim = g.cfg.max_total_pct / 100
    assert all(base * (1 - lim) - 1e-9 <= x <= base * (1 + lim) + 1e-9 for x in vals)
    assert abs(v / base - 1) > lim - 0.005                  # actually got to the limit
    assert reasons[-1] == "session limit reached for cell"


def test_cooldown():
    g, _ = gov()
    assert g.review(prop(), 0.0).allowed
    g.record_write(1, 1, 0.0)
    assert g.review(prop(), 5.0).reason == "cell cooldown"
    assert g.review(prop(col=2), 5.0).allowed               # other cells unaffected
    assert g.review(prop(), 10.01).allowed


def test_enrich_only_zone_refuses_lean_correction():
    g, _ = gov()
    d = g.review(prop(factor=0.95, max_load=125.0), 0)
    assert not d.allowed and d.reason.startswith("enrich-only")
    assert g.review(prop(factor=1.05, max_load=125.0), 0).allowed


def test_enrich_only_applies_to_cell_at_high_load_breakpoint_even_if_reached_from_below():
    g, _ = gov()
    # row 3 = 120 kPa cell, only seen by blending from 110 kPa
    d = g.review(prop(factor=0.95, row=3, max_load=110.0), 0)
    assert not d.allowed and d.reason.startswith("enrich-only")
    assert g.review(prop(factor=0.95, row=2, max_load=110.0), 0).allowed


def observe_ok(g, t0=0.0, n=5, **kw):
    for s in steady(t0, n, **kw):
        g.observe(s)


@pytest.mark.parametrize("bad,reason", [
    (dict(knock_count=4), "knock detected"),
    (dict(lambda_status=3), "CAN Lambda fault"),
    (dict(ect_c=110.0), "ECT too high"),
    (dict(iat_c=65.0), "IAT too high"),
])
def test_freezes_and_blocks_writes(bad, reason):
    g, _ = gov()
    observe_ok(g, knock_count=3)
    assert g.frozen_reason == "" and g.review(prop(), 0.1).allowed
    g.observe(replace(steady(0.2, 1, knock_count=3)[0], **bad))
    assert g.frozen_reason == reason
    observe_ok(g, 0.3, knock_count=4)                       # back to normal: still frozen
    d = g.review(prop(), 100.0)
    assert not d.allowed and d.reason == f"frozen: {reason}"
    g.clear_freeze()
    assert g.review(prop(), 100.0).allowed


def test_lean_under_load_needs_to_persist():
    g, _ = gov()
    observe_ok(g)
    lean = dict(load=130.0, lambda1=0.97, lambda_target=0.82)
    g.observe(replace(steady(0.2, 1)[0], **lean))
    g.observe(replace(steady(0.3, 1)[0], **lean))           # 0.1 s lean: overrun air, not a fault
    assert g.frozen_reason == ""
    g.observe(replace(steady(0.4, 1)[0], load=80.0))        # lean episode ends
    for t in (0.5, 0.6, 0.7, 0.8):
        g.observe(replace(steady(t, 1)[0], **lean))
    assert g.frozen_reason == "lean under load"
    assert not g.review(prop(), 100.0).allowed


def test_lambda_warmup_at_key_on_is_not_a_fault():
    g, _ = gov()
    observe_ok(g, lambda_status=3)                           # heating, never operating yet
    assert g.frozen_reason == ""
    observe_ok(g, 0.1)                                       # now operating
    g.observe(replace(steady(0.2, 1)[0], lambda_status=3))   # drop out: fault
    assert g.frozen_reason == "CAN Lambda fault"


def test_sample_gap_freezes():
    g, _ = gov()
    observe_ok(g)
    observe_ok(g, 0.7)                                       # 0.62 s with no data > can_timeout_s
    assert g.frozen_reason == "CAN data gap"


def test_knock_counter_going_backwards_freezes():
    g, _ = gov()
    observe_ok(g, knock_count=9)
    observe_ok(g, 0.1, knock_count=2)
    assert g.frozen_reason.startswith("knock counter went backwards")


def test_first_sample_knock_count_is_baseline_not_knock():
    g, _ = gov()
    observe_ok(g, knock_count=17)
    assert g.frozen_reason == ""


def test_rich_at_load_is_not_a_freeze():
    g, _ = gov()
    observe_ok(g, load=130.0, lambda1=0.80, lambda_target=0.82)
    observe_ok(g, 0.1, load=80.0, lambda1=1.10)             # lean at part load: not this check
    assert g.frozen_reason == ""


def test_can_timeout_freezes():
    g, _ = gov()
    g.check_link(0.0)
    assert g.frozen_reason == "CAN data timeout"            # never received anything
    g, _ = gov()
    observe_ok(g)
    g.check_link(0.08 + 0.4)
    assert g.frozen_reason == ""
    g.check_link(0.08 + 0.51)
    assert g.frozen_reason == "CAN data timeout"
    assert not g.review(prop(), 1.0).allowed


def test_first_freeze_reason_kept():
    g, _ = gov()
    g.freeze("a")
    g.freeze("b")
    assert g.frozen_reason == "a"


def test_paused_blocks():
    g, _ = gov()
    g.paused = True
    assert g.review(prop(), 0).reason == "paused"
    g.paused = False
    assert g.review(prop(), 0).allowed


def test_invalid_values_refused():
    g, _ = gov()
    assert g.review(prop(old=0.0), 0).reason == "invalid value"
    assert g.review(prop(factor=float("nan")), 0).reason == "invalid value"
    assert g.review(prop(factor=-1.0), 0).reason == "invalid value"


def test_baseline_is_snapshot():
    g, t = gov()
    t.values[1][1] = 99.0
    assert g.baseline.values[1][1] == 50.0
