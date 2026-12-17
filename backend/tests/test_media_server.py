"""Tests: media server range requests, path traversal, MIME, CORS."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services.media_server import resolve_media_path

client = TestClient(app)


@pytest.fixture(scope="module")
def sample_file(tmp_path_factory):
    from backend.app.config import MEDIA_DIR
    d = MEDIA_DIR / "test_range"
    d.mkdir(parents=True, exist_ok=True)
    path = d / "sample.bin"
    with open(path, "wb") as f:
        f.write(bytes(range(256)) * 4096)  # 1 MiB
    return "test_range/sample.bin", path.stat().st_size


def test_full_download(sample_file):
    rel, size = sample_file
    r = client.get(f"/media/{rel}")
    assert r.status_code == 200
    assert len(r.content) == size
    assert r.headers["accept-ranges"] == "bytes"


def test_range_request(sample_file):
    rel, size = sample_file
    r = client.get(f"/media/{rel}", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206
    assert len(r.content) == 10
    assert r.headers["content-range"] == f"bytes 10-19/{size}"


def test_open_ended_range(sample_file):
    rel, size = sample_file
    r = client.get(f"/media/{rel}", headers={"Range": f"bytes={size-5}-"})
    assert r.status_code == 206
    assert len(r.content) == 5


def test_suffix_range(sample_file):
    rel, size = sample_file
    r = client.get(f"/media/{rel}", headers={"Range": "bytes=-100"})
    assert r.status_code == 206
    assert len(r.content) == 100
    assert r.headers["content-range"] == f"bytes {size-100}-{size-1}/{size}"


def test_unsatisfiable_range(sample_file):
    rel, size = sample_file
    r = client.get(f"/media/{rel}", headers={"Range": f"bytes={size+10}-"})
    assert r.status_code == 416


def test_head_request(sample_file):
    rel, size = sample_file
    r = client.head(f"/media/{rel}", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206
    assert r.headers["content-length"] == "100"
    assert r.headers["content-range"].startswith("bytes 0-99/")


def test_content_type(sample_file):
    rel, _ = sample_file
    # .bin → octet-stream; mp4 handled elsewhere
    r = client.get(f"/media/{rel}")
    assert "content-type" in r.headers


def test_missing_file():
    r = client.get("/media/does/not/exist.mp4")
    assert r.status_code == 404


def test_path_traversal_blocked():
    for p in ["%2e%2e/%2e%2e/etc/passwd", "..%2F..%2Fetc%2Fpasswd"]:
        r = client.get(f"/media/{p}")
        assert r.status_code in (403, 404), p


def test_path_traversal_blocked_raw_scope():
    """httpx normalizes `x/../../../etc/passwd` client-side, so drive the
    ASGI app directly with the literal un-normalized path."""
    import asyncio

    async def call(path: str) -> tuple[int, bytes]:
        status_holder = {}
        body = bytearray()

        got_request = {"done": False}

        async def receive():
            if not got_request["done"]:
                got_request["done"] = True
                return {"type": "http.request", "body": b"", "more_body": False}
            # never signal disconnect — an immediate one cancels the
            # streaming FileResponse body before it is sent
            import asyncio as _a
            await _a.Event().wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
            elif message["type"] == "http.response.body":
                body.extend(message.get("body", b""))

        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "GET", "scheme": "http", "path": path,
            "raw_path": path.encode(), "query_string": b"",
            "root_path": "", "headers": [(b"host", b"t")],
            "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8765),
        }
        from backend.app.main import app
        await app(scope, receive, send)
        return status_holder.get("status", 0), bytes(body)

    # /media/* traversal must be rejected outright
    for p in ["/media/x/../../../etc/passwd",
              "/media/a/b/../../../../etc/passwd"]:
        status, _ = asyncio.run(call(p))
        assert status in (403, 404), (p, status)

    # SPA fallback may answer 200 with index.html, but must never serve
    # file content from outside the dist directory
    for p in ["/../../../etc/passwd",
              "/assets/../../../../../../etc/passwd"]:
        status, body = asyncio.run(call(p))
        assert b"root:" not in body, p
        if status == 200:
            assert b"<!doctype html" in body.lower(), (p, status)


def test_resolver_blocks_escape():
    with pytest.raises(ValueError):
        resolve_media_path("../etc/passwd")
    with pytest.raises(ValueError):
        resolve_media_path("a/../../etc/passwd")
    # absolute is confined to media root
    p = resolve_media_path("/etc/passwd")
    assert "media" in str(p)
