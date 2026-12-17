"""Subtitle service: SRT/VTT parse, write, convert, timing offset, export."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

TIME_SRT = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)")
TIME_VTT = re.compile(r"(\d+):(\d+)[,.](\d+)")  # mm:ss.mmm (VTT allows short form)


class SubtitleError(ValueError):
    pass


def _ts_to_sec(ts: str) -> float:
    ts = ts.strip()
    m = TIME_SRT.match(ts)
    if m:
        h, mi, s, ms = (int(x) for x in m.groups())
        return h * 3600 + mi * 60 + s + ms / 1000
    m = TIME_VTT.match(ts)
    if m:
        mi, s, ms = (int(x) for x in m.groups())
        return mi * 60 + s + ms / 1000
    raise SubtitleError(f"Bad timestamp: {ts}")


def _sec_to_srt(t: float) -> str:
    t = max(t, 0.0)
    ms = int(round(t * 1000))
    h, rem = divmod(ms, 3600000)
    mi, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{mi:02d}:{s:02d},{ms:03d}"


def _sec_to_vtt(t: float) -> str:
    t = max(t, 0.0)
    ms = int(round(t * 1000))
    h, rem = divmod(ms, 3600000)
    mi, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    if h:
        return f"{h:02d}:{mi:02d}:{s:02d}.{ms:03d}"
    return f"{mi:02d}:{s:02d}.{ms:03d}"


def parse_srt(content: str) -> list[dict[str, Any]]:
    content = content.replace("\r\n", "\n").replace("﻿", "")
    blocks = re.split(r"\n\s*\n", content.strip())
    segments = []
    for block in blocks:
        lines = [l for l in block.split("\n") if l.strip() != ""]
        if not lines:
            continue
        # optional index line
        idx = 0
        if lines[0].strip().isdigit():
            idx = 1
        if idx >= len(lines):
            continue
        m = re.search(
            r"(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*"
            r"(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})", lines[idx])
        if not m:
            continue
        text = "\n".join(lines[idx + 1:]).strip()
        segments.append({"start": _ts_to_sec(m.group(1)),
                         "end": _ts_to_sec(m.group(2)), "text": text})
    return segments


def parse_vtt(content: str) -> list[dict[str, Any]]:
    content = content.replace("\r\n", "\n").replace("﻿", "")
    content = re.sub(r"^WEBVTT.*?\n\n", "", content, count=1, flags=re.S)
    blocks = re.split(r"\n\s*\n", content.strip())
    segments = []
    for block in blocks:
        lines = [l for l in block.split("\n") if l.strip() != ""]
        if not lines:
            continue
        ti = next((i for i, l in enumerate(lines) if "-->" in l), None)
        if ti is None:
            continue
        m = re.search(
            r"(\d{1,2}:\d{2}(?::\d{2})?[,.]\d{1,3})\s*-->\s*"
            r"(\d{1,2}:\d{2}(?::\d{2})?[,.]\d{1,3})", lines[ti])
        if not m:
            continue
        text = "\n".join(lines[ti + 1:]).strip()
        # drop VTT cue settings after timestamp
        segments.append({"start": _ts_to_sec(m.group(1)),
                         "end": _ts_to_sec(m.group(2)), "text": text})
    return segments


def parse_auto(content: str, fmt: str | None = None) -> list[dict[str, Any]]:
    if fmt == "vtt" or content.lstrip().startswith("WEBVTT"):
        return parse_vtt(content)
    if fmt == "srt" or "-->" in content:
        return parse_srt(content)
    raise SubtitleError("Unrecognized subtitle format")


def to_srt(segments: list[dict], offset_ms: int = 0) -> str:
    off = offset_ms / 1000.0
    parts = []
    for i, seg in enumerate(segments, 1):
        start = max(0.0, seg["start"] + off)
        end = max(start + 0.05, seg["end"] + off)
        parts.append(f"{i}\n{_sec_to_srt(start)} --> {_sec_to_srt(end)}\n"
                     f"{seg['text']}\n")
    return "\n".join(parts)


def to_vtt(segments: list[dict], offset_ms: int = 0) -> str:
    off = offset_ms / 1000.0
    parts = ["WEBVTT\n"]
    for seg in segments:
        start = max(0.0, seg["start"] + off)
        end = max(start + 0.05, seg["end"] + off)
        parts.append(f"{_sec_to_vtt(start)} --> {_sec_to_vtt(end)}\n"
                     f"{seg['text']}\n")
    return "\n".join(parts)


def apply_offset(segments: list[dict], offset_ms: int) -> list[dict]:
    off = offset_ms / 1000.0
    return [{**s, "start": max(0.0, s["start"] + off),
             "end": max(0.0, s["end"] + off)} for s in segments]


def dual_blocks(original: list[dict], translated: list[dict],
                offset_ms: int = 0) -> list[dict]:
    """Pair original + translated cues for dual-caption rendering."""
    off = offset_ms / 1000.0
    blocks = []
    for seg in original:
        start = max(0.0, seg["start"] + off)
        # find overlapping translated cue (max overlap)
        best, best_ov = None, 0.0
        for t in translated:
            ov = (min(seg["end"], t["end"]) - max(seg["start"], t["start"]))
            if ov > best_ov:
                best, best_ov = t, ov
        blocks.append({
            "start": start,
            "end": max(start + 0.05, seg["end"] + off),
            "primary": seg["text"],
            "secondary": best["text"] if best else "",
        })
    return blocks


def save_subtitles(segments: list[dict], path: str | Path,
                   fmt: str = "srt", offset_ms: int = 0) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "vtt":
        path.write_text(to_vtt(segments, offset_ms), encoding="utf-8")
    else:
        path.write_text(to_srt(segments, offset_ms), encoding="utf-8")
    return path
