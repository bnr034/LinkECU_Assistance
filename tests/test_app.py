import json

from linkecu_assist.app import run
from linkecu_assist.config import Config
from linkecu_assist.engine import CorrectionEngine
from linkecu_assist.pause import PauseSwitch
from linkecu_assist.safety import SafetyGovernor
from linkecu_assist.table import FuelTable
from linkecu_assist.voice import Voice
from linkecu_assist.writers import EditLog, MemoryWriter

from helpers import steady


class WrongCellWriter(MemoryWriter):
    """Simulates a UI writer that lands on the wrong value: read-back differs from the request."""

    def write_cell(self, row, col, value):
        self.table.values[row][col] = round(value + 2.0, 1)
        return True


def _setup(tmp_path, writer_cls):
    t = FuelTable([1000.0, 2000.0, 3000.0, 4000.0], [30.0, 60.0, 90.0, 120.0],
                  [[50.0] * 4 for _ in range(4)])
    cfg = Config()
    eng = CorrectionEngine(t, cfg)
    gov = SafetyGovernor(cfg.safety, t)
    log = EditLog(tmp_path / "edits.jsonl")
    return eng, gov, writer_cls(t), log


def test_write_readback_mismatch_freezes_and_is_logged(tmp_path):
    eng, gov, w, log = _setup(tmp_path, WrongCellWriter)
    src = steady(0.0, 400, rpm=3000, load=60, lambda1=1.05)   # 5% lean, steady 8 s
    summary = run(iter(src), eng, gov, w, log, Voice(enabled=False), PauseSwitch(hotkey=None, printer=lambda m: None))
    assert gov.frozen_reason == "write verification failed"
    assert summary["writes"] == 0
    entries = [json.loads(line) for line in (tmp_path / "edits.jsonl").read_text().splitlines()]
    assert [e["status"] for e in entries] == ["attempt", "failed"]


def test_good_writes_logged_as_attempt_then_done(tmp_path):
    eng, gov, w, log = _setup(tmp_path, MemoryWriter)
    src = steady(0.0, 400, rpm=3000, load=60, lambda1=1.05)
    summary = run(iter(src), eng, gov, w, log, Voice(enabled=False), PauseSwitch(hotkey=None, printer=lambda m: None))
    assert gov.frozen_reason == "" and summary["writes"] >= 1
    statuses = [json.loads(line)["status"] for line in (tmp_path / "edits.jsonl").read_text().splitlines()]
    assert statuses.count("done") == summary["writes"] and statuses.count("attempt") == summary["writes"]
