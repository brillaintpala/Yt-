"""End-to-end pipeline test with a locally generated video.

Creates a real MP4 (ffmpeg test video + Piper-generated speech), then runs
audio extraction → transcription (whisper.cpp) → translation (Argos) →
TTS (Piper) → synchronization → subtitle export. Every stage is real.
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from backend.app.config import MEDIA_DIR
from backend.app.db import execute, one
from backend.app.services import audio_service, subtitle_service
from backend.app.services.offline_model_manager import PIPER_DIR, WHISPER_DIR


def _have_asr() -> bool:
    return (WHISPER_DIR / "ggml-tiny.bin").exists()


def _have_tts() -> bool:
    return any(PIPER_DIR.glob("*.onnx"))


def _have_mt() -> bool:
    try:
        from backend.app.services import translation_service as ts
        return ts.argos_available() and any(
            p["from"] == "en" and p["to"] == "es"
            for p in ts.argos_installed_pairs())
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not (_have_asr() and _have_tts()),
    reason="offline ASR/TTS models not installed")


@pytest.fixture(scope="module")
def speech_video(tmp_path_factory) -> Path:
    """Generate a real MP4 with spoken audio via Piper TTS."""
    work = tmp_path_factory.mktemp("vidgen")
    if not _have_tts():
        pytest.skip("no piper voice")
    voice = next(PIPER_DIR.glob("*.onnx"))
    text = ("Hello everyone and welcome to this video. "
            "Today we are going to test the offline dubbing pipeline. "
            "The weather is beautiful this morning.")
    wav = work / "speech.wav"
    import sys
    piper_bin = Path(sys.executable).parent / "piper"
    cmd = ([str(piper_bin)] if piper_bin.exists()
           else [sys.executable, "-m", "piper"])
    proc = subprocess.run(
        [*cmd, "--model", str(voice), "--output_file", str(wav)],
        input=text.encode(), capture_output=True, timeout=120)
    assert wav.exists(), f"piper failed: {proc.stderr[-300:]}"

    video = work / "input.mp4"
    audio_service.run_ffmpeg([
        "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=15:duration=8",
        "-i", str(wav),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-shortest", str(video),
    ])
    assert video.exists()
    return video


@pytest.fixture()
def library_item(speech_video, tmp_path) -> str:
    """Register the generated video as a library item."""
    lib_id = f"test_{int(time.time()*1000)}"
    dest_dir = MEDIA_DIR / lib_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "video.mp4"
    dest.write_bytes(speech_video.read_bytes())
    now = time.time()
    execute(
        "INSERT INTO library(id, source_url, title, video_path, created_at,"
        " updated_at, download_status) VALUES (?,?,?,?,?,?,?)",
        (lib_id, "http://localhost/test.mp4", "Pipeline Test",
         str(dest), now, now, "done"))
    execute(
        "INSERT INTO files(id, library_id, kind, path, size, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (f"{lib_id}:video", lib_id, "video", str(dest),
         dest.stat().st_size, now))
    yield lib_id
    # cleanup
    import shutil
    shutil.rmtree(dest_dir, ignore_errors=True)
    execute("DELETE FROM files WHERE library_id=?", (lib_id,))
    execute("DELETE FROM library WHERE id=?", (lib_id,))
    execute("DELETE FROM transcripts WHERE library_id=?", (lib_id,))


def test_extract_audio(library_item):
    lib = one("SELECT video_path FROM library WHERE id=?", (library_item,))
    out = MEDIA_DIR / library_item / "work" / "t.wav"
    audio_service.extract_audio(lib["video_path"], out)
    assert out.exists()
    dur = audio_service.wav_duration(out)
    assert dur > 5.0  # ~8s of audio


@pytest.mark.skipif(not _have_asr(), reason="whisper model missing")
def test_transcription(library_item):
    from backend.app.services.transcription_service import transcribe
    lib = one("SELECT video_path FROM library WHERE id=?", (library_item,))
    out = MEDIA_DIR / library_item / "work" / "a.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    audio_service.extract_audio(lib["video_path"], out)
    result = transcribe(out, language="en", provider="offline")
    assert result["provider"] == "offline"
    assert len(result["segments"]) >= 1
    text = " ".join(s["text"] for s in result["segments"]).lower()
    # whisper tiny on clean Piper speech should catch key words
    assert any(w in text for w in ("hello", "welcome", "video", "weather"))
    for s in result["segments"]:
        assert s["end"] >= s["start"]


@pytest.mark.skipif(not (_have_asr() and _have_mt()),
                    reason="ASR or MT model missing")
def test_full_pipeline_offline(library_item):
    from backend.app.services.dubbing_service import run_pipeline
    from backend.app.services import dubbing_service

    # force offline mode for this test
    from backend.app import config
    orig = config.load_settings
    config.load_settings = lambda: {**orig(),
                                    "offline_processing": True,
                                    "processing_mode": "offline",
                                    "transcription_provider": "offline",
                                    "translation_provider": "offline",
                                    "tts_provider": "offline",
                                    "background_preservation": True}
    try:
        dubbing_service._current_stage[0] = 0
        result = run_pipeline(library_item, "en", "es")
    finally:
        config.load_settings = orig

    assert result["segments_original"] >= 1
    assert result["segments_translated"] == result["segments_original"]
    # outputs exist
    out_dir = MEDIA_DIR / library_item
    assert (out_dir / "transcript_original.srt").exists()
    assert (out_dir / "transcript_translated.srt").exists()
    assert (out_dir / "dubbed_speech.wav").exists() or \
        result.get("dubbed_audio")

    # translated subtitle differs from original (real translation)
    orig_srt = (out_dir / "transcript_original.srt").read_text(encoding="utf-8")
    trans_srt = (out_dir / "transcript_translated.srt").read_text(encoding="utf-8")
    assert orig_srt != trans_srt

    # original transcript is English, translated is Spanish (accented chars ok)
    segs = subtitle_service.parse_srt(trans_srt)
    assert len(segs) == result["segments_translated"]
    joined = " ".join(s["text"] for s in segs).lower()
    # Spanish translations of our script contain these
    assert any(w in joined for w in ("hola", "bienvenido", "video", "gracias",
                                     "día", "clima", "suscrib"))

    # dubbed audio is a real file with sane duration
    if result.get("dubbed_audio"):
        p = Path(result["dubbed_audio"])
        assert p.exists() and p.stat().st_size > 1000
