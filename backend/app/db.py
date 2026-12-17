"""SQLite persistence: media library, jobs, AI caches, API usage stats."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .config import DB_PATH

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS library (
    id TEXT PRIMARY KEY,
    source_url TEXT,
    video_id TEXT,
    title TEXT,
    duration REAL,
    thumbnail_path TEXT,
    video_path TEXT,
    source_language TEXT,
    target_language TEXT,
    download_status TEXT DEFAULT 'none',   -- none|queued|downloading|paused|done|error
    dubbing_status TEXT DEFAULT 'none',    -- none|queued|processing|done|error
    offline_available INTEGER DEFAULT 0,
    created_at REAL,
    updated_at REAL,
    meta_json TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    library_id TEXT NOT NULL,
    kind TEXT NOT NULL,       -- video|original_audio|dubbed_audio|transcript_src|
                              -- transcript_dst|subtitle_src|subtitle_dst|thumbnail
    path TEXT NOT NULL,
    size INTEGER DEFAULT 0,
    created_at REAL,
    FOREIGN KEY (library_id) REFERENCES library(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_files_library ON files(library_id);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,       -- download|dubbing|model_download
    library_id TEXT,
    state TEXT DEFAULT 'queued', -- queued|running|paused|done|error|canceled
    progress REAL DEFAULT 0,  -- 0..1
    message TEXT DEFAULT '',
    speed REAL DEFAULT 0,     -- bytes/s (downloads)
    eta REAL DEFAULT 0,       -- seconds
    total_bytes INTEGER DEFAULT 0,
    downloaded_bytes INTEGER DEFAULT 0,
    error TEXT,
    payload_json TEXT DEFAULT '{}',
    created_at REAL,
    updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_jobs_state ON jobs(state);

CREATE TABLE IF NOT EXISTS ai_cache (
    cache_key TEXT PRIMARY KEY,   -- sha256(provider|model|task|input)
    provider TEXT,
    model TEXT,
    task TEXT,                    -- transcription|translation|tts
    value_json TEXT,
    created_at REAL
);

CREATE TABLE IF NOT EXISTS api_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT,
    model TEXT,
    task TEXT,
    latency_ms INTEGER,
    status TEXT,                  -- ok|error|rate_limited|cache_hit
    error TEXT,
    created_at REAL
);

CREATE TABLE IF NOT EXISTS transcripts (
    library_id TEXT NOT NULL,
    kind TEXT NOT NULL,           -- original|translated
    segments_json TEXT NOT NULL,  -- [{start,end,text,speaker?}]
    updated_at REAL,
    PRIMARY KEY (library_id, kind)
);
"""


def get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA foreign_keys=ON")
        _conn.executescript(SCHEMA)
        _conn.commit()
    return _conn


def query(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    with _lock:
        return get_conn().execute(sql, params).fetchall()


def execute(sql: str, params: tuple = ()) -> sqlite3.Cursor:
    with _lock:
        cur = get_conn().execute(sql, params)
        get_conn().commit()
        return cur


def one(sql: str, params: tuple = ()) -> sqlite3.Row | None:
    rows = query(sql, params)
    return rows[0] if rows else None


# ---------------------------------------------------------------------------
# Cache helpers
# ---------------------------------------------------------------------------
def cache_get(cache_key: str) -> Any | None:
    row = one("SELECT value_json FROM ai_cache WHERE cache_key=?", (cache_key,))
    if not row:
        return None
    try:
        return json.loads(row["value_json"])
    except json.JSONDecodeError:
        return None


def cache_put(cache_key: str, provider: str, model: str, task: str, value: Any) -> None:
    execute(
        "INSERT OR REPLACE INTO ai_cache(cache_key, provider, model, task, value_json, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (cache_key, provider, model, task, json.dumps(value, ensure_ascii=False), time.time()),
    )


def log_api_usage(provider: str, model: str, task: str, latency_ms: int,
                  status: str, error: str | None = None) -> None:
    execute(
        "INSERT INTO api_usage(provider, model, task, latency_ms, status, error, created_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (provider, model, task, latency_ms, status, error, time.time()),
    )
