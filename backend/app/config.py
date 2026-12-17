"""Application configuration: paths, environment, feature defaults."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
DATA_DIR = Path(os.environ.get("YTDUB_DATA_DIR", REPO_ROOT / "data")).resolve()

MEDIA_DIR = DATA_DIR / "media"
MODELS_DIR = DATA_DIR / "models"
CACHE_DIR = DATA_DIR / "cache"
TMP_DIR = DATA_DIR / "tmp"
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"

DB_PATH = DATA_DIR / "app.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
SECRETS_PATH = DATA_DIR / "secrets.json"  # API keys — never committed

for _d in (DATA_DIR, MEDIA_DIR, MODELS_DIR, CACHE_DIR, TMP_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------
APP_VERSION = "1.0.0"
HOST = os.environ.get("YTDUB_HOST", "0.0.0.0")
PORT = int(os.environ.get("YTDUB_PORT", "8765"))

NVIDIA_BASE_URL = os.environ.get(
    "NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"
).rstrip("/")
NVIDIA_KEY_ENV = "NVIDIA_API_KEY"

# ---------------------------------------------------------------------------
# Downloads / media
# ---------------------------------------------------------------------------
MAX_DOWNLOAD_WORKERS = int(os.environ.get("YTDUB_MAX_DOWNLOADS", "3"))
YTDLP_CACHE = CACHE_DIR / "ytdlp"
YTDLP_CACHE.mkdir(parents=True, exist_ok=True)

# Only these hosts may be downloaded as "direct media" (SSRF guard).
# YouTube and other extractors go through yt-dlp which has its own validation.
ALLOWED_DIRECT_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "youtu.be",
    "m.youtube.com",
    "music.youtube.com",
}

# ---------------------------------------------------------------------------
# Feature toggle defaults (every feature independently configurable)
# ---------------------------------------------------------------------------
DEFAULT_SETTINGS: dict[str, Any] = {
    # pipeline
    "auto_transcription": True,
    "auto_translation": True,
    "ai_voice_generation": True,
    "auto_dubbing": True,
    "auto_language_detection": True,
    "auto_subtitle_sync": True,
    # audio tracks
    "original_audio": True,
    "dubbed_audio": True,
    "background_preservation": True,
    # captions
    "original_captions": True,
    "translated_captions": True,
    "dual_captions": False,
    # downloads / playback
    "auto_download": True,
    "auto_play_after_download": True,
    # target language used when auto_dubbing kicks in after a download
    "default_target_language": "es",
    "save_transcript": True,
    "save_dubbed_audio": True,
    "save_translated_subtitles": True,
    # processing mode: online | offline | hybrid
    "processing_mode": "hybrid",
    "offline_processing": False,
    # providers (auto = choose best available)
    "transcription_provider": "auto",       # auto | nvidia | offline
    "translation_provider": "auto",         # auto | nvidia | offline
    "tts_provider": "auto",                 # auto | nvidia | offline
    "nvidia_transcription_model": "auto",
    "nvidia_translation_model": "auto",
    "nvidia_tts_model": "auto",
    "offline_asr_model": "ggml-tiny.bin",
    "offline_tts_voice": "en_US-wanda-medium",
    # player
    "playback_speed": 1.0,
    "resume_playback": True,
    # subtitles style
    "subtitle_font": "Inter, system-ui, sans-serif",
    "subtitle_font_size": 22,
    "subtitle_text_color": "#ffffff",
    "subtitle_background_opacity": 0.65,
    "subtitle_position": "bottom",          # bottom | top | middle
    "subtitle_timing_offset_ms": 0,
    "subtitle_max_width": 80,
    # downloads
    "download_quality": "best",             # best | 1080 | 720 | 480 | audio
    "storage_location": str(MEDIA_DIR),
    # nvidia
    "nvidia_model_cache_ttl": 3600,
}


def load_settings() -> dict[str, Any]:
    """Load persisted settings merged over defaults. Persisted across restarts."""
    settings = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            stored = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                settings.update(stored)
        except (json.JSONDecodeError, OSError):
            pass
    return settings


def save_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Persist settings atomically. Only known keys are written."""
    merged = load_settings()
    for k, v in settings.items():
        if k in DEFAULT_SETTINGS:
            merged[k] = v
    tmp = SETTINGS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(SETTINGS_PATH)
    return merged


# ---------------------------------------------------------------------------
# Secrets (NVIDIA API key etc.) — backend only, never sent to the frontend
# ---------------------------------------------------------------------------
def _load_secrets() -> dict[str, Any]:
    if SECRETS_PATH.exists():
        try:
            return json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _save_secrets(secrets_dict: dict[str, Any]) -> None:
    tmp = SECRETS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(secrets_dict, indent=2), encoding="utf-8")
    tmp.replace(SECRETS_PATH)
    try:
        os.chmod(SECRETS_PATH, 0o600)
    except OSError:
        pass


def get_nvidia_api_key() -> str | None:
    """Resolve NVIDIA API key: env var wins, then secure local store."""
    key = os.environ.get(NVIDIA_KEY_ENV, "").strip()
    if key:
        return key
    stored = _load_secrets().get("nvidia_api_key", "").strip()
    return stored or None


def set_nvidia_api_key(key: str) -> None:
    s = _load_secrets()
    s["nvidia_api_key"] = key.strip()
    _save_secrets(s)


def nvidia_key_masked() -> str | None:
    """Return a masked hint of the configured key (never the key itself)."""
    key = get_nvidia_api_key()
    if not key:
        return None
    if len(key) <= 10:
        return "*" * len(key)
    return f"{key[:7]}...{key[-4:]}"


def new_session_secret() -> str:
    return secrets.token_urlsafe(32)
