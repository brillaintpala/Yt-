"""REST API routers: videos, downloads, library, dubbing, models, settings."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from ..config import (APP_VERSION, MEDIA_DIR, load_settings,
                      nvidia_key_masked, save_settings, set_nvidia_api_key)
from ..db import execute, one, query
from ..services import (audio_service, download_service, dubbing_service,
                        offline_model_manager, subtitle_service,
                        translation_service, tts_service, video_service)
from ..services.nvidia_api_service import NvidiaApiService, NvidiaError, registry

nvidia = NvidiaApiService()

router = APIRouter(prefix="/api")

# ---------------------------------------------------------------------------
# Settings / feature toggles
# ---------------------------------------------------------------------------


class SettingsIn(BaseModel):
    settings: dict[str, Any]


@router.get("/settings")
def get_settings() -> dict:
    return {"settings": load_settings()}


@router.put("/settings")
def put_settings(body: SettingsIn) -> dict:
    merged = save_settings(body.settings)
    return {"settings": merged}


# ---------------------------------------------------------------------------
# NVIDIA status / model discovery
# ---------------------------------------------------------------------------


class KeyIn(BaseModel):
    key: str


@router.get("/nvidia/status")
def nvidia_status() -> dict:
    out = {
        "configured": nvidia.configured,
        "key_masked": nvidia_key_masked(),
        "base_url": nvidia._base_url,
        "stats": nvidia.stats(),
        "providers": [
            {"name": p.name, "label": p.label,
             "capabilities": sorted(p.capabilities),
             "configured": bool(p.is_configured())}
            for p in registry.all()
        ],
    }
    if nvidia.configured:
        try:
            caps = nvidia.discover_capabilities()
            out["models"] = {
                "total": len(nvidia.list_models()),
                "asr": caps["asr"][:10],
                "tts": caps["tts"][:10],
                "chat": caps["chat"][:10],
            }
            out["discovery_ok"] = True
        except NvidiaError as e:
            out["discovery_ok"] = False
            out["discovery_error"] = str(e)
    return out


@router.post("/nvidia/key")
def set_key(body: KeyIn) -> dict:
    set_nvidia_api_key(body.key)
    nvidia._models = None  # invalidate cache
    return {"configured": True, "key_masked": nvidia_key_masked()}


@router.delete("/nvidia/key")
def clear_key() -> dict:
    set_nvidia_api_key("")
    nvidia._models = None
    return {"configured": False}


@router.get("/nvidia/models")
def nvidia_models(force: bool = False) -> dict:
    try:
        models = nvidia.list_models(force=force)
    except NvidiaError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return {"models": models, "count": len(models)}


# ---------------------------------------------------------------------------
# Video info
# ---------------------------------------------------------------------------


class UrlIn(BaseModel):
    url: str


@router.post("/videos/info")
def video_info(body: UrlIn) -> dict:
    try:
        return video_service.extract_info(body.url)
    except video_service.VideoValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # yt-dlp raises many types
        raise HTTPException(status_code=502,
                            detail=f"Could not fetch video info: {e}")


# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------


class DownloadIn(BaseModel):
    url: str
    library_id: str | None = None
    filename: str | None = None
    quality: str | None = None
    auto_play: bool | None = None


@router.post("/downloads")
def start_download(body: DownloadIn) -> dict:
    settings = load_settings()
    quality = body.quality or settings.get("download_quality", "best")
    try:
        url = video_service.validate_url(body.url)
    except video_service.VideoValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))

    lib_id = body.library_id
    if not lib_id:
        lib_id = uuid.uuid4().hex[:16]
        execute(
            "INSERT INTO library(id, source_url, created_at, updated_at,"
            " download_status) VALUES (?,?,?,?,?)",
            (lib_id, url, time.time(), time.time(), "queued"))
    else:
        execute("UPDATE library SET download_status='queued', updated_at=?"
                " WHERE id=?", (time.time(), lib_id))

    job_id = download_service.start_download(
        url, library_id=lib_id, filename=body.filename, quality=quality,
        dest_subdir=lib_id)
    return {"job_id": job_id, "library_id": lib_id}


@router.get("/downloads")
def list_downloads() -> dict:
    return {"jobs": download_service.list_jobs("download")}


@router.post("/downloads/{job_id}/pause")
def pause_download(job_id: str) -> dict:
    if not download_service.pause_job(job_id):
        raise HTTPException(status_code=409, detail="Job not pausable")
    return {"ok": True}


@router.post("/downloads/{job_id}/resume")
def resume_download(job_id: str) -> dict:
    if not download_service.resume_job(job_id):
        raise HTTPException(status_code=409, detail="Job not resumable")
    return {"ok": True}


@router.post("/downloads/{job_id}/cancel")
def cancel_download(job_id: str) -> dict:
    if not download_service.cancel_job(job_id):
        raise HTTPException(status_code=409, detail="Job not cancellable")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------


def _media_url(path: str | None) -> str | None:
    """Absolute filesystem path → relative /media/ URL (None if outside)."""
    if not path:
        return None
    try:
        return "/media/" + Path(path).relative_to(MEDIA_DIR).as_posix()
    except ValueError:
        return None


def _attach_media_urls(d: dict, files: list[dict]) -> None:
    """Derive playable video/audio/subtitle/thumbnail URLs for a library row."""
    video = next((f["path"] for f in files if f["kind"] == "video"), None)
    if not video:
        # fall back to the library's own video_path column
        video = d.get("video_path")
    d["video_url"] = _media_url(video) if video and Path(video).exists() else None
    thumb = d.get("thumbnail_path")
    d["thumbnail_url"] = (
        _media_url(thumb)
        if thumb and not str(thumb).startswith(("http://", "https://"))
        and Path(thumb).exists() else None)
    d["audio_urls"] = {
        f["kind"]: _media_url(f["path"])
        for f in files if f["kind"] in ("original_audio", "dubbed_audio")
    }
    # session-only dubbed track (save_dubbed_audio off): playable this
    # session from work/ but never listed as a library asset
    if "dubbed_audio" not in d["audio_urls"]:
        session_track = MEDIA_DIR / d["id"] / "work" / "dubbed_audio.mp3"
        if session_track.exists():
            d["audio_urls"]["dubbed_audio"] = _media_url(str(session_track))
    d["subtitle_urls"] = {
        f["kind"]: _media_url(f["path"])
        for f in files if f["kind"] in ("subtitle_src", "subtitle_dst")
    }


@router.get("/library")
def list_library() -> dict:
    rows = query("SELECT * FROM library ORDER BY created_at DESC")
    out = []
    for r in rows:
        d = dict(r)
        files = query("SELECT kind, path, size FROM files WHERE library_id=?",
                      (d["id"],))
        d["files"] = [dict(f) for f in files]
        _attach_media_urls(d, d["files"])
        out.append(d)
    return {"items": out}


@router.get("/library/{lib_id}")
def get_library_item(lib_id: str) -> dict:
    row = one("SELECT * FROM library WHERE id=?", (lib_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    d = dict(row)
    d["files"] = [dict(f) for f in query(
        "SELECT kind, path, size, created_at FROM files WHERE library_id=?",
        (lib_id,))]
    _attach_media_urls(d, d["files"])
    from ..services.transcription_service import load_transcript
    d["transcript_original"] = load_transcript(lib_id, "original")
    d["transcript_translated"] = load_transcript(lib_id, "translated")
    return d


class TranscriptIn(BaseModel):
    kind: str  # original | translated
    segments: list[dict]


@router.put("/library/{lib_id}/transcript")
def put_transcript(lib_id: str, body: TranscriptIn) -> dict:
    from ..services.transcription_service import save_transcript
    if body.kind not in ("original", "translated"):
        raise HTTPException(status_code=400, detail="kind must be original|translated")
    save_transcript(lib_id, body.kind, body.segments)
    # also write subtitle files so the player picks them up
    settings = load_settings()
    out_dir = MEDIA_DIR / lib_id
    if body.kind == "original" and settings.get("save_transcript"):
        subtitle_service.save_subtitles(body.segments,
                                        out_dir / "transcript_original.srt")
    if body.kind == "translated" and settings.get("save_translated_subtitles"):
        subtitle_service.save_subtitles(body.segments,
                                        out_dir / "transcript_translated.srt")
    return {"ok": True}


@router.delete("/library/{lib_id}/files/{kind}")
def delete_library_file(lib_id: str, kind: str) -> dict:
    """Delete a generated file without touching the original video."""
    row = one("SELECT path FROM files WHERE library_id=? AND kind=?",
              (lib_id, kind))
    if not row:
        raise HTTPException(status_code=404, detail="File not found")
    protected = {"video", "thumbnail"}
    if kind in protected:
        raise HTTPException(status_code=400,
                            detail="Original video/thumbnail cannot be deleted")
    p = Path(row["path"])
    if p.exists():
        p.unlink()
    execute("DELETE FROM files WHERE library_id=? AND kind=?", (lib_id, kind))
    if kind in ("subtitle_src",):
        execute("DELETE FROM transcripts WHERE library_id=? AND kind='original'",
                (lib_id,))
    if kind in ("subtitle_dst",):
        execute("DELETE FROM transcripts WHERE library_id=? AND kind='translated'",
                (lib_id,))
    return {"ok": True}


@router.delete("/library/{lib_id}")
def delete_library_item(lib_id: str) -> dict:
    rows = query("SELECT path, kind FROM files WHERE library_id=?", (lib_id,))
    for r in rows:
        p = Path(r["path"])
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass
    execute("DELETE FROM files WHERE library_id=?", (lib_id,))
    execute("DELETE FROM transcripts WHERE library_id=?", (lib_id,))
    execute("DELETE FROM library WHERE id=?", (lib_id,))
    # remove work dir
    import shutil
    wd = MEDIA_DIR / lib_id / "work"
    if wd.exists():
        shutil.rmtree(wd, ignore_errors=True)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Dubbing
# ---------------------------------------------------------------------------


class DubIn(BaseModel):
    url: str | None = None
    library_id: str | None = None
    target_language: str
    source_language: str | None = None


@router.post("/dubbing")
def start_dubbing(body: DubIn) -> dict:
    lib_id = body.library_id
    if not lib_id and body.url:
        # create library entry from URL (metadata fetched best-effort)
        lib_id = uuid.uuid4().hex[:16]
        title = None
        thumb = None
        try:
            info = video_service.extract_info(body.url)
            title = info.get("title")
            thumb = info.get("thumbnail")
        except Exception:
            pass
        (MEDIA_DIR / lib_id).mkdir(parents=True, exist_ok=True)
        execute(
            "INSERT INTO library(id, source_url, title, thumbnail_path,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (lib_id, body.url, title, thumb, time.time(), time.time()))
    if not lib_id:
        raise HTTPException(status_code=400, detail="url or library_id required")
    job_id = dubbing_service.start_dubbing(lib_id, body.target_language,
                                           body.source_language)
    return {"job_id": job_id, "library_id": lib_id}


@router.get("/dubbing")
def list_dubbing() -> dict:
    return {"jobs": download_service.list_jobs("dubbing")}


# ---------------------------------------------------------------------------
# Offline models
# ---------------------------------------------------------------------------


@router.get("/models")
def models() -> dict:
    return {
        "models": offline_model_manager.list_models(),
        "storage": offline_model_manager.storage_info(),
        "engines": offline_model_manager.engine_status(),
        "argos_pairs": translation_service.argos_installed_pairs(),
        "piper_voices": tts_service.piper_voices(),
    }


@router.post("/models/{model_id}/download")
def model_download(model_id: str) -> dict:
    try:
        job_id = offline_model_manager.start_model_download(model_id)
    except offline_model_manager.ModelError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"job_id": job_id}


@router.get("/models/downloads/{job_id}")
def model_download_status(job_id: str) -> dict:
    st = offline_model_manager.download_status(job_id)
    if not st:
        raise HTTPException(status_code=404, detail="Unknown download")
    return st


@router.post("/models/downloads/{job_id}/cancel")
def model_download_cancel(job_id: str) -> dict:
    return {"ok": offline_model_manager.cancel_model_download(job_id)}


@router.delete("/models/{model_id}")
def model_remove(model_id: str) -> dict:
    if not offline_model_manager.remove_model(model_id):
        raise HTTPException(status_code=404, detail="Not installed")
    return {"ok": True}


@router.post("/models/argos/install")
def argos_install(body: dict) -> dict:
    """Install an .argosmodel file from the local models dir (offline import)."""
    path = body.get("path", "")
    p = Path(path).resolve()
    allowed = (Path(offline_model_manager.ARGOS_DIR).resolve(),
               Path(offline_model_manager.CACHE_DIR).resolve())
    if not any(str(p).startswith(str(a)) for a in allowed) or not p.exists():
        raise HTTPException(status_code=400,
                            detail="File must be inside data/models/argos or cache")
    try:
        translation_service.install_argos_model(p)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"ok": True, "pairs": translation_service.argos_installed_pairs()}


# ---------------------------------------------------------------------------
# Subtitles
# ---------------------------------------------------------------------------


class SubIn(BaseModel):
    format: str  # srt | vtt
    segments: list[dict]
    offset_ms: int = 0


@router.post("/subtitles/render")
def render_subtitles(body: SubIn) -> dict:
    if body.format == "vtt":
        content = subtitle_service.to_vtt(body.segments, body.offset_ms)
    else:
        content = subtitle_service.to_srt(body.segments, body.offset_ms)
    return {"content": content, "format": body.format}


@router.post("/subtitles/parse")
def parse_subtitles(body: dict) -> dict:
    content = body.get("content", "")
    try:
        segs = subtitle_service.parse_auto(content, body.get("format"))
    except subtitle_service.SubtitleError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"segments": segs}


# ---------------------------------------------------------------------------
# Jobs (generic polling)
# ---------------------------------------------------------------------------


@router.get("/jobs")
def jobs(type: str | None = None) -> dict:
    return {"jobs": download_service.list_jobs(type)}


@router.get("/jobs/{job_id}")
def job_detail(job_id: str) -> dict:
    row = one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    d = dict(row)
    d["payload"] = json.loads(d.pop("payload_json") or "{}")
    return d


# ---------------------------------------------------------------------------
# System info
# ---------------------------------------------------------------------------


@router.get("/system")
def system_info() -> dict:
    return {
        "version": APP_VERSION,
        "ffmpeg": audio_service.ffmpeg_exe(),
        "storage": offline_model_manager.storage_info(),
        "engines": offline_model_manager.engine_status(),
        "media_root": str(MEDIA_DIR),
    }
