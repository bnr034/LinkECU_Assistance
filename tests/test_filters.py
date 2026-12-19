from dataclasses import replace

import pytest

from linkecu_assist.config import FilterConfig
from linkecu_assist.filters import SampleFilter

from helpers import steady


def warm_filter(cfg=None):
    f = SampleFilter(cfg or FilterConfig())
    for s in steady(0.0, 50):
        f.accept(s)
    return f


def test_steady_warm_sample_accepted():
    f = warm_filter()
    assert f.accept(steady(1.0, 1)[0])
    assert f.last_reason == ""


@pytest.mark.parametrize("change,reason", [
    (dict(ect_c=60.0), "engine cold"),
    (dict(inj_pw_ms=0.0), "overrun / fuel cut"),
    (dict(accel_enrich=5.0), "accel enrichment active"),
    (dict(lambda_status=3), "lambda sensor not operating"),
    (dict(lambda1=1.5), "lambda out of range"),
    (dict(lambda1=0.5), "lambda out of range"),
    (dict(lambda_target=0.0), "lambda out of range"),
])
def test_rejections(change, reason):
    f = warm_filter()
    s = replace(steady(1.0, 1)[0], **change)
    assert not f.accept(s)
    assert f.last_reason == reason


@pytest.mark.parametrize("field,jump", [("rpm", 300.0), ("load", 15.0), ("tps", 20.0)])
def test_not_steady_rejected(field, jump):
    f = warm_filter()
    s = steady(1.0, 1)[0]
    assert not f.accept(replace(s, **{field: getattr(s, field) + jump}))
    assert f.last_reason == "not steady"


@pytest.mark.parametrize("change", [dict(inj_pw_ms=0.0), dict(accel_enrich=5.0), dict(lambda_status=3)])
def test_recovery_delay_after_transient(change):
    cfg = FilterConfig()
    f = warm_filter(cfg)
    t_event = 1.0
    assert not f.accept(replace(steady(t_event, 1)[0], **change))
    after = steady(t_event + 0.02, 100)                 # 2 s of clean data
    results = [(s.t, f.accept(s)) for s in after]
    blocked = [t for t, ok in results if not ok]
    ok = [t for t, ok in results if ok]
    assert blocked and max(blocked) < t_event + cfg.recovery_s
    assert ok and min(ok) >= t_event + cfg.recovery_s
    assert all(t >= t_event + cfg.recovery_s for t in ok)


def test_cold_engine_does_not_start_recovery_hold():
    f = warm_filter()
    assert not f.accept(steady(1.0, 1, ect_c=60.0)[0])
    assert f.accept(steady(1.02, 1)[0])


def test_gap_in_data_is_not_steady():
    f = warm_filter()
    assert f.accept(steady(1.0, 1)[0])
    jumped = steady(1.6, 1, rpm=5000.0, load=150.0)[0]       # 0.6 s gap, big jump
    assert not f.accept(jumped)
    assert not f.accept(steady(1.62, 1, rpm=5000.0, load=150.0)[0])  # recovery hold after gap


def test_burst_of_same_timestamp_is_not_steady():
    f = warm_filter()
    assert f.accept(steady(1.0, 1)[0])
    assert not f.accept(steady(1.0, 1, rpm=5000.0)[0])
