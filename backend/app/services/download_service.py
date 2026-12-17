"""Download service: resumable downloads with pause/resume/cancel controls.

YouTube downloads go through yt-dlp (authorized public sources only — no DRM
bypass). Direct media URLs use a Range-based resumable HTTP downloader.
Progress (speed / ETA / size / bytes) is persisted to the jobs table so the
UI can poll it, and partial files (.part) enable resume after interruption.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests
import yt_dlp

from ..config import MEDIA_DIR, MAX_DOWNLOAD_WORKERS, YTDLP_CACHE
from ..db import execute, one, query

# ---------------------------------------------------------------------------
# Job registry (in-process control flags + DB persistence)
# ---------------------------------------------------------------------------
_control: dict[str, dict[str, Any]] = {}   # job_id -> {pause Event, cancel Event}
_lock = threading.Lock()
_sem = threading.Semaphore(MAX_DOWNLOAD_WORKERS)


class DownloadError(RuntimeError):
    pass


def _job_update(job_id: str, **fields: Any) -> None:
    sets = ", ".join(f"{k}=?" for k in fields)
    execute(
        f"UPDATE jobs SET {sets}, updated_at=? WHERE id=?",
        (*fields.values(), time.time(), job_id),
    )


def create_job(job_type: str, library_id: str | None, payload: dict) -> str:
    job_id = uuid.uuid4().hex[:16]
    execute(
        "INSERT INTO jobs(id, type, library_id, state, progress, message, payload_json,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (job_id, job_type, library_id, "queued", 0.0, "Queued",
         json.dumps(payload), time.time(), time.time()),
    )
    return job_id


def control_flags(job_id: str) -> tuple[threading.Event, threading.Event]:
    with _lock:
        if job_id not in _control:
            _control[job_id] = {"pause": threading.Event(), "cancel": threading.Event()}
        return _control[job_id]["pause"], _control[job_id]["cancel"]


def pause_job(job_id: str) -> bool:
    row = one("SELECT state FROM jobs WHERE id=?", (job_id,))
    if not row or row["state"] not in ("queued", "running"):
        return False
    pause, _ = control_flags(job_id)
    pause.set()
    _job_update(job_id, state="paused", message="Paused")
    return True


def resume_job(job_id: str) -> bool:
    row = one("SELECT state FROM jobs WHERE id=?", (job_id,))
    if not row or row["state"] != "paused":
        return False
    pause, cancel = control_flags(job_id)
    pause.clear()
    cancel.clear()
    _job_update(job_id, state="queued", message="Resuming…")
    # Re-dispatch based on payload
    payload = json.loads(row["payload_json"] or "{}") if row else {}
    jtype = one("SELECT type FROM jobs WHERE id=?", (job_id,))
    if jtype and jtype["type"] == "download":
        threading.Thread(target=_run_download, args=(job_id,), daemon=True).start()
    return True


def cancel_job(job_id: str) -> bool:
    row = one("SELECT state FROM jobs WHERE id=?", (job_id,))
    if not row or row["state"] in ("done", "error", "canceled"):
        return False
    pause, cancel = control_flags(job_id)
    pause.clear()
    cancel.set()
    _job_update(job_id, state="canceled", message="Canceled", progress=0)
    return True


def _check_control(job_id: str) -> None:
    """Block while paused; raise when canceled."""
    pause, cancel = control_flags(job_id)
    while pause.is_set() and not cancel.is_set():
        time.sleep(0.25)
    if cancel.is_set():
        raise DownloadError("canceled")


# ---------------------------------------------------------------------------
# Direct HTTP downloader (resumable, Range-based)
# ---------------------------------------------------------------------------
_SAFE_NAME_RE = re.compile(r"[^\w.\- ()\[\]]+")


def sanitize_filename(name: str, fallback: str = "download") -> str:
    """Strip path separators and dangerous characters (path-traversal guard)."""
    name = os.path.basename(name or "").strip()
    name = _SAFE_NAME_RE.sub("_", name)
    name = name.lstrip(".")
    if not name or name in (".", ".."):
        name = fallback
    return name[:180]


def _direct_download(job_id: str, url: str, dest_dir: Path, filename: str | None) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise DownloadError("Only http(s) downloads are supported")
    if parsed.hostname in ("localhost", "127.0.0.1", "::1"):
        pass  # local test servers are allowed for authorized sources

    _job_update(job_id, state="running", message="Connecting…")
    session = requests.Session()
    headers = {}
    part_path: Path | None = None
    if filename:
        part_path = dest_dir / (sanitize_filename(filename) + ".part")
        if part_path.exists():
            headers["Range"] = f"bytes={part_path.stat().st_size}-"

    resp = session.get(url, stream=True, timeout=30, headers=headers)
    if resp.status_code == 416:  # already complete
        resp.close()
    elif resp.status_code in (200, 206):
        pass
    else:
        resp.close()
        raise DownloadError(f"Server returned HTTP {resp.status_code}")

    total = None
    if resp.status_code == 206:
        crange = resp.headers.get("Content-Range", "")
        m = re.match(r"bytes \d+-\d+/(\d+)", crange)
        if m:
            total = int(m.group(1))
        mode = "ab"
    else:
        cl = resp.headers.get("Content-Length")
        total = int(cl) if cl else None
        mode = "wb"
        if part_path and part_path.exists():
            part_path.unlink()  # server ignored Range — restart

    if not filename:
        cd = resp.headers.get("Content-Disposition", "")
        m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
        filename = m.group(1) if m else urlparse(url).path.rsplit("/", 1)[-1] or "download"
    if part_path is None:
        part_path = dest_dir / (sanitize_filename(filename) + ".part")

    final_path = dest_dir / sanitize_filename(filename)
    done = part_path.stat().st_size if part_path.exists() and mode == "ab" else 0

    speed_avg = 0.0
    window_start = time.time()
    window_bytes = 0
    last_emit = 0.0

    with open(part_path, mode) as f:
        for chunk in resp.iter_content(chunk_size=256 * 1024):
            _check_control(job_id)
            if not chunk:
                continue
            f.write(chunk)
            done += len(chunk)
            window_bytes += len(chunk)
            now = time.time()
            elapsed = now - window_start
            if elapsed >= 1.0:
                speed_avg = window_bytes / elapsed
                window_start = now
                window_bytes = 0
            if now - last_emit >= 0.5:
                last_emit = now
                pct = (done / total) if total else 0.0
                eta = (total - done) / speed_avg if total and speed_avg > 0 else 0
                _job_update(
                    job_id,
                    progress=min(pct, 0.999),
                    downloaded_bytes=done,
                    total_bytes=total or 0,
                    speed=speed_avg,
                    eta=eta,
                    message=f"{pct * 100:.1f}% · {_fmt_bytes(speed_avg)}/s",
                )
    resp.close()
    part_path.replace(final_path)
    return final_path


def _fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


# ---------------------------------------------------------------------------
# yt-dlp downloader (YouTube and other supported extractors)
# ---------------------------------------------------------------------------
def _ytdlp_download(job_id: str, url: str, outtmpl: str,
                    quality: str = "best") -> dict[str, Any]:
    fmt: str
    if quality == "audio":
        fmt = "bestaudio[ext=m4a]/bestaudio/best"
    elif quality in ("1080", "720", "480"):
        h = int(quality)
        fmt = (f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
               f"best[height<={h}]/bestvideo[height<={h}]+bestaudio/best")
    else:
        fmt = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"

    last_emit = 0.0
    state = {"canceled": False}

    def progress_hook(d: dict[str, Any]) -> None:
        nonlocal last_emit
        _check_control(job_id)
        status = d.get("status")
        now = time.time()
        if status == "downloading" and now - last_emit >= 0.5:
            last_emit = now
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            speed = d.get("speed") or 0
            eta = d.get("eta") or 0
            pct = (done / total) if total else 0.0
            _job_update(
                job_id,
                progress=min(pct, 0.999),
                downloaded_bytes=done,
                total_bytes=total,
                speed=speed or 0,
                eta=eta or 0,
                message=f"{pct * 100:.1f}% · {_fmt_bytes(speed or 0)}/s",
            )
        elif status == "finished":
            _job_update(job_id, progress=0.99, message="Post-processing…", speed=0, eta=0)

    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "format": fmt,
        "outtmpl": outtmpl,
        "cachedir": str(YTDLP_CACHE),
        "noplaylist": True,
        "progress_hooks": [progress_hook],
        "retries": 3,
        "fragment_retries": 3,
        "continuedl": True,          # resume partial downloads
        "nopart": False,
        "socket_timeout": 20,
        "merge_output_format": "mp4" if quality != "audio" else None,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    if state["canceled"]:
        raise DownloadError("canceled")
    # Resolve final filename
    filename = ydl.prepare_filename(info)
    if not Path(filename).exists():
        # merged output may have a different ext
        p = Path(filename)
        cands = list(p.parent.glob(p.stem + ".*"))
        if cands:
            filename = str(cands[0])
    return {"path": filename, "info": info}


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------
def start_download(url: str, library_id: str | None = None,
                   filename: str | None = None, quality: str = "best",
                   dest_subdir: str = "") -> str:
    job_id = create_job("download", library_id, {
        "url": url, "filename": filename, "quality": quality,
        "dest_subdir": dest_subdir,
    })
    control_flags(job_id)  # init flags
    threading.Thread(target=_run_download, args=(job_id,), daemon=True).start()
    return job_id


def _run_download(job_id: str) -> None:
    row = one("SELECT payload_json, library_id FROM jobs WHERE id=?", (job_id,))
    if not row:
        return
    payload = json.loads(row["payload_json"] or "{}")
    library_id = row["library_id"]
    url = payload["url"]
    quality = payload.get("quality", "best")
    dest_subdir = payload.get("dest_subdir", "")
    dest_dir = MEDIA_DIR / (dest_subdir or "incoming")
    dest_dir.mkdir(parents=True, exist_ok=True)

    with _sem:
        try:
            _job_update(job_id, state="running", message="Starting…")
            from .video_service import is_youtube_url, validate_url
            url = validate_url(url)
            if is_youtube_url(url) or not _looks_direct(url):
                outtmpl = str(dest_dir / sanitize_filename(
                    payload.get("filename") or "%(title)s [%(id)s]") + ".%(ext)s")
                result = _ytdlp_download(job_id, url, outtmpl, quality)
                final = Path(result["path"])
                info = result.get("info") or {}
                title = info.get("title")
            else:
                final = _direct_download(job_id, url, dest_dir, payload.get("filename"))
                title = payload.get("filename") or final.stem
            _job_update(
                job_id, state="done", progress=1.0, message="Completed",
                speed=0, eta=0,
                downloaded_bytes=final.stat().st_size,
                total_bytes=final.stat().st_size,
            )
            # attach result path for consumers
            execute("UPDATE jobs SET payload_json=? WHERE id=?",
                    (json.dumps({**payload, "result_path": str(final),
                                 "result_title": title}), job_id))
            # register the file on the library row so the player/pipeline
            # can find it (video_path + files table + download_status)
            if library_id:
                size = final.stat().st_size
                execute(
                    "INSERT OR REPLACE INTO files(id, library_id, kind, path,"
                    " size, created_at) VALUES (?,?,?,?,?,?)",
                    (f"{library_id}:video", library_id, "video", str(final),
                     size, time.time()))
                execute(
                    "UPDATE library SET video_path=?, download_status='done',"
                    " title=COALESCE(title, ?), updated_at=? WHERE id=?",
                    (str(final), title, time.time(), library_id))
                _maybe_auto_dub(library_id)
        except DownloadError as e:
            if str(e) == "canceled":
                return  # state already set
            _job_update(job_id, state="error", error=str(e), message=str(e))
        except Exception as e:  # noqa: BLE001 — surface any failure honestly
            msg = str(e) or type(e).__name__
            _job_update(job_id, state="error", error=msg, message=msg)


def _maybe_auto_dub(library_id: str) -> None:
    """Honor the auto_dubbing toggle: run the pipeline after a download.

    Guarded against re-entry — a dubbing job already active for this
    library (including the pipeline's own internal download) skips this.
    """
    from ..config import load_settings
    settings = load_settings()
    if not settings.get("auto_dubbing"):
        return
    active = one(
        "SELECT id FROM jobs WHERE library_id=? AND type='dubbing'"
        " AND state IN ('queued','running') LIMIT 1", (library_id,))
    if active:
        return
    lib = one("SELECT target_language FROM library WHERE id=?",
              (library_id,))
    target = ((lib["target_language"] if lib else None)
              or settings.get("default_target_language", "es"))
    from . import dubbing_service
    try:
        dubbing_service.start_dubbing(library_id, target)
    except Exception:  # noqa: BLE001 — auto-trigger must never break download
        pass


def _looks_direct(url: str) -> bool:
    """Heuristic: direct file URLs (yt-dlp generic extractor handles the rest)."""
    path = urlparse(url).path.lower()
    return any(path.endswith(ext) for ext in (
        ".mp4", ".webm", ".mkv", ".mov", ".m4v", ".mp3", ".m4a", ".wav",
        ".ogg", ".opus", ".flac", ".avi",
    ))


def list_jobs(job_type: str | None = None, limit: int = 50) -> list[dict]:
    if job_type:
        rows = query(
            "SELECT * FROM jobs WHERE type=? ORDER BY created_at DESC LIMIT ?",
            (job_type, limit))
    else:
        rows = query("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = json.loads(d.pop("payload_json") or "{}")
        out.append(d)
    return out
