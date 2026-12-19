import itertools
import random

import pytest

from linkecu_assist.table import FuelTable

RPM = [1000.0, 2000.0, 4000.0, 7000.0]
LOAD = [20.0, 60.0, 100.0]


def table():
    return FuelTable(RPM, LOAD, [[10.0 * r + c for c in range(len(RPM))] for r in range(len(LOAD))])


def test_weights_sum_to_one_everywhere():
    t = table()
    rng = random.Random(1)
    pts = [(rng.uniform(0, 9000), rng.uniform(0, 140)) for _ in range(500)]
    pts += list(itertools.product(RPM + [0.0, 9999.0], LOAD + [0.0, 999.0]))
    for rpm, load in pts:
        w = t.weights(rpm, load)
        assert 1 <= len(w) <= 4
        assert sum(x for *_, x in w) == pytest.approx(1.0, abs=1e-12)
        assert all(x > 0 for *_, x in w)


def test_exact_breakpoint_is_single_cell():
    assert table().weights(2000, 60) == [(1, 1, 1.0)]


@pytest.mark.parametrize("rpm,load,cell", [
    (0, 0, (0, 0)), (99999, 0, (0, 3)), (0, 999, (2, 0)), (99999, 999, (2, 3)),
    (1000, 20, (0, 0)), (7000, 100, (2, 3)),
])
def test_corners_and_clamping(rpm, load, cell):
    assert table().weights(rpm, load) == [(*cell, 1.0)]


def test_clamped_on_one_axis_interpolates_the_other():
    w = dict(((r, c), x) for r, c, x in table().weights(500, 40))   # rpm below axis, load mid
    assert w == pytest.approx({(0, 0): 0.5, (1, 0): 0.5})


def test_lookup_is_bilinear():
    t = table()
    # midway between rpm 2000/4000 (cols 1,2) and loads 60/100 (rows 1,2)
    expect = (t.values[1][1] + t.values[1][2] + t.values[2][1] + t.values[2][2]) / 4
    assert t.lookup(3000, 80) == pytest.approx(expect)
    # 25% toward next rpm, on a load breakpoint
    assert t.lookup(1250, 60) == pytest.approx(0.75 * t.values[1][0] + 0.25 * t.values[1][1])
    # lookup of a plane is exact anywhere inside
    plane = FuelTable(RPM, LOAD, [[0.01 * r + 0.5 * l for r in RPM] for l in LOAD])
    assert plane.lookup(3333, 77) == pytest.approx(0.01 * 3333 + 0.5 * 77)


def test_invalid_axes_and_shape():
    with pytest.raises(ValueError):
        FuelTable([1000, 1000], LOAD)
    with pytest.raises(ValueError):
        FuelTable([1000], LOAD)
    with pytest.raises(ValueError):
        FuelTable(RPM, LOAD, [[1.0] * 4] * 2)


def test_copy_is_deep():
    t = table()
    c = t.copy()
    c.values[0][0] = -1
    assert t.values[0][0] == 0.0
