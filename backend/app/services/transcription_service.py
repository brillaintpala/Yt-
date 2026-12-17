"""Transcription service: NVIDIA API (online) or whisper.cpp (offline).

Auto language detection, timestamped segments, result caching, and honest
errors when a required offline model is missing (naming the exact model and
offering the download).
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from ..config import load_settings
from ..db import cache_get, cache_put, execute, one
from .nvidia_api_service import NvidiaApiService, NvidiaError

nvidia = NvidiaApiService()

ProgressFn = Callable[[float, str], None]


class TranscriptionError(RuntimeError):
    pass


def _cache_key(task: str, audio_sha: str, model: str, lang: str | None) -> str:
    import hashlib
    return hashlib.sha256(
        f"{task}|{audio_sha}|{model}|{lang or 'auto'}".encode()).hexdigest()


def _file_sha(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def transcribe(audio_path: str | Path, *, language: str | None = None,
               provider: str = "auto", model: str = "auto",
               progress: ProgressFn | None = None) -> dict[str, Any]:
    """Transcribe WAV audio → {language, segments: [{start,end,text}]}."""
    audio_path = Path(audio_path)
    if not audio_path.exists():
        raise TranscriptionError(f"Audio file not found: {audio_path}")
    settings = load_settings()
    mode = "offline" if settings.get("offline_processing") else settings.get(
        "processing_mode", "hybrid")
    provider = provider or "auto"
    if provider == "auto":
        if mode == "online":
            provider = "nvidia"
        elif mode == "offline":
            provider = "offline"
        else:  # hybrid: cache → offline if model ready → nvidia → offline
            provider = "hybrid"

    sha = _file_sha(audio_path)
    if progress:
        progress(0.05, "Preparing audio…")

    if provider in ("nvidia", "hybrid"):
        try:
            return _transcribe_nvidia(audio_path, sha, language, model, progress)
        except NvidiaError as e:
            if provider == "nvidia":
                raise TranscriptionError(str(e)) from e
            if progress:
                progress(0.1, f"NVIDIA unavailable ({e}); trying offline…")

    if provider in ("offline", "hybrid"):
        return _transcribe_offline(audio_path, sha, language, model, progress)

    raise TranscriptionError(f"Unknown transcription provider: {provider}")


def _transcribe_nvidia(audio_path: Path, sha: str, language: str | None,
                       model_cfg: str, progress: ProgressFn | None) -> dict[str, Any]:
    model = nvidia.resolve_model("asr", model_cfg or "auto")
    ck = _cache_key("transcription", sha, f"nvidia:{model}", language)
    hit = cache_get(ck)
    if hit is not None:
        if progress:
            progress(1.0, "Cached transcription")
        return hit
    if progress:
        progress(0.2, f"Transcribing with {model}…")
    result = nvidia.transcribe(str(audio_path), model, language=language)
    text = (result.get("text") or "").strip()
    segments = _segments_from_text(text, audio_path)
    out = {"language": result.get("language") or language or "en",
           "provider": "nvidia", "model": model, "segments": segments}
    cache_put(ck, "nvidia", model, "transcription", out)
    if progress:
        progress(1.0, "Transcription complete")
    return out


def _segments_from_text(text: str, audio_path: Path) -> list[dict]:
    """When the API returns plain text, split into sentence segments spread
    across the audio duration (timestamps preserved as best effort)."""
    from .audio_service import wav_duration
    try:
        duration = wav_duration(audio_path)
    except Exception:
        duration = 0.0
    import re
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    if not sentences:
        sentences = [text] if text else []
    if not sentences:
        return []
    total_chars = sum(len(s) for s in sentences) or 1
    segments = []
    t = 0.0
    for s in sentences:
        share = duration * (len(s) / total_chars) if duration else 0.0
        segments.append({"start": round(t, 3),
                         "end": round(t + max(share, 0.5), 3), "text": s})
        t += max(share, 0.5)
    return segments


def _transcribe_offline(audio_path: Path, sha: str, language: str | None,
                        model_cfg: str, progress: ProgressFn | None) -> dict[str, Any]:
    settings = load_settings()
    model_name = settings.get("offline_asr_model", "ggml-tiny.bin")
    from .offline_model_manager import WHISPER_DIR
    model_path = WHISPER_DIR / model_name
    if not model_path.exists():
        raise TranscriptionError(
            f"Offline ASR model '{model_name}' is not installed. Download it "
            f"from Settings → Offline Models (whisper {model_name}, "
            f"~{model_path.stat().st_size if model_path.exists() else 75} MB), "
            f"or switch to online mode."
        )
    ck = _cache_key("transcription", sha, f"offline:{model_name}", language)
    hit = cache_get(ck)
    if hit is not None:
        if progress:
            progress(1.0, "Cached transcription")
        return hit

    if progress:
        progress(0.15, f"Loading {model_name}…")
    try:
        from pywhispercpp.model import Model
    except ImportError as e:
        raise TranscriptionError(
            f"whisper.cpp bindings not installed (pip install pywhispercpp): {e}"
        ) from e

    t0 = time.time()
    model = Model(str(model_path), n_threads=2, print_progress=False,
                  print_realtime=False,
                  language=language if language and language != "auto" else None,
                  translate=False, suppress_blank=False)
    if progress:
        progress(0.35, "Transcribing offline (whisper.cpp)…")
    raw_segs = list(model.transcribe(str(audio_path)))
    segments = []
    for s in raw_segs:
        text = (s.text or "").strip()
        if not text:
            continue
        # pywhispercpp offsets are in centiseconds
        start = getattr(s, "t0", 0) / 100.0
        end = getattr(s, "t1", 0) / 100.0
        segments.append({"start": round(start, 3), "end": round(end, 3),
                         "text": text})
    elapsed = time.time() - t0
    out = {"language": language or "en", "provider": "offline",
           "model": model_name, "segments": segments,
           "elapsed_s": round(elapsed, 2)}
    cache_put(ck, "offline", model_name, "transcription", out)
    if progress:
        progress(1.0, f"Transcription complete ({elapsed:.1f}s)")
    return out


def save_transcript(library_id: str, kind: str, segments: list[dict]) -> None:
    execute(
        "INSERT OR REPLACE INTO transcripts(library_id, kind, segments_json, updated_at)"
        " VALUES (?,?,?,?)",
        (library_id, kind, json.dumps(segments, ensure_ascii=False), time.time()),
    )


def load_transcript(library_id: str, kind: str) -> list[dict] | None:
    row = one("SELECT segments_json FROM transcripts WHERE library_id=? AND kind=?",
              (library_id, kind))
    if not row:
        return None
    return json.loads(row["segments_json"])
