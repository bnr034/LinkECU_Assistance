"""Fuel table CSV load/save.

Format (matches a copy/paste of the PCLink table into a spreadsheet, with load ascending):
    first row    : blank cell, then the RPM axis (columns)
    first column : load axis (rows), ascending top -> bottom
    body         : table values (VE % in modelled fuel mode)
"""
from __future__ import annotations

import csv
from pathlib import Path

from .table import FuelTable


def load_table_csv(path: str | Path) -> FuelTable:
    with Path(path).open(newline="") as f:
        rows = [r for r in csv.reader(f) if any(cell.strip() for cell in r)]
    if len(rows) < 3:
        raise ValueError(f"{path}: need a header row and at least 2 load rows")
    header = rows[0]
    if header[0].strip():
        raise ValueError(f"{path}: top-left cell must be blank (first row = blank + RPM axis)")
    try:
        rpm_axis = [float(x) for x in header[1:] if x.strip()]
        load_axis: list[float] = []
        values: list[list[float]] = []
        for i, r in enumerate(rows[1:], start=2):
            cells = [x for x in r if x.strip()]
            if len(cells) != len(rpm_axis) + 1:
                raise ValueError(f"{path}: line {i} has {len(cells) - 1} values, expected {len(rpm_axis)}")
            load_axis.append(float(cells[0]))
            values.append([float(x) for x in cells[1:]])
    except ValueError as e:
        if str(e).startswith(str(path)):
            raise
        raise ValueError(f"{path}: non-numeric cell ({e})") from e
    if any(b <= a for a, b in zip(load_axis, load_axis[1:])):
        raise ValueError(f"{path}: load axis must be strictly ascending top -> bottom")
    return FuelTable(rpm_axis, load_axis, values)


def _fmt(x: float) -> str:
    return f"{x:g}"


def save_table_csv(table: FuelTable, path: str | Path, decimals: int = 1) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow([""] + [_fmt(x) for x in table.rpm_axis])
        for load, row in zip(table.load_axis, table.values):
            w.writerow([_fmt(load)] + [f"{v:.{decimals}f}" for v in row])
