"""CLI.

    python -m linkecu_assist --table base.csv --config cfg.json --replay log.csv --dry-run
    python -m linkecu_assist --table base.csv --can pcan:PCAN_USBBUS1 --dry-run
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .app import run
from .can_stream import StreamDecoder
from .config import Config
from .engine import CorrectionEngine
from .pause import PauseSwitch
from .safety import SafetyGovernor
from .sources import CanSource, CsvReplaySource
from .table_io import load_table_csv
from .voice import Voice
from .writers import EditLog, MemoryWriter

DEFAULT_STREAM = Path(__file__).resolve().parent.parent / "config" / "can_stream_furyx.json"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="linkecu_assist", description="In-drive fuel table tuning assistant (Link G4X).")
    p.add_argument("--table", help="base fuel table CSV (blank + RPM axis row, load axis column); "
                   "not used with --writer pclink, which reads the table from PCLink")
    p.add_argument("--config", help="tuning/safety config JSON (defaults used if omitted)")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--replay", metavar="CSV", help="replay a logged CSV (header = Sample field names)")
    src.add_argument("--can", metavar="INTERFACE:CHANNEL", help="live CAN via python-can, e.g. pcan:PCAN_USBBUS1")
    p.add_argument("--stream", default=str(DEFAULT_STREAM), help="CAN stream layout JSON (default: %(default)s)")
    p.add_argument("--bitrate", type=int, default=1_000_000)
    p.add_argument("--realtime", action="store_true", help="pace --replay at recorded speed")
    p.add_argument("--writer", choices=("memory", "pclink"), default="memory",
                   help="memory = dry run (no ECU writes); pclink = edit Fuel Table 1 in PCLink (Windows)")
    p.add_argument("--calibration", help="PCLink click-position calibration JSON (pclink writer)")
    p.add_argument("--confirm-live-writes", action="store_true",
                   help="required with --writer pclink: you accept that the app edits the open PCLink map")
    p.add_argument("--dry-run", action="store_true", help="same as --writer memory")
    p.add_argument("--out", help="output folder (default: sessions/<timestamp>)")
    p.add_argument("--pause-key", default="pause", help="hotkey that toggles pause (default: %(default)s); '' disables")
    p.add_argument("--no-voice", action="store_true")
    p.add_argument("--no-tts", action="store_true", help="print prompts instead of speaking")
    a = p.parse_args(argv)
    if a.dry_run and a.writer == "pclink":
        p.error("--dry-run conflicts with --writer pclink")
    if a.writer == "pclink" and not a.confirm_live_writes:
        p.error("--writer pclink needs --confirm-live-writes")
    if a.writer != "pclink" and not a.table:
        p.error("--table is required unless --writer pclink")
    return a


def main(argv: list[str] | None = None) -> int:
    a = parse_args(argv)
    cfg = Config.load(a.config) if a.config else Config()
    if a.writer == "pclink":
        from .pclink_writer import Calibration, PCLinkTableWriter, WinClipboard, WinMenu
        try:
            cal = Calibration.load(a.calibration) if a.calibration else Calibration()
            writer = PCLinkTableWriter(WinClipboard(), WinMenu(cal), cal)
        except Exception as e:  # missing pywin32, PCLink not in front, wrong table, bad calibration
            print(f"error: PCLink writer not ready: {e}", file=sys.stderr)
            return 2
        table = writer.table.copy()   # always start from what PCLink actually holds
    else:
        table = load_table_csv(a.table)
        writer = MemoryWriter(table)
    engine = CorrectionEngine(table, cfg)
    governor = SafetyGovernor(cfg.safety, table)

    if a.replay:
        source = CsvReplaySource(a.replay, realtime=a.realtime)
    else:
        if ":" not in a.can:
            print("error: --can must be INTERFACE:CHANNEL, e.g. pcan:PCAN_USBBUS1", file=sys.stderr)
            return 2
        interface, channel = a.can.split(":", 1)
        try:
            source = CanSource(interface, channel, StreamDecoder.from_json(a.stream), bitrate=a.bitrate,
                               timeout_s=min(0.1, cfg.safety.can_timeout_s / 2))
        except RuntimeError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2

    out = Path(a.out) if a.out else Path("sessions") / time.strftime("%Y%m%d-%H%M%S")
    voice = Voice(enabled=not a.no_voice, use_tts=not a.no_tts)
    pause = PauseSwitch(a.pause_key or None)
    print(f"[assist] writer={a.writer} source={'replay ' + a.replay if a.replay else 'CAN ' + a.can} out={out}")
    try:
        summary = run(source, engine, governor, writer, EditLog(out / "edits.jsonl"), voice, pause, out_dir=out)
    finally:
        pause.close()
        voice.close()
    print(f"[assist] samples {summary['samples_seen']} (used {summary['samples_used']}), "
          f"writes {summary['writes']}, cells changed {summary['cells_changed']}"
          + (f", FROZEN: {summary['frozen_reason']}" if summary["frozen_reason"] else ""))
    print(f"[assist] corrected table: {out / 'corrected_table.csv'}  summary: {out / 'summary.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
