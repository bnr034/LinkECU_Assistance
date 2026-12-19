import pytest

from linkecu_assist.config import DelayConfig
from linkecu_assist.delay import DelayAligner, interp

from helpers import steady


def test_interp_clamps_and_interpolates():
    xs, ys = [800, 1500, 3000], [0.6, 0.35, 0.2]
    assert interp(xs, ys, 0) == 0.6
    assert interp(xs, ys, 9000) == 0.2
    assert interp(xs, ys, 2250) == pytest.approx(0.275)


@pytest.mark.parametrize("rpm,delay", [(3000, 0.20), (800, 0.60), (4000, 0.16), (9000, 0.08)])
def test_pairs_with_origin_delay_seconds_earlier(rpm, delay):
    a = DelayAligner(DelayConfig())
    assert a.delay_for(rpm) == pytest.approx(delay)
    samples = steady(0.0, 100, rpm=rpm)                     # 0.00 .. 1.98 s at 50 Hz
    got = None
    for s in samples:
        got = a.push(s, True)
    origin, valid = got
    assert valid is True
    assert origin.t == pytest.approx(samples[-1].t - delay, abs=0.0101)


def test_none_until_buffer_reaches_back():
    a = DelayAligner(DelayConfig())
    samples = steady(0.0, 30, rpm=3000)                     # delay 0.2 s
    out = [a.push(s, True) for s in samples]
    first = next(i for i, o in enumerate(out) if o is not None)
    assert samples[first].t == pytest.approx(0.2)
    assert out[first][0].t == 0.0


def test_origin_validity_is_carried():
    a = DelayAligner(DelayConfig())
    samples = steady(0.0, 21, rpm=3000)                     # delay 0.2 s
    for i, s in enumerate(samples):
        res = a.push(s, i != 10)                            # sample at t=0.20 marked invalid
    # the sample at t=0.40 pairs with t=0.20 and must carry its invalid flag
    assert res[0].t == pytest.approx(0.2) and res[1] is False


def test_bad_delay_table():
    with pytest.raises(ValueError):
        DelayAligner(DelayConfig(rpm_points=[1000], delay_s=[0.3]))
    with pytest.raises(ValueError):
        DelayAligner(DelayConfig(rpm_points=[1000, 2000], delay_s=[0.3]))


def test_no_pairing_across_a_data_gap():
    a = DelayAligner(DelayConfig(rpm_points=[0, 10000], delay_s=[0.2, 0.2]))
    for s in steady(0.0, 10):                                  # 0.00 .. 0.18
        a.push(s, True)
    # now = 1.0, want = 0.8; nearest buffered sample is 0.18 -> too far, must not pair
    assert a.push(steady(1.0, 1)[0], True) is None
