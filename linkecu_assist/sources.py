"""Sample sources. Each is an iterator yielding Sample, or None when no complete sample arrived in time."""
from __future__ import annotations

import csv
import time
from dataclasses import fields
from pathlib import Path
from typing import Iterator

from .can_stream import StreamDecoder
from .sample import Sample

_SAMPLE_FIELDS = {f.name: f for f in fields(Sample)}
_INT_FIELDS = {"lambda_status", "knock_count"}
from .can_stream import REQUIRED as _STREAM_REQUIRED

_CSV_REQUIRED = ("t",) + _STREAM_REQUIRED


class CanSource:
    """Live Link G4X CAN stream via python-can.

    Yields a Sample each time the decoder completes one, and None whenever `timeout_s`
    passes without a complete Sample (no frames at all, or only non-trigger frames), so
    the caller can run SafetyGovernor.check_link. Never blocks forever.
    """

    def __init__(self, interface: str, channel: str, decoder: StreamDecoder,
                 bitrate: int = 1_000_000, timeout_s: float = 0.1) -> None:
        try:
            import can  # type: ignore[import-not-found]
        except ImportError as e:
            raise RuntimeError(
                "python-can is not installed. Install it with: pip install python-can "
                "(plus your adapter's driver, e.g. PEAK PCAN-Basic for interface 'pcan')"
            ) from e
        self._can = can
        self.decoder = decoder
        self.timeout_s = timeout_s
        ids = sorted(decoder.frames)
        filters = [{"can_id": i, "can_mask": 0x7FF, "extended": False} for i in ids]
        self.bus = can.Bus(interface=interface, channel=channel, bitrate=bitrate, can_filters=filters)

    def __iter__(self) -> Iterator[Sample | None]:
        offset: float | None = None  # hardware timestamp -> monotonic clock
        try:
            deadline = time.monotonic() + self.timeout_s
            while True:
                remaining = max(deadline - time.monotonic(), 0.0)
                msg = self.bus.recv(timeout=remaining)
                now = time.monotonic()
                if msg is not None and not msg.is_error_frame and not msg.is_remote_frame:
                    # Use the adapter's receive timestamp so queued frames keep their true spacing
                    # (delay alignment and steady-state rates depend on it).
                    if msg.timestamp:
                        if offset is None:
                            offset = now - msg.timestamp
                        t = msg.timestamp + offset
                    else:
                        t = now
                    try:
                        s = self.decoder.feed(msg.arbitration_id, bytes(msg.data), t)
                    except ValueError:
                        s = None  # short frame: layout mismatch; the link check will catch a dead stream
                    if s is not None:
                        deadline = now + self.timeout_s
                        yield s
                        continue
                if now >= deadline:
                    deadline = now + self.timeout_s
                    yield None
        finally:
            self.close()

    def close(self) -> None:
        try:
            self.bus.shutdown()
        except Exception:
            pass


class CsvReplaySource:
    """Replays a CSV whose header uses Sample field names (`t` required, seconds).

    Missing optional columns take Sample defaults. With realtime=True, sleeps to match
    the recorded timing.
    """

    def __init__(self, path: str | Path, realtime: bool = False) -> None:
        self.path = Path(path)
        self.realtime = realtime
        with self.path.open(newline="") as f:
            header = next(csv.reader(f), [])
        cols = [h.strip() for h in header]
        missing = [c for c in _CSV_REQUIRED if c not in cols]
        if missing:
            raise ValueError(f"{self.path}: missing required columns {missing}")
        unknown = [c for c in cols if c and c not in _SAMPLE_FIELDS]
        if unknown:
            raise ValueError(f"{self.path}: unknown columns {unknown} (expected Sample field names)")

    def __iter__(self) -> Iterator[Sample | None]:
        start_wall: float | None = None
        start_t = 0.0
        with self.path.open(newline="") as f:
            for lineno, row in enumerate(csv.DictReader(f), start=2):
                kw: dict[str, float | int] = {}
                for k, v in row.items():
                    if k is None or v is None or not k.strip() or not v.strip():
                        continue
                    k = k.strip()
                    try:
                        kw[k] = int(round(float(v))) if k in _INT_FIELDS else float(v)
                    except ValueError as e:
                        raise ValueError(f"{self.path}: line {lineno}, column {k}: {e}") from e
                if any(c not in kw for c in _CSV_REQUIRED):
                    raise ValueError(f"{self.path}: line {lineno} has blank required values")
                s = Sample(**kw)  # type: ignore[arg-type]
                if self.realtime:
                    if start_wall is None:
                        start_wall, start_t = time.monotonic(), s.t
                    delay = (s.t - start_t) - (time.monotonic() - start_wall)
                    if delay > 0:
                        time.sleep(delay)
                yield s
