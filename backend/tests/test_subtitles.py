"""Tests: subtitle parsing, writing, conversion, offsets, dual pairing."""
from __future__ import annotations

import pytest

from backend.app.services import subtitle_service as ss

SRT_SAMPLE = """1
00:00:01,000 --> 00:00:03,500
Hello there.

2
00:00:04,250 --> 00:00:06,000
This is a test
of subtitles.
"""

VTT_SAMPLE = """WEBVTT

00:01.000 --> 00:03.500
Hello there.

00:04.250 --> 00:06.000
This is a test
of subtitles.
"""


def test_parse_srt():
    segs = ss.parse_srt(SRT_SAMPLE)
    assert len(segs) == 2
    assert segs[0]["start"] == pytest.approx(1.0)
    assert segs[0]["end"] == pytest.approx(3.5)
    assert segs[0]["text"] == "Hello there."
    assert "\n" in segs[1]["text"]


def test_parse_vtt():
    segs = ss.parse_vtt(VTT_SAMPLE)
    assert len(segs) == 2
    assert segs[0]["start"] == pytest.approx(1.0)


def test_srt_roundtrip():
    segs = ss.parse_srt(SRT_SAMPLE)
    out = ss.to_srt(segs)
    again = ss.parse_srt(out)
    assert len(again) == len(segs)
    assert again[0]["start"] == pytest.approx(segs[0]["start"])
    assert again[1]["text"] == segs[1]["text"]


def test_vtt_roundtrip():
    segs = ss.parse_srt(SRT_SAMPLE)
    out = ss.to_vtt(segs)
    assert out.startswith("WEBVTT")
    again = ss.parse_vtt(out)
    assert len(again) == 2
    assert again[0]["end"] == pytest.approx(segs[0]["end"])


def test_format_conversion():
    segs = ss.parse_srt(SRT_SAMPLE)
    vtt = ss.to_vtt(segs)
    back = ss.parse_auto(vtt)
    assert len(back) == 2


def test_timing_offset():
    segs = ss.parse_srt(SRT_SAMPLE)
    shifted = ss.apply_offset(segs, 500)  # +0.5s
    assert shifted[0]["start"] == pytest.approx(1.5)
    # negative offset clamps at 0
    shifted2 = ss.apply_offset(segs, -5000)
    assert shifted2[0]["start"] == 0.0


def test_dual_blocks():
    orig = [{"start": 0, "end": 2, "text": "Hello"},
            {"start": 3, "end": 5, "text": "World"}]
    trans = [{"start": 0, "end": 2, "text": "Hola"},
             {"start": 3.1, "end": 5, "text": "Mundo"}]
    blocks = ss.dual_blocks(orig, trans)
    assert len(blocks) == 2
    assert blocks[0]["primary"] == "Hello"
    assert blocks[0]["secondary"] == "Hola"
    assert blocks[1]["secondary"] == "Mundo"


def test_save_and_reload(tmp_path):
    segs = ss.parse_srt(SRT_SAMPLE)
    p = ss.save_subtitles(segs, tmp_path / "out.srt", "srt")
    assert p.exists()
    content = p.read_text(encoding="utf-8")
    assert "-->" in content
    p2 = ss.save_subtitles(segs, tmp_path / "out.vtt", "vtt")
    assert p2.read_text(encoding="utf-8").startswith("WEBVTT")


def test_bad_timestamp_raises():
    with pytest.raises(ss.SubtitleError):
        ss._ts_to_sec("not-a-time")
