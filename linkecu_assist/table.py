"""Fuel table model with PCLink-style axes and bilinear interpolation weights."""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field


def _axis_pos(axis: list[float], x: float) -> tuple[int, float]:
    """Return (lower index, fraction 0..1 toward next index), clamped to the axis ends."""
    if x <= axis[0]:
        return 0, 0.0
    if x >= axis[-1]:
        return len(axis) - 1, 0.0
    i = bisect.bisect_right(axis, x) - 1
    span = axis[i + 1] - axis[i]
    return i, (x - axis[i]) / span


@dataclass
class FuelTable:
    """rpm_axis = columns, load_axis = rows. values[row][col]."""

    rpm_axis: list[float]
    load_axis: list[float]
    values: list[list[float]] = field(default_factory=list)

    def __post_init__(self) -> None:
        for name, axis in (("rpm_axis", self.rpm_axis), ("load_axis", self.load_axis)):
            if len(axis) < 2 or any(b <= a for a, b in zip(axis, axis[1:])):
                raise ValueError(f"{name} must have >=2 strictly increasing values")
        if not self.values:
            self.values = [[0.0] * len(self.rpm_axis) for _ in self.load_axis]
        if len(self.values) != len(self.load_axis) or any(len(r) != len(self.rpm_axis) for r in self.values):
            raise ValueError("values shape must be len(load_axis) x len(rpm_axis)")

    @property
    def shape(self) -> tuple[int, int]:
        return len(self.load_axis), len(self.rpm_axis)

    def weights(self, rpm: float, load: float) -> list[tuple[int, int, float]]:
        """Bilinear weights of the (up to) 4 cells the ECU blends at this operating point.

        Returns [(row, col, weight)] with weights summing to 1 and zero weights dropped.
        """
        c, fc = _axis_pos(self.rpm_axis, rpm)
        r, fr = _axis_pos(self.load_axis, load)
        out: dict[tuple[int, int], float] = {}
        for dr, wr in ((0, 1 - fr), (1, fr)):
            for dc, wc in ((0, 1 - fc), (1, fc)):
                w = wr * wc
                if w <= 0:
                    continue
                key = (min(r + dr, len(self.load_axis) - 1), min(c + dc, len(self.rpm_axis) - 1))
                out[key] = out.get(key, 0.0) + w
        return [(rr, cc, w) for (rr, cc), w in out.items()]

    def lookup(self, rpm: float, load: float) -> float:
        return sum(self.values[r][c] * w for r, c, w in self.weights(rpm, load))

    def copy(self) -> "FuelTable":
        return FuelTable(list(self.rpm_axis), list(self.load_axis), [list(r) for r in self.values])
