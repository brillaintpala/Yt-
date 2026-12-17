"""Test isolation: run the suite against a temporary data directory.

`config.py` reads YTDUB_DATA_DIR at import time, so this module sets it
before any `backend.app` import happens (conftest loads first). The
production app.db / settings / media are therefore never touched by tests.
Offline models are large, so `data/models` is symlinked in read-only
instead of copied.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

_TEST_DATA = Path(tempfile.mkdtemp(prefix="ytdub_test_"))
os.environ["YTDUB_DATA_DIR"] = str(_TEST_DATA)

_prod_models = Path(__file__).resolve().parent.parent.parent / "data" / "models"
if _prod_models.is_dir() and not (_TEST_DATA / "models").exists():
    try:
        os.symlink(_prod_models, _TEST_DATA / "models")
    except OSError:  # pragma: no cover — e.g. no symlink permission
        shutil.copytree(_prod_models, _TEST_DATA / "models")


def pytest_sessionfinish(session, exitstatus):  # noqa: D401
    shutil.rmtree(_TEST_DATA, ignore_errors=True)
