"""Video metadata service: validate URLs, fetch info + formats via yt-dlp."""
from __future__ import annotations

import re
from typing import Any

import yt_dlp

from ..config import YTDLP_CACHE

YOUTUBE_RE = re.compile(
    r"^(https?://)?(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/", re.I
)


class VideoValidationError(ValueError):
    pass


def is_youtube_url(url: str) -> bool:
    return bool(YOUTUBE_RE.match(url.strip()))


def validate_url(url: str) -> str:
    """Validate and normalize a pasted URL. Raises VideoValidationError."""
    url = (url or "").strip()
    if not url:
        raise VideoValidationError("URL is empty")
    if len(url) > 2048:
        raise VideoValidationError("URL is too long")
    # Allow bare youtu.be / youtube IDs pasted without scheme
    if re.fullmatch(r"[\w-]{11}", url):
        url = f"https://www.youtube.com/watch?v={url}"
    if not url.startswith(("http://", "https://")):
        if YOUTUBE_RE.match(url):
            url = "https://" + url
        else:
            raise VideoValidationError("Only http(s) URLs are accepted")
    if not (is_youtube_url(url) or url.startswith(("http://localhost", "https://localhost",
                                                   "http://127.0.0.1", "https://127.0.0.1",
                                                   "http://[::1]"))):
        # Non-YouTube: still allowed (yt-dlp generic extractor / direct media),
        # but must parse as a normal URL.
        from urllib.parse import urlparse
        p = urlparse(url)
        if not p.netloc or ".." in p.netloc:
            raise VideoValidationError("Invalid URL host")
    return url


def _format_row(f: dict[str, Any]) -> dict[str, Any]:
    return {
        "format_id": f.get("format_id"),
        "ext": f.get("ext"),
        "vcodec": f.get("vcodec"),
        "acodec": f.get("acodec"),
        "width": f.get("width"),
        "height": f.get("height"),
        "fps": f.get("fps"),
        "filesize": f.get("filesize") or f.get("filesize_approx"),
        "tbr": f.get("tbr"),
        "abr": f.get("abr"),
        "protocol": f.get("protocol"),
        "note": f.get("format_note", ""),
        "quality": f.get("quality"),
        "has_video": bool(f.get("vcodec") and f.get("vcodec") != "none"),
        "has_audio": bool(f.get("acodec") and f.get("acodec") != "none"),
    }


def extract_info(url: str, download: bool = False) -> dict[str, Any]:
    """Fetch video metadata (title, duration, thumbnail, formats, languages)."""
    url = validate_url(url)
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": not download,
        "cachedir": str(YTDLP_CACHE),
        "noplaylist": True,
        "extract_flat": False,
        "socket_timeout": 20,
        "retries": 2,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=download)

    if info.get("_type") == "playlist" and info.get("entries"):
        info = info["entries"][0]

    formats = [_format_row(f) for f in (info.get("formats") or [])]
    # Available audio languages / subtitle languages
    audio_langs = sorted({
        f.get("language") for f in (info.get("formats") or [])
        if f.get("language") and (f.get("acodec") or "none") != "none"
    } - {None})
    subs = info.get("subtitles") or {}
    auto_subs = info.get("automatic_captions") or {}

    return {
        "id": info.get("id"),
        "title": info.get("title"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "uploader": info.get("uploader") or info.get("channel"),
        "uploader_id": info.get("uploader_id") or info.get("channel_id"),
        "webpage_url": info.get("webpage_url") or url,
        "extractor": info.get("extractor_key") or info.get("extractor"),
        "view_count": info.get("view_count"),
        "age_limit": info.get("age_limit"),
        "language": info.get("language"),
        "audio_languages": audio_langs,
        "subtitle_languages": sorted(set(subs.keys()) | set(auto_subs.keys())),
        "formats": formats,
        "is_youtube": is_youtube_url(url),
    }


def fetch_thumbnail(url: str, dest_no_ext: str) -> str | None:
    """Download the best thumbnail to dest_no_ext.* and return the path."""
    url = validate_url(url)
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "writethumbnail": True,
        "outtmpl": dest_no_ext + ".%(ext)s",
        "cachedir": str(YTDLP_CACHE),
        "noplaylist": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(url, download=True)
        from pathlib import Path
        cands = sorted(Path(dest_no_ext).parent.glob(Path(dest_no_ext).name + ".*"))
        for c in cands:
            if c.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                return str(c)
    except Exception:
        return None
    return None
