"""TTS service: NVIDIA speech API (online) or Piper (offline).

Generates natural speech per transcript segment, caches results, supports
voice selection and speed, and reports missing voices honestly.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from ..config import load_settings
from ..db import cache_get, cache_put
from .nvidia_api_service import NvidiaApiService, NvidiaError

nvidia = NvidiaApiService()

ProgressFn = Callable[[float, str], None]


class TtsError(RuntimeError):
    pass


def _cache_key(provider: str, model: str, payload: str) -> str:
    return hashlib.sha256(f"tts|{provider}|{model}|{payload}".encode()).hexdigest()


# ---------------------------------------------------------------------------
# Offline Piper engine
# ---------------------------------------------------------------------------
def piper_voices() -> list[dict]:
    """List installed Piper voices (onnx + json pairs)."""
    from .offline_model_manager import PIPER_DIR
    voices = []
    for onnx in sorted(PIPER_DIR.glob("*.onnx")):
        cfg = onnx.with_suffix(".onnx.json")
        if not cfg.exists():
            cfg = Path(str(onnx) + ".json")
        meta: dict[str, Any] = {}
        if cfg.exists():
            try:
                meta = json.loads(cfg.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                meta = {}
        voices.append({
            "id": onnx.stem,
            "name": onnx.stem,
            "path": str(onnx),
            "config": str(cfg) if cfg.exists() else None,
            "language": meta.get("language", onnx.stem.split("_")[0]
                                 if "_" in onnx.stem else ""),
            "sample_rate": meta.get("audio", {}).get("sample_rate"),
            "size_bytes": onnx.stat().st_size,
        })
    return voices


def _piper_synth(text: str, voice_path: Path, out_wav: Path,
                 length_scale: float = 1.0) -> Path:
    """Run Piper CLI: text → WAV. length_scale >1 = slower/longer."""
    import shutil as _sh
    import sys
    # Look next to the running interpreter first (venv), then on PATH
    candidates = [str(Path(sys.executable).parent / "piper")]
    which = _sh.which("piper")
    if which:
        candidates.append(which)
    piper_bin = next((c for c in candidates if Path(c).exists()), None)
    if piper_bin is None:
        cmd_prefix = [sys.executable, "-m", "piper"]
    else:
        cmd_prefix = [piper_bin]

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    args = [*cmd_prefix, "--model", str(voice_path),
            "--output_file", str(out_wav)]
    if length_scale and abs(length_scale - 1.0) > 0.02:
        args += ["--length-scale", f"{length_scale:.3f}"]
    proc = subprocess.run(args, input=text.encode("utf-8"),
                          capture_output=True, timeout=300)
    if proc.returncode != 0 or not out_wav.exists():
        err = (proc.stderr or proc.stdout or b"").decode(errors="replace")[-500:]
        raise TtsError(f"Piper synthesis failed: {err}")
    return out_wav


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def synthesize_segment(text: str, out_wav: Path, *, language: str = "en",
                       provider: str = "auto", model: str = "auto",
                       voice: str | None = None, speed: float = 1.0,
                       progress: ProgressFn | None = None) -> Path:
    """Synthesize one segment to out_wav. Returns the path."""
    settings = load_settings()
    mode = "offline" if settings.get("offline_processing") else settings.get(
        "processing_mode", "hybrid")
    provider = provider or "auto"
    if provider == "auto":
        provider = {"online": "nvidia", "offline": "offline"}.get(mode, "hybrid")

    payload = json.dumps({"t": text, "l": language, "v": voice, "s": speed},
                         ensure_ascii=False, sort_keys=True)

    if provider in ("nvidia", "hybrid"):
        try:
            return _synth_nvidia(text, out_wav, model, voice, speed, payload,
                                 progress)
        except NvidiaError as e:
            if provider == "nvidia":
                raise TtsError(str(e)) from e
            if progress:
                progress(0.1, f"NVIDIA unavailable ({e}); trying offline…")

    if provider in ("offline", "hybrid"):
        return _synth_offline(text, out_wav, language, voice, speed, payload,
                              progress)

    raise TtsError(f"Unknown TTS provider: {provider}")


def _synth_nvidia(text: str, out_wav: Path, model_cfg: str, voice: str | None,
                  speed: float, payload: str,
                  progress: ProgressFn | None) -> Path:
    model = nvidia.resolve_model("tts", model_cfg or "auto")
    ck = _cache_key("nvidia", model, payload)
    hit = cache_get(ck)
    if hit is not None:
        import base64
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        out_wav.write_bytes(base64.b64decode(hit["audio_b64"]))
        if progress:
            progress(1.0, "Cached speech")
        return out_wav
    if progress:
        progress(0.3, f"Synthesizing with {model}…")
    audio = nvidia.synthesize(text, model, voice=voice, speed=speed)
    if not audio:
        raise TtsError("NVIDIA TTS returned empty audio")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    # NVIDIA returns wav/pcm bytes; normalize to 16 kHz mono WAV if needed
    _write_audio_bytes(audio, out_wav)
    if progress:
        progress(1.0, "Speech generated")
    return out_wav


def _write_audio_bytes(audio: bytes, out_wav: Path) -> None:
    """Write raw audio bytes; re-encode to 16 kHz mono WAV when necessary."""
    head = audio[:12]
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        # already WAV — but maybe not 16k mono; normalize
        tmp = out_wav.with_suffix(".raw.wav")
        tmp.write_bytes(audio)
        try:
            from .audio_service import run_ffmpeg
            run_ffmpeg(["-i", str(tmp), "-ac", "1", "-ar", "16000",
                        "-c:a", "pcm_s16le", str(out_wav)])
            tmp.unlink(missing_ok=True)
            return
        except Exception:
            out_wav.write_bytes(audio)
            tmp.unlink(missing_ok=True)
            return
    # Assume mp3/other — convert
    tmp = out_wav.with_suffix(".bin")
    tmp.write_bytes(audio)
    from .audio_service import run_ffmpeg
    try:
        run_ffmpeg(["-i", str(tmp), "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", str(out_wav)])
    finally:
        tmp.unlink(missing_ok=True)


def _synth_offline(text: str, out_wav: Path, language: str, voice: str | None,
                   speed: float, payload: str,
                   progress: ProgressFn | None) -> Path:
    settings = load_settings()
    voice_id = voice or settings.get("offline_tts_voice", "")
    voices = piper_voices()
    chosen = None
    if voice_id:
        chosen = next((v for v in voices if v["id"] == voice_id), None)
    if chosen is None:
        # pick first voice for the requested language, else any
        lang_prefix = language.replace("-", "_")
        chosen = next((v for v in voices
                       if v["id"].lower().startswith(lang_prefix.lower())), None)
        if chosen is None:
            chosen = voices[0] if voices else None
    if chosen is None or not Path(chosen["path"]).exists():
        raise TtsError(
            "No offline TTS voice installed. Download a Piper voice from "
            "Settings → Offline Models (e.g. en_US-wanda-medium, ~60 MB), "
            "or switch to online mode.")

    ck = _cache_key("offline", chosen["id"], payload)
    hit = cache_get(ck)
    if hit is not None:
        import base64
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        out_wav.write_bytes(base64.b64decode(hit["audio_b64"]))
        if progress:
            progress(1.0, "Cached speech")
        return out_wav

    if progress:
        progress(0.4, f"Synthesizing with {chosen['name']}…")
    length_scale = 1.0 / speed if speed and speed > 0 else 1.0
    _piper_synth(text, Path(chosen["path"]), out_wav,
                 length_scale=length_scale)

    # Normalize to 16 kHz mono for the timeline mixer
    from .audio_service import run_ffmpeg
    tmp = out_wav.with_suffix(".pre.wav")
    out_wav.replace(tmp)
    try:
        run_ffmpeg(["-i", str(tmp), "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", str(out_wav)])
    finally:
        tmp.unlink(missing_ok=True)

    import base64
    cache_put(ck, "offline", chosen["id"], "tts",
              {"audio_b64": base64.b64encode(out_wav.read_bytes()).decode()})
    if progress:
        progress(1.0, "Speech generated")
    return out_wav


def list_voices(provider: str = "auto") -> dict[str, Any]:
    """Voices available per provider for the UI selector."""
    out: dict[str, Any] = {"offline": piper_voices(), "nvidia": []}
    try:
        caps = nvidia.discover_capabilities()
        out["nvidia"] = caps.get("tts", [])
    except Exception:
        out["nvidia"] = []
    return out
