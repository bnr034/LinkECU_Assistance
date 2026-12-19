"""Decoder for a user-defined Link G4X CAN stream.

G4X custom streams send values as displayed in PCLink, scaled by the multiplier/offset you set
in the stream setup (forums.linkecu.com/topic/11966). The layout JSON must mirror exactly what is
configured in PCLink > ECU Controls > CAN Setup. See config/can_stream_furyx.json.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .sample import Sample

REQUIRED = ("rpm", "load", "lambda1", "lambda_target", "ect_c")


@dataclass
class Signal:
    name: str
    start_byte: int
    length: int = 2            # bytes: 1 or 2
    signed: bool = False
    big_endian: bool = True
    scale: float = 1.0         # physical = raw * scale + offset
    offset: float = 0.0

    def decode(self, data: bytes) -> float:
        chunk = data[self.start_byte:self.start_byte + self.length]
        if len(chunk) != self.length:
            raise ValueError(f"{self.name}: frame too short")
        raw = int.from_bytes(chunk, "big" if self.big_endian else "little", signed=self.signed)
        return raw * self.scale + self.offset


class StreamDecoder:
    """Collects frames; emits a Sample each time the `trigger_id` frame (last in the stream) arrives."""

    def __init__(self, frames: dict[int, list[Signal]], trigger_id: int) -> None:
        names = {s.name for sigs in frames.values() for s in sigs}
        missing = [n for n in REQUIRED if n not in names]
        if missing:
            raise ValueError(f"stream layout missing required signals: {missing}")
        if trigger_id not in frames:
            raise ValueError("trigger_id must be one of the frame ids")
        self.frames = frames
        self.trigger_id = trigger_id
        self.values: dict[str, float] = {}

    @classmethod
    def from_json(cls, path: str | Path) -> "StreamDecoder":
        raw = json.loads(Path(path).read_text())
        frames = {int(k, 0): [Signal(**s) for s in v] for k, v in raw["frames"].items()}
        return cls(frames, int(raw["trigger_id"], 0))

    def feed(self, arb_id: int, data: bytes, t: float) -> Sample | None:
        sigs = self.frames.get(arb_id)
        if sigs is None:
            return None
        for s in sigs:
            self.values[s.name] = s.decode(data)
        if arb_id != self.trigger_id or any(n not in self.values for n in REQUIRED):
            return None
        v = self.values
        kw = {k: v[k] for k in ("iat_c", "tps", "cll_trim_pct", "accel_enrich", "inj_pw_ms") if k in v}
        if "lambda_status" in v:
            kw["lambda_status"] = int(round(v["lambda_status"]))
        if "knock_count" in v:
            kw["knock_count"] = int(round(v["knock_count"]))
        return Sample(t=t, rpm=v["rpm"], load=v["load"], lambda1=v["lambda1"],
                      lambda_target=v["lambda_target"], ect_c=v["ect_c"], **kw)
