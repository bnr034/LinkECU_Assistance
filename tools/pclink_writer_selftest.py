"""Offline self-test of the PCLink writer on the tuning PC.

Safety: refuses to run unless the PCLink window title contains the scratch map name you pass
(default "SCRATCH"), so it can't touch a real map. Use it with NO ECU connected.
It writes one cell (+0.5), verifies, then writes the original value back and verifies again.
It sends no keystrokes to PCLink.

    pip install pywin32
    python tools/pclink_writer_selftest.py --row 0 --col 1 [--calibration cal.json]

Bring PCLink (Tuning layout, Fuel Table 1 visible) to the front within the countdown.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from linkecu_assist.pclink_writer import Calibration, PCLinkTableWriter, WinClipboard, WinMenu  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--row", type=int, default=0)
    ap.add_argument("--col", type=int, default=1)
    ap.add_argument("--calibration")
    ap.add_argument("--scratch", default="SCRATCH", help="text that must be in the PCLink window title")
    ap.add_argument("--countdown", type=int, default=5)
    a = ap.parse_args()
    cal = Calibration.load(a.calibration) if a.calibration else Calibration()
    cal.title_must_contain = a.scratch
    for i in range(a.countdown, 0, -1):
        print(f"bring PCLink to the front... {i}")
        time.sleep(1)
    w = PCLinkTableWriter(WinClipboard(), WinMenu(cal), cal)
    t = w.table
    print(f"exported table {t.shape}, rpm {t.rpm_axis[0]}..{t.rpm_axis[-1]}, load {t.load_axis[0]}..{t.load_axis[-1]}")
    orig = w.read_cell(a.row, a.col)
    target = round(orig + 0.5, 1)
    ok1 = w.write_cell(a.row, a.col, target)
    print(f"write {orig} -> {target}: {'OK' if ok1 else 'FAILED'} (read back {w.read_cell(a.row, a.col)})")
    ok2 = w.write_cell(a.row, a.col, orig)
    print(f"restore -> {orig}: {'OK' if ok2 else 'FAILED'} (read back {w.read_cell(a.row, a.col)})")
    return 0 if ok1 and ok2 else 1


if __name__ == "__main__":
    raise SystemExit(main())
