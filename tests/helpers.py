"""Small builders shared by the unit tests."""
from linkecu_assist.sample import Sample


def steady(t0: float, n: int, dt: float = 0.02, **kw) -> list[Sample]:
    """n steady, warm, valid samples starting at t0."""
    base = dict(rpm=3000.0, load=60.0, lambda1=1.0, lambda_target=1.0, ect_c=88.0, tps=33.0)
    base.update(kw)
    return [Sample(t=round(t0 + i * dt, 6), **base) for i in range(n)]
