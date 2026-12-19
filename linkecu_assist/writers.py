"""Table writers. The app only ever writes through a writer, after the safety governor allows it."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Protocol

from .table import FuelTable


class TableWriter(Protocol):
    def write_cell(self, row: int, col: int, value: float) -> bool:
        """Write and verify. Return True only if the read-back matches."""

    def read_cell(self, row: int, col: int) -> float: ...


class MemoryWriter:
    """Writes to an in-memory table. Used for dry runs, replays and the simulator."""

    def __init__(self, table: FuelTable, decimals: int = 1) -> None:
        self.table = table
        self.decimals = decimals

    def write_cell(self, row: int, col: int, value: float) -> bool:
        self.table.values[row][col] = round(value, self.decimals)
        return True

    def read_cell(self, row: int, col: int) -> float:
        return self.table.values[row][col]


class EditLog:
    """Append-only JSONL record of every write, with old/new so a session can be undone."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, row: int, col: int, rpm: float, load: float, old: float, new: float, **extra) -> None:
        entry = {"ts": time.time(), "row": row, "col": col, "rpm": rpm, "load": load, "old": old, "new": new, **extra}
        with self.path.open("a") as f:
            f.write(json.dumps(entry) + "\n")


class PCLinkUIWriter:
    """Drives PCLink's fuel table on Windows. NOT ENABLED until the phase-1 spike on a real install.

    Unverified (see plan doc, section 7): whether PCLink 7.x exposes table cells through
    Windows UI Automation, and how to move the selection to an exact cell by keyboard.
    Known from G4+ tutorials (HP Academy): typing a value + Enter sets the selected cell,
    Space jumps to the active cell, F4 stores. We deliberately never send F4 while driving.
    Run tools/pclink_probe.py on the laptop first; its output decides how this class is finished.
    """

    def __init__(self, *_, **__) -> None:
        raise NotImplementedError(
            "PCLinkUIWriter is disabled until tools/pclink_probe.py has been run on the tuning laptop "
            "and cell navigation + read-back are verified. Use --dry-run (MemoryWriter) meanwhile."
        )
