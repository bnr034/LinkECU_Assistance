"""Main loop: samples -> safety monitor -> correction engine -> governor -> writer.

At most one table write per loop iteration, so changes are paced by the sample rate.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Iterable

from .engine import CorrectionEngine
from .pause import PauseSwitch
from .safety import SafetyGovernor
from .sample import Sample
from .table_io import save_table_csv
from .voice import Voice
from .writers import EditLog, TableWriter

HOLD_FRACTION = 0.7  # say "hold" once the current cell has this share of the data it needs


def _maybe_hold(engine: CorrectionEngine, s: Sample, voice: Voice) -> None:
    """Prompt the driver to hold the operating point when the dominant cell is close to ready."""
    if engine.filter.last_reason:
        return
    weights = engine.table.weights(s.rpm, s.load)
    r, c, _ = max(weights, key=lambda e: e[2])
    st = engine.stats[r][c]
    need = engine.cfg.tune.min_cell_weight
    if HOLD_FRACTION * need <= st.w < need and st.std <= engine.cfg.tune.max_ratio_std:
        voice.say("hold")


def run(source: Iterable[Sample | None], engine: CorrectionEngine, governor: SafetyGovernor,
        writer: TableWriter, edit_log: EditLog, voice: Voice, pause: PauseSwitch,
        now_fn: Callable[[], float] = time.monotonic, out_dir: str | Path | None = None) -> dict:
    """Run until the source ends or Ctrl+C. Returns the session summary (also written to out_dir)."""
    writes = 0
    rejects: dict[str, int] = {}
    was_paused = False
    announced_freeze = ""
    shares_table = getattr(writer, "table", None) is engine.table
    interrupted = False
    try:
        for s in source:
            if s is None:
                governor.check_link(now_fn())
            else:
                governor.observe(s)
                engine.feed(s)

            paused = pause.paused
            governor.paused = paused
            if paused != was_paused:
                voice.say("paused" if paused else "resumed")
                was_paused = paused
            if governor.frozen_reason and governor.frozen_reason != announced_freeze:
                voice.say("frozen", f"frozen: {governor.frozen_reason}")
                announced_freeze = governor.frozen_reason
            if s is None:
                continue
            if not paused and not governor.frozen_reason:
                _maybe_hold(engine, s, voice)

            now = s.t  # sample clock: monotonic for CAN, recorded time for replays
            for p in engine.ready():
                d = governor.review(p, now)
                if not d.allowed:
                    rejects[d.reason] = rejects.get(d.reason, 0) + 1
                    continue
                # Log the attempt first, so a write that lands but then fails read-back can still be undone.
                edit_log.record(p.row, p.col, engine.table.rpm_axis[p.col], engine.table.load_axis[p.row],
                                p.old, d.value, status="attempt", t=now)
                try:
                    ok = writer.write_cell(p.row, p.col, d.value)
                    # PCLink stores 32-bit floats (63.3 reads back as 63.3000009): round for compare, log and table
                    written = round(writer.read_cell(p.row, p.col), 4) if ok else None
                except Exception as e:  # any writer fault must stop further writes
                    ok, written = False, None
                    governor.freeze(f"write error: {e}")
                tol = (governor.resolution or 0.0) / 2 + 1e-6
                if not ok or written is None or abs(written - d.value) > tol:
                    governor.freeze("write verification failed")
                    edit_log.record(p.row, p.col, engine.table.rpm_axis[p.col], engine.table.load_axis[p.row],
                                    p.old, d.value, status="failed", read_back=written, t=now)
                    break
                if not shares_table:
                    engine.table.values[p.row][p.col] = written
                governor.record_write(p.row, p.col, now)
                engine.reset_neighbours(p.row, p.col)
                edit_log.record(p.row, p.col, engine.table.rpm_axis[p.col], engine.table.load_axis[p.row],
                                p.old, written, factor=round(p.factor, 4), samples=round(p.samples, 1),
                                std=round(p.std, 4), status="done", t=now)
                writes += 1
                voice.say("cell done")
                break  # one write per iteration
    except KeyboardInterrupt:
        interrupted = True
    finally:
        summary = _summary(engine, governor, writes, rejects, interrupted)
        if out_dir is not None:
            out = Path(out_dir)
            out.mkdir(parents=True, exist_ok=True)
            save_table_csv(engine.table, out / "corrected_table.csv")
            (out / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def _summary(engine: CorrectionEngine, governor: SafetyGovernor, writes: int,
             rejects: dict[str, int], interrupted: bool) -> dict:
    base, cur = governor.baseline, engine.table
    changed = []
    for r, row in enumerate(cur.values):
        for c, v in enumerate(row):
            b = base.values[r][c]
            if abs(v - b) > 1e-9:
                changed.append({"row": r, "col": c, "rpm": cur.rpm_axis[c], "load": cur.load_axis[r],
                                "old": b, "new": v, "pct": round((v / b - 1) * 100, 2) if b else None})
    return {
        "samples_seen": engine.seen,
        "samples_used": engine.used,
        "writes": writes,
        "cells_changed": len(changed),
        "frozen_reason": governor.frozen_reason,
        "interrupted": interrupted,
        "rejected_reviews": rejects,
        "changes": changed,
        "note": "Changes were RAM-only in the ECU. Review them in PCLink before pressing F4 (store).",
    }
