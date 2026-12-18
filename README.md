# YTDub Studio — AI YouTube Video Dubber

A complete, fully functional web app for dubbing YouTube videos with AI:
paste a URL → fetch metadata → download → transcribe → translate → generate
a dubbed voice track → sync & mix → SRT/VTT captions → play original or
dubbed audio side by side → keep everything in an offline media library.

Built as a **React + TypeScript SPA** (Vite) served by a **Python FastAPI
backend** that acts as the secure AI-request proxy and local media companion.

---

## Quick start

```bash
# 1. Backend (Python 3.11+)
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt

# 2. Frontend
cd frontend && npm install && npm run build && cd ..

# 3. Run
cd backend && ../.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8765
```

Open `http://localhost:8765` — the backend serves the built SPA, the REST
API, the SSE job stream, and the range-request media server from one port.

Dev mode: run `npm run dev` in `frontend/` (Vite proxies `/api`, `/media`
and `/events` to `:8765`) alongside the backend.

---

## Architecture

```
frontend/                 React + TS SPA (built to frontend/dist)
  src/api/client.ts       typed API client
  src/stores/appState.ts  settings mirror, SSE job stream, toasts, formatters
  src/components/         custom VideoPlayer (transport, PiP, dual audio,
                          dual captions, styling, keyboard shortcuts)
  src/pages/              Home · Dub · Downloads · Media Library ·
                          Offline Models · Settings
backend/
  app/main.py             FastAPI: routes, SSE /api/events, SPA fallback,
                          security middleware, startup job recovery
  app/routers/api.py      30 REST endpoints
  app/services/
    video_service.py      metadata extraction + URL validation (yt-dlp)
    download_service.py   resumable downloads (yt-dlp + HTTP Range),
                          pause/resume/cancel, speed/ETA, library attach
    transcription_service.py  offline Whisper.cpp / NVIDIA ASR / hybrid
    translation_service.py   offline Argos Translate / NVIDIA chat
    tts_service.py        Piper (offline) / NVIDIA speech synthesis
    audio_service.py      ffmpeg: extract, atempo fit, sidechain duck, mix
    dubbing_service.py    6-stage resumable pipeline w/ per-stage progress
    subtitle_service.py   SRT/VTT parse/write/convert, offsets, dual blocks
    nvidia_api_service.py live /v1/models discovery, capability ranking,
                          exponential backoff + jitter + Retry-After,
                          response cache, usage stats, provider registry
    offline_model_manager.py  model catalog (ASR/TTS/MT), sha256 verify,
                          download/remove, storage/CPU/RAM reporting
    media_server.py       shared range-request handler (206/CORS/416,
                          path-traversal guard)
  app/db.py               SQLite (WAL): library, files, jobs, ai_cache,
                          api_usage, transcripts
  app/config.py           env overrides, defaults, secret key storage
  tests/                  42 tests (see below)
data/                     gitignored runtime: media, models, settings,
                          secrets (chmod 600), app.db
```

### Processing modes

| Mode | Behaviour |
|---|---|
| **Online** | NVIDIA APIs handle transcription, translation, voice. Requires an API key. |
| **Offline** | Everything runs locally (Whisper.cpp, Argos, Piper). No network AI calls — ever. Missing models produce an error naming exactly what to install. |
| **Hybrid** | Offline engines first; NVIDIA only for capabilities unavailable locally. |

### Feature toggles

19 independent, persisted toggles (they survive restarts) grouped as
Understanding / Dubbing / Captions / Downloads & playback / Offline.
Captions and dubbing are fully independent: turning captions off never
disables dubbing, and vice versa.

---

## NVIDIA API integration

- Key stored **server-side only** (`data/secrets.json`, chmod 600); the
  browser only ever sees a masked form (`nvapi-…A1B2`). Never committed.
- Model discovery from `GET https://integrate.api.nvidia.com/v1/models` —
  **no hardcoded model IDs**; `auto` picks the best-ranked model for each
  capability (asr / tts / chat) at call time.
- Exponential backoff with jitter, honours `Retry-After`, counts rate
  limits in `api_usage`.
- SHA-256 response cache for repeated transcriptions/translations.
- Fallback provider interface: `auto | nvidia | offline` per capability.
- NVIDIA models are **not assumed free** — quota/rate-limit errors are
  surfaced honestly in Settings → NVIDIA API stats.

## Offline pipeline

All models are explicit downloads (Offline Models page) — the app never
silently fetches anything:

- **ASR** — Whisper.cpp (`pywhispercpp`) ggml models
- **MT** — Argos Translate language pairs
- **TTS** — Piper neural voices (CLI)
- **FFmpeg** — bundled via `imageio-ffmpeg`

The model manager shows download progress, size on disk, checksum
verification, and removal, plus live disk / CPU / RAM usage.

## Media server

`GET|HEAD /media/{path}` — RFC 7233 range requests (206), `416` on
unsatisfiable ranges, correct MIME types, CORS, `Accept-Ranges`, and a
resolved-path containment check that blocks traversal (`403`).

## Custom video player

- Play/pause, ±10 s seek, scrubber, volume/mute, speed 0.5–2×
- Fullscreen and Picture-in-Picture
- **Dual audio tracks**: original ↔ dubbed with one click (`D`)
- **Captions**: original / translated / dual / off (`C`, `T`), styled by
  font, size, colour, background opacity, position, max width and a
  ±3 s timing offset — all live-adjustable
- **Keyboard**: `Space/K` `←/→` `↑/↓` `F` `P` `M` `C` `T` `D` `,/.` `0-9`
- Resume playback position per video

## Downloads

Resumable (HTTP Range + `.part` continuation), with live progress, speed
and ETA over SSE. Pause / resume / cancel any job; partial files are kept
so interrupted transfers continue where they stopped.

---

## Tests

```bash
.venv/bin/python -m pytest backend/tests/ -q
# 42 passed
```

Covers: settings persistence, SRT/VTT round-trips, media server range/
traversal/MIME, download resume + pause/cancel, offline translation, and
the full offline pipeline (extract → transcribe → translate → TTS →
sync → subtitles) on a generated speech video.

## Android app

`android/` builds **`build/ytdub-studio.apk`** — a thin WebView client that
renders this same UI on a phone, talking to the running backend over your
local network (default `http://10.0.2.2:8765/` for the emulator; tap
**Server** to enter a LAN address on a physical device). The shell is real
Android code: cleartext HTTP, no-gesture media playback, back-button
history, load-progress bar, keep-screen-on for video, Downloads exports via
MediaStore (storage permission only on Android 7–9), and a persistent
server address that reopens automatically when the backend is unreachable.

The Python pipeline itself stays on the host — Whisper/Piper/Argos/FFmpeg
cannot run on Android — so the phone needs the same Wi-Fi as the computer.
Full build docs and toolchain provenance: `android/README.md`
(`./build.sh` → aapt2 + ecj + d8 + openssl v1 signing, verified on every
build by digest checks, `openssl cms -verify`, `aapt2 dump badging` and
androguard).

## Security notes

- API keys never reach the frontend bundle or the repository.
- Voice cloning features require appropriate permission/consent — this
  app does not implement unauthorized voice cloning.
- YouTube access uses yt-dlp's supported extraction only: no DRM or
  access-control bypass. Respect YouTube's Terms of Service.
- Offline mode performs zero outbound AI requests.
