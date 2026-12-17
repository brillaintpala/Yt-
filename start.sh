#!/usr/bin/env bash
# YTDub Studio — one-command quickstart (Linux/macOS).
# Creates the Python venv, installs backend deps, builds the frontend if
# needed, and starts the server on http://localhost:8765
set -euo pipefail
cd "$(dirname "$0")"

PORT="${YTDUB_PORT:-8765}"
PY="${PYTHON:-python3}"

echo "==> YTDub Studio quickstart"

# ---- backend venv -------------------------------------------------------
if [ ! -d .venv ]; then
  echo "==> Creating virtualenv (.venv)"
  "$PY" -m venv .venv
fi
echo "==> Installing backend requirements"
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r backend/requirements.txt

# ---- frontend -----------------------------------------------------------
if [ ! -f frontend/dist/index.html ]; then
  if command -v npm >/dev/null 2>&1; then
    echo "==> Building frontend (npm)"
    (cd frontend && npm install --silent && npm run build)
  else
    echo "!! npm not found and frontend/dist is missing."
    echo "   Install Node.js or copy a prebuilt frontend/dist, then re-run."
    exit 1
  fi
fi

echo "==> Starting YTDub Studio on http://localhost:${PORT}"
echo "    (offline models can be installed from the Offline Models page)"
cd backend && exec ../.venv/bin/python -m uvicorn app.main:app \
  --host 0.0.0.0 --port "$PORT"
