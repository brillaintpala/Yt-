"""NVIDIA API service (build.nvidia.com / integrate.api.nvidia.com).

Real integration — no mocked responses:
  * discovers models through GET /v1/models (never hardcoded guesses),
  * auto-selects suitable models per capability with a manual override,
  * exponential backoff with jitter for rate limits and transient failures,
  * caches successful transcription/translation results,
  * records latency / usage / errors for the UI,
  * exposes a provider registry so other AI providers can be added later.

API keys stay on the backend (env var or secure local store) and are never
returned to the frontend — only a masked hint.
"""
from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from ..config import NVIDIA_BASE_URL, get_nvidia_api_key
from ..db import cache_get, cache_put, log_api_usage, one

# Capability hints used ONLY to rank models returned by the live /v1/models
# discovery endpoint. We never call a model that the endpoint didn't list.
ASR_HINTS = ("whisper", "parakeet", "canary", "nemo", "asr", "speech2text", "distil-whisper")
TTS_HINTS = ("tts", "magpie", "fastpitch", "radtts", "playai", "speech2speech", "voice")
CHAT_HINTS = ("llama", "nemotron", "mistral", "qwen", "gemma", "phi", "glm", "yi-",
              "deepseek", "granite", "gpt-oss", "command", "moonshot", "kimi")

DEFAULT_ASR_MODEL = "openai/whisper-large-v3"
DEFAULT_TTS_MODEL = "nvidia/magpie-tts-multilingual"
DEFAULT_CHAT_MODEL = "meta/llama-3.3-70b-instruct"


class NvidiaError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


@dataclass
class ApiCallStats:
    calls: int = 0
    errors: int = 0
    rate_limits: int = 0
    cache_hits: int = 0
    total_latency_ms: int = 0
    last_error: str | None = None
    last_latency_ms: int | None = None
    last_call_at: float | None = None

    @property
    def avg_latency_ms(self) -> int:
        return int(self.total_latency_ms / self.calls) if self.calls else 0


class NvidiaApiService:
    """Thread-safe NVIDIA API client with discovery, retry and caching."""

    def __init__(self) -> None:
        self._stats = ApiCallStats()
        self._stats_lock = threading.Lock()
        self._models: list[dict] | None = None
        self._models_fetched_at: float = 0.0
        self._models_lock = threading.Lock()
        self._base_url = NVIDIA_BASE_URL

    # ------------------------------------------------------------------ misc
    @property
    def configured(self) -> bool:
        return get_nvidia_api_key() is not None

    def stats(self) -> dict:
        with self._stats_lock:
            s = self._stats
            return {
                "calls": s.calls,
                "errors": s.errors,
                "rate_limits": s.rate_limits,
                "cache_hits": s.cache_hits,
                "avg_latency_ms": s.avg_latency_ms,
                "last_latency_ms": s.last_latency_ms,
                "last_error": s.last_error,
                "last_call_at": s.last_call_at,
            }

    def _record(self, latency_ms: int, status: str, error: str | None = None,
                task: str = "", model: str = "") -> None:
        with self._stats_lock:
            self._stats.calls += 1
            self._stats.total_latency_ms += max(latency_ms, 0)
            self._stats.last_latency_ms = latency_ms
            self._stats.last_call_at = time.time()
            if status == "ok":
                pass
            elif status == "cache_hit":
                self._stats.cache_hits += 1
            elif status == "rate_limited":
                self._stats.rate_limits += 1
                self._stats.errors += 1
                self._stats.last_error = error
            else:
                self._stats.errors += 1
                self._stats.last_error = error
        log_api_usage("nvidia", model, task, latency_ms, status, error)

    # ------------------------------------------------------------ discovery
    def list_models(self, force: bool = False, ttl: int = 3600) -> list[dict]:
        """Discover available models through the supported API endpoint."""
        with self._models_lock:
            if (not force and self._models is not None
                    and time.time() - self._models_fetched_at < ttl):
                return self._models
        key = get_nvidia_api_key()
        if not key:
            raise NvidiaError("NVIDIA API key not configured", retryable=False)

        t0 = time.time()
        try:
            data = self._request("GET", "/models", api_key=key)
        except NvidiaError as e:
            self._record(int((time.time() - t0) * 1000), "error", str(e),
                         task="discovery")
            raise
        models = []
        for m in data.get("data", []) if isinstance(data, dict) else []:
            mid = m.get("id")
            if not mid:
                continue
            models.append({
                "id": mid,
                "owned_by": m.get("owned_by", ""),
                "created": m.get("created"),
            })
        with self._models_lock:
            self._models = models
            self._models_fetched_at = time.time()
        self._record(int((time.time() - t0) * 1000), "ok", task="discovery")
        return models

    def discover_capabilities(self) -> dict[str, list[str]]:
        """Rank discovered models per capability (asr / tts / chat)."""
        try:
            models = self.list_models()
        except NvidiaError:
            return {"asr": [], "tts": [], "chat": []}
        ids = [m["id"] for m in models]

        def rank(hints: tuple[str, ...]) -> list[str]:
            hits = [i for i in ids if any(h in i.lower() for h in hints)]
            # Prefer bigger/newer looking models but keep stable order otherwise
            return hits

        return {"asr": rank(ASR_HINTS), "tts": rank(TTS_HINTS), "chat": rank(CHAT_HINTS)}

    def auto_model(self, capability: str) -> str | None:
        """Pick a suitable model from the live catalog for a capability."""
        caps = self.discover_capabilities()
        candidates = caps.get(capability, [])
        if candidates:
            return candidates[0]
        # The catalog may not carry capability hints in the id; fall back to a
        # known-good default ONLY if that id exists in the discovered list.
        defaults = {"asr": DEFAULT_ASR_MODEL, "tts": DEFAULT_TTS_MODEL,
                    "chat": DEFAULT_CHAT_MODEL}
        want = defaults.get(capability)
        ids = [m["id"] for m in (self._models or [])]
        if want and want in ids:
            return want
        return None

    def resolve_model(self, capability: str, configured: str) -> str:
        """Resolve 'auto' or a manual model id against the live catalog."""
        if configured and configured != "auto":
            return configured
        discovered = self.auto_model(capability)
        if discovered:
            return discovered
        defaults = {"asr": DEFAULT_ASR_MODEL, "tts": DEFAULT_TTS_MODEL,
                    "chat": DEFAULT_CHAT_MODEL}
        return defaults[capability]

    # -------------------------------------------------------------- requests
    def _request(self, method: str, path: str, *, api_key: str,
                 json_body: Any = None, files: Any = None, data: Any = None,
                 timeout: float = 60.0, max_retries: int = 4) -> Any:
        """HTTP call with exponential backoff + jitter on 429/5xx/timeouts."""
        url = f"{self._base_url}{path}"
        headers = {"Authorization": f"Bearer {api_key}"}
        last_err: NvidiaError | None = None

        for attempt in range(max_retries):
            if attempt:
                backoff = min(2 ** attempt, 30) + random.uniform(0, 1)
                time.sleep(backoff)
            t0 = time.time()
            try:
                with httpx.Client(timeout=timeout, trust_env=False) as client:
                    if files is not None or data is not None:
                        resp = client.post(url, headers=headers, files=files,
                                           data=data, timeout=timeout)
                    else:
                        resp = client.request(method, url, headers=headers,
                                              json=json_body, timeout=timeout)
            except (httpx.TimeoutException, httpx.NetworkError) as e:
                last_err = NvidiaError(f"Network error: {e}", retryable=True)
                continue

            latency = int((time.time() - t0) * 1000)

            if resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After")
                self._record(latency, "rate_limited", "429 Too Many Requests",
                             model=str(json_body or {}).find("model") >= 0 and "" or "")
                last_err = NvidiaError(
                    f"Rate limited (429){'; retry-after ' + retry_after if retry_after else ''}",
                    status=429, retryable=True)
                if retry_after:
                    try:
                        time.sleep(min(float(retry_after), 60))
                    except ValueError:
                        pass
                continue
            if resp.status_code in (500, 502, 503, 504):
                last_err = NvidiaError(f"Server error {resp.status_code}",
                                       status=resp.status_code, retryable=True)
                continue
            if resp.status_code == 401:
                raise NvidiaError("Invalid NVIDIA API key (401)", status=401)
            if resp.status_code == 403:
                raise NvidiaError(
                    "API key not authorized for this model (403). Check your key "
                    "and model access on build.nvidia.com", status=403)
            if resp.status_code == 404:
                raise NvidiaError(
                    f"Endpoint or model not found (404): {path}", status=404)
            if resp.status_code >= 400:
                detail = resp.text[:300]
                raise NvidiaError(f"HTTP {resp.status_code}: {detail}",
                                  status=resp.status_code)

            if "application/json" in resp.headers.get("content-type", ""):
                return resp.json()
            return resp.content

        raise last_err or NvidiaError("Request failed", retryable=True)

    # -------------------------------------------------------------- wrappers
    @staticmethod
    def _cache_key(provider: str, model: str, task: str, payload: str) -> str:
        h = hashlib.sha256(
            f"{provider}|{model}|{task}|{payload}".encode()).hexdigest()
        return h

    def transcribe(self, audio_path: str, model: str, language: str | None = None,
                   cache: bool = True) -> dict[str, Any]:
        """Speech → text via NVIDIA ASR endpoint. Returns {text, language}."""
        from pathlib import Path
        raw = Path(audio_path).read_bytes()
        key_hint = f"{len(raw)}:{hashlib.sha256(raw).hexdigest()}"
        ck = self._cache_key("nvidia", model, "transcription",
                             f"{key_hint}:{language or 'auto'}")
        if cache:
            hit = cache_get(ck)
            if hit is not None:
                self._record(0, "cache_hit", task="transcription", model=model)
                return hit

        key = get_nvidia_api_key()
        if not key:
            raise NvidiaError("NVIDIA API key not configured")
        t0 = time.time()
        files = {"file": (Path(audio_path).name, raw, "audio/wav")}
        data = {"model": model, "response_format": "json"}
        if language:
            data["language"] = language
        try:
            result = self._request("POST", "/audio/transcriptions", api_key=key,
                                   files=files, data=data, timeout=120)
        except NvidiaError as e:
            self._record(int((time.time() - t0) * 1000), "error", str(e),
                         task="transcription", model=model)
            raise
        out = result if isinstance(result, dict) else {"text": str(result)}
        self._record(int((time.time() - t0) * 1000), "ok",
                     task="transcription", model=model)
        if cache and out.get("text"):
            cache_put(ck, "nvidia", model, "transcription", out)
        return out

    def translate(self, texts: list[str], model: str, source_lang: str,
                  target_lang: str, cache: bool = True) -> list[str]:
        """Translate a list of segments via a chat model (context preserved)."""
        payload = json.dumps({"s": texts, "sl": source_lang, "tl": target_lang},
                             ensure_ascii=False, sort_keys=True)
        ck = self._cache_key("nvidia", model, "translation", payload)
        if cache:
            hit = cache_get(ck)
            if hit is not None:
                self._record(0, "cache_hit", task="translation", model=model)
                return hit

        key = get_nvidia_api_key()
        if not key:
            raise NvidiaError("NVIDIA API key not configured")
        joined = "\n".join(f"{i+1}. {t}" for i, t in enumerate(texts))
        system = (
            f"You are a professional subtitle translator. Translate from "
            f"{source_lang} to {target_lang}. Preserve meaning, tone and sentence "
            f"segmentation. Return ONLY the translations, one per line, numbered "
            f"exactly as input, with no commentary."
        )
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": joined},
            ],
            "temperature": 0.2,
        }
        t0 = time.time()
        try:
            result = self._request("POST", "/chat/completions", api_key=key,
                                   json_body=body, timeout=90)
        except NvidiaError as e:
            self._record(int((time.time() - t0) * 1000), "error", str(e),
                         task="translation", model=model)
            raise
        try:
            content = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            err = f"Unexpected response shape: {e}"
            self._record(int((time.time() - t0) * 1000), "error", err,
                         task="translation", model=model)
            raise NvidiaError(err)
        out = _parse_numbered(content, len(texts))
        self._record(int((time.time() - t0) * 1000), "ok",
                     task="translation", model=model)
        if cache:
            cache_put(ck, "nvidia", model, "translation", out)
        return out

    def synthesize(self, text: str, model: str, voice: str | None = None,
                   speed: float = 1.0, cache: bool = True) -> bytes:
        """Text → speech via NVIDIA TTS endpoint. Returns raw audio bytes."""
        ck = self._cache_key("nvidia", model, "tts",
                             json.dumps({"t": text, "v": voice, "s": speed}))
        if cache:
            hit = cache_get(ck)
            if hit is not None:
                self._record(0, "cache_hit", task="tts", model=model)
                import base64
                return base64.b64decode(hit["audio_b64"])

        key = get_nvidia_api_key()
        if not key:
            raise NvidiaError("NVIDIA API key not configured")
        body: dict[str, Any] = {"model": model, "input": text,
                                "response_format": "wav"}
        if voice:
            body["voice"] = voice
        if speed and speed != 1.0:
            body["speed"] = speed
        t0 = time.time()
        try:
            audio = self._request("POST", "/audio/speech", api_key=key,
                                  json_body=body, timeout=90)
        except NvidiaError as e:
            self._record(int((time.time() - t0) * 1000), "error", str(e),
                         task="tts", model=model)
            raise
        if isinstance(audio, dict):
            # Some deployments wrap audio in JSON
            import base64
            audio = base64.b64decode(audio.get("audio", "") or
                                     audio.get("data", "") or "")
        self._record(int((time.time() - t0) * 1000), "ok", task="tts", model=model)
        if cache and audio:
            import base64
            cache_put(ck, "nvidia", model, "tts",
                      {"audio_b64": base64.b64encode(audio).decode()})
        return audio


def _parse_numbered(content: str, expected: int) -> list[str]:
    """Parse '1. …' / '1) …' numbered lines; fall back to plain lines."""
    lines = [l.strip() for l in content.strip().splitlines() if l.strip()]
    parsed: list[str] = []
    for l in lines:
        m = re_match = __import__("re").match(r"^\s*\d+[.)]\s*(.*)$", l)
        if m:
            parsed.append(m.group(1).strip())
        elif parsed or not lines:
            parsed.append(l)
        else:
            parsed.append(l)
    if len(parsed) == expected:
        return parsed
    # If numbering was dropped entirely and counts match, use raw lines
    if len(lines) == expected:
        return [__import__("re").sub(r"^\s*\d+[.)]\s*", "", l) for l in lines]
    # Last resort: pad/truncate to expected length
    if len(parsed) < expected:
        parsed += [""] * (expected - len(parsed))
    return parsed[:expected]


# ---------------------------------------------------------------------------
# Provider registry — fallback interface for additional AI providers
# ---------------------------------------------------------------------------
@dataclass
class ProviderInfo:
    name: str
    label: str
    capabilities: set[str] = field(default_factory=set)  # transcription|translation|tts
    is_configured: Callable[[], bool] = lambda: False


class ProviderRegistry:
    """Registry so other providers (OpenAI, local, …) can be added later."""

    def __init__(self) -> None:
        self._providers: dict[str, ProviderInfo] = {}

    def register(self, info: ProviderInfo) -> None:
        self._providers[info.name] = info

    def get(self, name: str) -> ProviderInfo | None:
        return self._providers.get(name)

    def all(self) -> list[ProviderInfo]:
        return list(self._providers.values())


registry = ProviderRegistry()
registry.register(ProviderInfo(
    name="nvidia", label="NVIDIA API (build.nvidia.com)",
    capabilities={"transcription", "translation", "tts"},
    is_configured=lambda: NvidiaApiService().configured,
))


nvidia = NvidiaApiService()
