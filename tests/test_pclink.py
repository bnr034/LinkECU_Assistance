from pathlib import Path

import pytest

from linkecu_assist import pclink_xml
from linkecu_assist.pclink_writer import Calibration, PCLinkTableWriter

SAMPLE = (Path(__file__).parent / "data" / "pclink_fury_fuel1_export.xml").read_text()


def test_parse_real_export():
    t = pclink_xml.parse(SAMPLE)
    assert t.table.shape == (13, 15)
    assert t.table.rpm_axis[:3] == [0, 500, 750] and t.table.rpm_axis[-1] == 6500
    assert t.table.load_axis[0] == -85 and t.table.load_axis[-1] == 120      # top row = lowest MGP
    assert t.table.values[0][1] == 62 and t.table.values[-1][-1] == 113
    assert t.x_function == "1000" and t.y_function == "1091"


def test_roundtrip_changes_only_cellvalues():
    t = pclink_xml.parse(SAMPLE)
    vals = [list(r) for r in t.table.values]
    vals[0][1] = 63.3
    out = pclink_xml.with_values(t, vals)
    t2 = pclink_xml.parse(out)
    assert t2.table.values[0][1] == 63.3
    assert t2.table.rpm_axis == t.table.rpm_axis and t2.table.load_axis == t.table.load_axis
    strip = lambda s: pclink_xml._CELLS_RE.sub("", s)
    assert strip(out) == strip(SAMPLE)                       # padded axes etc. untouched
    assert ",63.3," in out


def test_fmt_and_clipboard_bytes():
    assert pclink_xml.fmt(62.0) == "62" and pclink_xml.fmt(63.30) == "63.3" and pclink_xml.fmt(-0.00001) == "0"
    raw = pclink_xml.encode_clipboard("<a/>")
    assert raw[-2:] == b"\x00\x00" and raw[:2] == b"<\x00"   # UTF-16LE, no BOM
    assert pclink_xml.decode_clipboard(raw) == "<a/>"


def test_bad_shape_rejected():
    with pytest.raises(ValueError):
        pclink_xml.parse(SAMPLE.replace('ColumnCount="15"', 'ColumnCount="14"'))


class FakePCLink:
    """Clipboard + menu backed by an in-memory PCLink table."""

    def __init__(self, xml=SAMPLE, corrupt_import=None):
        self.doc = pclink_xml.parse(xml)
        self.board: bytes | None = None
        self.corrupt_import = corrupt_import
        self.imports = 0

    # clipboard
    def get(self): return self.board
    def put(self, data): self.board = data
    def clear(self): self.board = None

    # menu
    def export_table(self):
        self.board = pclink_xml.encode_clipboard(self.doc.xml)

    def import_table(self):
        self.imports += 1
        doc = pclink_xml.parse(pclink_xml.decode_clipboard(self.board))
        if self.corrupt_import:
            vals = [list(r) for r in doc.table.values]
            self.corrupt_import(vals)
            doc = pclink_xml.parse(pclink_xml.with_values(doc, vals))
        self.doc = doc


def writer(fake):
    return PCLinkTableWriter(fake, fake, Calibration(settle_s=0), sleep=lambda s: None)


def test_write_cell_verified():
    fake = FakePCLink()
    w = writer(fake)
    assert w.write_cell(0, 1, 63.3)
    assert fake.doc.table.values[0][1] == 63.3
    assert w.read_cell(0, 1) == 63.3
    assert fake.doc.table.values[0][2] == 63                 # neighbours untouched


def test_import_that_changes_other_cells_fails():
    def bad(vals): vals[5][5] += 1.0
    fake = FakePCLink(corrupt_import=bad)
    assert not writer(fake).write_cell(0, 1, 63.3)


def test_import_that_does_not_land_fails():
    def undo(vals): vals[0][1] = 62.0
    fake = FakePCLink(corrupt_import=undo)
    assert not writer(fake).write_cell(0, 1, 63.3)


def test_outside_edit_detected_before_writing():
    fake = FakePCLink()
    w = writer(fake)
    vals = [list(r) for r in fake.doc.table.values]
    vals[3][3] = 99.0                                         # someone edits in PCLink
    fake.doc = pclink_xml.parse(pclink_xml.with_values(fake.doc, vals))
    with pytest.raises(RuntimeError, match="outside the app"):
        w.write_cell(0, 1, 63.3)
    assert fake.imports == 0


def test_wrong_table_rejected():
    fake = FakePCLink(SAMPLE.replace('YAxisFunction="1091"', 'YAxisFunction="1234"'))
    with pytest.raises(RuntimeError, match="wrong table"):
        writer(fake)


def test_empty_export_raises():
    class Dead(FakePCLink):
        def export_table(self): pass
    with pytest.raises(RuntimeError, match="nothing on the clipboard"):
        writer(Dead())


def test_app_loop_with_pclink_writer(tmp_path):
    from linkecu_assist.app import run
    from linkecu_assist.config import Config
    from linkecu_assist.engine import CorrectionEngine
    from linkecu_assist.pause import PauseSwitch
    from linkecu_assist.safety import SafetyGovernor
    from linkecu_assist.voice import Voice
    from linkecu_assist.writers import EditLog
    from helpers import steady

    fake = FakePCLink()
    w = writer(fake)
    table = w.table.copy()
    cfg = Config()
    eng, gov = CorrectionEngine(table, cfg), SafetyGovernor(cfg.safety, table)
    src = steady(0.0, 600, rpm=3000, load=0.0, lambda1=1.04)  # 4% lean at 3000 rpm / 0 kPa
    s = run(iter(src), eng, gov, w, EditLog(tmp_path / "e.jsonl"), Voice(enabled=False),
            PauseSwitch(hotkey=None, printer=lambda m: None))
    assert gov.frozen_reason == "" and s["writes"] >= 1
    r, c = table.load_axis.index(0.0), table.rpm_axis.index(3000)
    assert fake.doc.table.values[r][c] > 93                   # started at 93, richened
    for a, b in zip(fake.doc.table.values, eng.table.values):  # app and PCLink agree
        assert a == pytest.approx(b, abs=1e-3)
