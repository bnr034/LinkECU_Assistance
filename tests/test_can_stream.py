import struct
from pathlib import Path

import pytest

from linkecu_assist.can_stream import Signal, StreamDecoder
from linkecu_assist.sample import CAN_LAMBDA_OPERATING

TEMPLATE = Path(__file__).resolve().parents[1] / "config" / "can_stream_furyx.json"


def frames(rpm=3000, load=85.0, lam=0.95, tgt=1.0, ect=90, iat=30, tps=25.0, pw=3.2,
           trim=-4.5, ae=0.0, status=CAN_LAMBDA_OPERATING, knock=2):
    f0 = struct.pack(">HHHH", rpm, round(load * 10), round(lam * 1000), round(tgt * 1000))
    f1 = struct.pack(">HHHH", ect + 50, iat + 50, round(tps * 10), round(pw * 1000))
    f2 = struct.pack(">hHBxH", round(trim * 10), round(ae * 10), status, knock)
    return {0x5F0: f0, 0x5F1: f1, 0x5F2: f2}


def test_decodes_template_layout():
    d = StreamDecoder.from_json(TEMPLATE)
    fr = frames()
    assert d.feed(0x5F0, fr[0x5F0], 1.0) is None
    assert d.feed(0x5F1, fr[0x5F1], 1.001) is None
    s = d.feed(0x5F2, fr[0x5F2], 1.002)
    assert s is not None and s.t == 1.002
    assert s.rpm == 3000
    assert s.load == pytest.approx(85.0)
    assert s.lambda1 == pytest.approx(0.95)
    assert s.lambda_target == pytest.approx(1.0)
    assert s.ect_c == pytest.approx(90) and s.iat_c == pytest.approx(30)
    assert s.tps == pytest.approx(25.0)
    assert s.inj_pw_ms == pytest.approx(3.2)
    assert s.cll_trim_pct == pytest.approx(-4.5)           # signed
    assert s.accel_enrich == 0.0
    assert s.lambda_status == CAN_LAMBDA_OPERATING and isinstance(s.lambda_status, int)
    assert s.knock_count == 2


def test_signed_and_offset_values():
    d = StreamDecoder.from_json(TEMPLATE)
    fr = frames(ect=-20, trim=12.3)                          # sub-zero ECT via offset; positive trim
    for k in (0x5F0, 0x5F1):
        d.feed(k, fr[k], 0.0)
    s = d.feed(0x5F2, fr[0x5F2], 0.0)
    assert s.ect_c == pytest.approx(-20)
    assert s.cll_trim_pct == pytest.approx(12.3)
    assert Signal("x", 0, signed=True, scale=0.1).decode(struct.pack(">h", -1)) == pytest.approx(-0.1)
    assert Signal("x", 0, signed=False).decode(b"\xff\xff") == 65535
    assert Signal("x", 0, big_endian=False).decode(b"\x01\x02") == 0x0201


def test_trigger_before_required_seen_gives_nothing():
    d = StreamDecoder.from_json(TEMPLATE)
    fr = frames()
    assert d.feed(0x5F2, fr[0x5F2], 0.0) is None
    assert d.feed(0x123, b"\x00" * 8, 0.0) is None           # unknown id ignored


def test_missing_required_signal_rejected():
    with pytest.raises(ValueError, match="ect_c"):
        StreamDecoder({0x100: [Signal("rpm", 0), Signal("load", 2), Signal("lambda1", 4),
                               Signal("lambda_target", 6)]}, 0x100)
    with pytest.raises(ValueError):
        StreamDecoder({0x100: [Signal(n, i * 2) for i, n in
                               enumerate(("rpm", "load", "lambda1", "lambda_target"))] +
                       [Signal("ect_c", 0)]}, 0x999)


def test_short_frame_raises():
    with pytest.raises(ValueError):
        Signal("rpm", 6, length=2).decode(b"\x00" * 7)


def test_stale_frame_blocks_sample():
    """If a non-trigger frame misses a cycle, its old values must not be emitted as fresh."""
    d = StreamDecoder.from_json(TEMPLATE)
    fr = frames()
    for k in (0x5F0, 0x5F1):
        d.feed(k, fr[k], 0.0)
    assert d.feed(0x5F2, fr[0x5F2], 0.0) is not None
    d.feed(0x5F1, fr[0x5F1], 0.02)                            # 0x5F0 (rpm/load/lambda) missing
    assert d.feed(0x5F2, fr[0x5F2], 0.02) is None
    assert d.incomplete_cycles == 1
    for k in (0x5F0, 0x5F1):
        d.feed(k, fr[k], 0.04)
    assert d.feed(0x5F2, fr[0x5F2], 0.04) is not None         # recovers when complete again


def test_short_frame_commits_nothing():
    d = StreamDecoder.from_json(TEMPLATE)
    fr = frames(rpm=3000)
    for k in (0x5F0, 0x5F1):
        d.feed(k, fr[k], 0.0)
    d.feed(0x5F2, fr[0x5F2], 0.0)
    with pytest.raises(ValueError):
        d.feed(0x5F0, frames(rpm=5000)[0x5F0][:5], 0.02)      # rpm decodable, lambda bytes missing
    assert d.values["rpm"] == 3000


def test_layout_without_safety_channels_rejected():
    sigs = {0x100: [Signal("rpm", 0), Signal("load", 2), Signal("lambda1", 4), Signal("lambda_target", 6)],
            0x101: [Signal("ect_c", 0)]}
    with pytest.raises(ValueError, match="knock_count"):
        StreamDecoder(sigs, 0x101)
