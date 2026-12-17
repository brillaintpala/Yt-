"""Tests: URL validation, sanitization, direct-download resume logic."""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.app.services.download_service import sanitize_filename
from backend.app.services.video_service import (VideoValidationError,
                                                is_youtube_url, validate_url)


# --------------------------------------------------------------- validation
def test_valid_youtube_urls():
    for u in ["https://www.youtube.com/watch?v=dQw4w9WgXcQ",
              "https://youtu.be/dQw4w9WgXcQ",
              "youtube.com/watch?v=dQw4w9WgXcQ",
              "https://m.youtube.com/watch?v=abc"]:
        assert validate_url(u).startswith("http")
        assert is_youtube_url(validate_url(u))


def test_bare_video_id():
    u = validate_url("dQw4w9WgXcQ")
    assert "watch?v=dQw4w9WgXcQ" in u


def test_invalid_urls():
    for bad in ["", "   ", "ftp://example.com/x", "javascript:alert(1)",
                "not a url at all", "http://", "a" * 3000]:
        with pytest.raises(VideoValidationError):
            validate_url(bad)


def test_direct_media_url_allowed():
    u = validate_url("http://localhost:8000/video.mp4")
    assert u.endswith(".mp4")


# ------------------------------------------------------------- sanitization
def test_sanitize_strips_traversal():
    assert ".." not in sanitize_filename("../../etc/passwd")
    assert "/" not in sanitize_filename("a/b/c.mp4")
    assert "\\" not in sanitize_filename("a\\b\\c.mp4")


def test_sanitize_empty_fallback():
    assert sanitize_filename("") == "download"
    assert sanitize_filename("...") == "download"
    assert sanitize_filename(None) == "download"


def test_sanitize_keeps_normal_names():
    assert sanitize_filename("My Video (1).mp4") == "My Video (1).mp4"


# ----------------------------------------------------- resumable http xfer
class _Handler(BaseHTTPRequestHandler):
    """Range-capable test file server."""
    payload = b"0123456789abcdef" * 65536  # 1 MiB

    def log_message(self, *a):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        data = self.payload
        if rng and rng.startswith("bytes="):
            spec = rng[6:]
            s, _, e = spec.partition("-")
            start = int(s) if s else 0
            end = int(e) if e else len(data) - 1
            end = min(end, len(data) - 1)
            body = data[start:end + 1]
            self.send_response(206)
            self.send_header("Content-Range",
                             f"bytes {start}-{end}/{len(data)}")
        else:
            body = data
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", "video/mp4")
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def file_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/test.mp4"
    srv.shutdown()


def test_direct_download_with_resume(file_server, tmp_path):
    """Partial .part file resumes via Range instead of restarting."""
    from backend.app.services.download_service import _direct_download
    dest = tmp_path / "out"
    dest.mkdir()
    # pre-seed a partial file (simulate interruption after 100KB)
    part = dest / "test.mp4.part"
    part.write_bytes(_Handler.payload[:100 * 1024])

    job = "testjob1"
    from backend.app.db import execute
    execute("INSERT OR REPLACE INTO jobs(id, type, state, created_at,"
            " updated_at) VALUES (?,?,?,?,?)",
            (job, "download", "running", time.time(), time.time()))
    from backend.app.services.download_service import control_flags
    control_flags(job)

    path = _direct_download(job, file_server, dest, "test.mp4")
    assert path.exists()
    assert path.stat().st_size == len(_Handler.payload)
    # full content correct
    assert path.read_bytes() == _Handler.payload


def test_cancel_mid_download(file_server, tmp_path):
    from backend.app.db import execute
    from backend.app.services.download_service import (control_flags,
                                                       _direct_download)
    dest = tmp_path / "out2"
    dest.mkdir()
    job = "testjob2"
    execute("INSERT OR REPLACE INTO jobs(id, type, state, created_at,"
            " updated_at) VALUES (?,?,?,?,?)",
            (job, "download", "running", time.time(), time.time()))
    pause, cancel = control_flags(job)
    cancel.set()  # canceled before start
    from backend.app.services.download_service import DownloadError
    with pytest.raises(DownloadError):
        _direct_download(job, file_server, dest, "test.mp4")
