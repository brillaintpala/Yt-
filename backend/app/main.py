"""YTDub backend: FastAPI app serving the REST API, media server and UI."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import FRONTEND_DIST, HOST, PORT, MEDIA_DIR
from .db import get_conn, one, query
from .routers.api import router as api_router
from .services.media_server import (SecurityHeadersMiddleware, create_media_app,
                                    resolve_media_path)

app = FastAPI(title="YTDub — AI Video Dubber", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
)
app.add_middleware(SecurityHeadersMiddleware)

app.include_router(api_router)

# Mount the media (range-request) server under /media
media_app = create_media_app()


@app.get("/media/{file_path:path}")
@app.head("/media/{file_path:path}")
async def media_entry(file_path: str, request: Request):
    from .services.media_server import serve_media
    return await serve_media(file_path, request)


# ---------------------------------------------------------------------------
# Server-Sent Events: live job progress for the UI
# ---------------------------------------------------------------------------
async def _event_generator(request: Request):
    last: dict[str, str] = {}
    try:
        while True:
            if await request.is_disconnected():
                break
            rows = query(
                "SELECT id, state, progress, message, speed, eta, total_bytes,"
                " downloaded_bytes, error, type FROM jobs"
                " ORDER BY updated_at DESC LIMIT 30")
            snapshot = {}
            payload_lines = []
            for r in rows:
                d = dict(r)
                sig = f"{d['state']}:{d['progress']:.3f}:{d['message']}"
                snapshot[d["id"]] = sig
                if last.get(d["id"]) != sig:
                    payload_lines.append(d)
            if payload_lines or not last:
                data = json.dumps({"jobs": payload_lines if last else
                                   [dict(r) for r in rows]})
                yield f"data: {data}\n\n"
            last = snapshot
            await asyncio.sleep(0.6)
    except asyncio.CancelledError:
        return


@app.get("/api/events")
async def events(request: Request):
    return StreamingResponse(
        _event_generator(request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# Static frontend (built SPA) with SPA fallback
# ---------------------------------------------------------------------------
if FRONTEND_DIST.is_dir():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)),
                  name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith("api/"):
            return HTMLResponse(status_code=404)
        # resolve and confine to the dist dir — block traversal attempts
        candidate = (FRONTEND_DIST / full_path).resolve()
        dist_root = FRONTEND_DIST.resolve()
        if (full_path and candidate.is_file()
                and candidate.is_relative_to(dist_root)):
            return FileResponse(candidate)
        index = FRONTEND_DIST / "index.html"
        if index.exists():
            return FileResponse(index)
        return HTMLResponse("<h1>Frontend not built. Run: cd frontend && npm run build"
                            "</h1>", status_code=503)
else:

    @app.get("/", include_in_schema=False)
    async def no_ui():
        return HTMLResponse(
            "<h1>YTDub API is running</h1>"
            "<p>Frontend not built yet — run <code>npm run build</code> in "
            "<code>frontend/</code>.</p>")


@app.on_event("startup")
async def startup() -> None:
    get_conn()  # create schema
    # Mark interrupted jobs honestly (recoverable)
    from .db import execute
    execute("UPDATE jobs SET state='error', error='Interrupted by restart',"
            " message='Interrupted by restart' WHERE state IN ('running','queued')"
            " AND type='download'")
    execute("UPDATE jobs SET state='error', error='Interrupted by restart',"
            " message='Interrupted by restart' WHERE state IN ('running')"
            " AND type='dubbing'")
    execute("UPDATE library SET download_status='error' WHERE"
            " download_status IN ('downloading','queued')")
    execute("UPDATE library SET dubbing_status='error' WHERE"
            " dubbing_status IN ('processing','queued')")


def main() -> None:
    import uvicorn
    uvicorn.run("backend.app.main:app", host=HOST, port=PORT,
                reload=False, log_level="info")


if __name__ == "__main__":
    main()
