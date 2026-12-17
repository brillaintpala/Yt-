"""Local media server: HTTP range-request streaming (206 Partial Content).

Serves files from the managed media directory only — path traversal is blocked,
MIME types are correct, CORS is permissive for the local frontend, and large
files stream from disk without loading into RAM.
"""
from __future__ import annotations

import mimetypes
import os
import re
from pathlib import Path
from typing import Iterator

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from starlette.middleware.base import BaseHTTPMiddleware

from ..config import MEDIA_DIR

# Ensure common media types are present even if the system mime db is thin
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/webm", ".webm")
mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("video/quicktime", ".mov")
mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("audio/wav", ".wav")
mimetypes.add_type("audio/ogg", ".ogg")
mimetypes.add_type("audio/flac", ".flac")
mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("text/vtt", ".vtt")
mimetypes.add_type("application/json", ".json")

RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")

CHUNK_SIZE = 1024 * 1024  # 1 MiB


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response


def resolve_media_path(rel_path: str) -> Path:
    """Resolve a relative path inside MEDIA_DIR; reject traversal attempts."""
    # Normalize and forbid absolute paths / parent traversal
    candidate = (MEDIA_DIR / rel_path.lstrip("/")).resolve()
    media_root = MEDIA_DIR.resolve()
    if candidate != media_root and media_root not in candidate.parents:
        raise ValueError("Path escapes the media directory")
    return candidate


def _parse_range(header: str, file_size: int) -> tuple[int, int] | None:
    """Return (start, end) inclusive, or None when the header is unsatisfiable."""
    m = RANGE_RE.match(header.strip())
    if not m:
        return None
    start_s, end_s = m.group(1), m.group(2)
    if start_s == "" and end_s == "":
        return None
    if start_s == "":  # suffix range: last N bytes
        length = int(end_s)
        if length <= 0:
            return None
        start = max(0, file_size - length)
        end = file_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else file_size - 1
    if start >= file_size or start > end:
        return None
    end = min(end, file_size - 1)
    return start, end


def _iter_file(path: Path, start: int, end: int) -> Iterator[bytes]:
    """Stream a byte range from disk without loading the whole file."""
    remaining = end - start + 1
    with open(path, "rb") as f:
        f.seek(start)
        while remaining > 0:
            chunk = f.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


async def serve_media(file_path: str, request: Request) -> Response:
    """Core range-request handler shared by the media app and the main app."""
    try:
        path = resolve_media_path(file_path)
    except ValueError:
        return Response(content="Forbidden", status_code=403)
    if not path.is_file():
        return Response(content="Not Found", status_code=404)

    file_size = path.stat().st_size
    content_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    range_header = request.headers.get("range")

    if range_header:
        parsed = _parse_range(range_header, file_size)
        if parsed is None:
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        start, end = parsed
        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(end - start + 1),
            "Content-Type": content_type,
        }
        if request.method == "HEAD":
            return Response(status_code=206, headers=headers)
        return StreamingResponse(
            _iter_file(path, start, end), status_code=206, headers=headers
        )

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(file_size),
        "Content-Type": content_type,
    }
    if request.method == "HEAD":
        return Response(status_code=200, headers=headers)
    # Full response streamed in chunks (FileResponse streams from disk)
    return FileResponse(path, headers=headers, media_type=content_type)


def create_media_app() -> FastAPI:
    """Standalone ASGI app for media streaming (also mountable into main app)."""
    app = FastAPI(title="YTDub Media Server", docs_url=None, redoc_url=None)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # local-only service; media is app-managed files
        allow_methods=["GET", "HEAD", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
    )
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/media/{file_path:path}")
    @app.head("/media/{file_path:path}")
    async def _serve(file_path: str, request: Request) -> Response:
        return await serve_media(file_path, request)

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "root": str(MEDIA_DIR)}

    return app


def media_url(rel_path: str) -> str:
    """URL path for a media file (frontend prefixes with server origin)."""
    return "/media/" + rel_path.replace(os.sep, "/").lstrip("/")
