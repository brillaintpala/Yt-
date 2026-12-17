"""Translation service: NVIDIA chat models (online) or Argos Translate (offline).

Preserves sentence segmentation (one call per segment, batched), caches
results, and reports missing offline models explicitly.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Callable

from ..config import load_settings
from ..db import cache_get, cache_put
from .nvidia_api_service import NvidiaApiService, NvidiaError

nvidia = NvidiaApiService()

ProgressFn = Callable[[float, str], None]


class TranslationError(RuntimeError):
    pass


def _cache_key(task: str, provider: str, model: str, payload: str) -> str:
    return hashlib.sha256(
        f"{task}|{provider}|{model}|{payload}".encode()).hexdigest()


# ---------------------------------------------------------------------------
# Offline Argos engine (loaded lazily, patched for fully-offline operation)
# ---------------------------------------------------------------------------
_argos_ready = False


def _prepare_argos() -> None:
    """Configure Argos for fully offline sentence splitting (no downloads)."""
    global _argos_ready
    if _argos_ready:
        return
    import re as _re
    import argostranslate.sbd as sbd
    import argostranslate.translate as tr

    class OfflineSentencizer(sbd.ISentenceBoundaryDetectionModel):
        def __init__(self, pkg):
            self.pkg = pkg

        def split_sentences(self, text: str) -> list[str]:
            parts = _re.split(r"(?<=[.!?。！？])\s+(?=[A-Z\"'“(\[])",
                              (text or "").strip())
            return [p for p in (x.strip() for x in parts) if p]

        def __str__(self) -> str:
            return "OfflineRegexSentencizer"

    # Patch every SBD backend so no stanza/spacy/minisbd download is attempted
    tr.StanzaSentencizer = OfflineSentencizer
    sbd.StanzaSentencizer = OfflineSentencizer
    tr.MiniSBDSentencizer = OfflineSentencizer
    sbd.MiniSBDSentencizer = OfflineSentencizer
    tr.SpacySentencizerSmall = OfflineSentencizer
    sbd.SpacySentencizerSmall = OfflineSentencizer
    _argos_ready = True


def argos_available() -> bool:
    try:
        import argostranslate.package  # noqa: F401
        return True
    except ImportError:
        return False


def argos_installed_pairs() -> list[dict]:
    if not argos_available():
        return []
    import argostranslate.package as pkg
    out = []
    for p in pkg.get_installed_packages():
        if p.type == "translate":
            out.append({"from": p.from_code, "to": p.to_code,
                        "name": f"{p.from_name} → {p.to_name}"})
    return out


def install_argos_model(path: str | Path) -> None:
    import argostranslate.package as pkg
    pkg.install_from_path(str(path))


def translate_segments(segments: list[dict], source_lang: str,
                       target_lang: str, *, provider: str = "auto",
                       model: str = "auto",
                       progress: ProgressFn | None = None) -> list[dict]:
    """Translate segment texts in place-preserving order; returns new list."""
    if not segments:
        return []
    if source_lang == target_lang:
        return [dict(s) for s in segments]

    settings = load_settings()
    mode = "offline" if settings.get("offline_processing") else settings.get(
        "processing_mode", "hybrid")
    provider = provider or "auto"
    if provider == "auto":
        provider = {"online": "nvidia", "offline": "offline"}.get(mode, "hybrid")

    texts = [s.get("text", "") for s in segments]
    payload = json.dumps({"s": texts, "sl": source_lang, "tl": target_lang},
                         ensure_ascii=False, sort_keys=True)

    if provider in ("nvidia", "hybrid"):
        try:
            translated = _translate_nvidia(texts, source_lang, target_lang,
                                           model, payload, progress)
            return _merge(segments, translated)
        except NvidiaError as e:
            if provider == "nvidia":
                raise TranslationError(str(e)) from e
            if progress:
                progress(0.1, f"NVIDIA unavailable ({e}); trying offline…")

    if provider in ("offline", "hybrid"):
        translated = _translate_offline(texts, source_lang, target_lang,
                                        payload, progress)
        return _merge(segments, translated)

    raise TranslationError(f"Unknown translation provider: {provider}")


def _merge(segments: list[dict], translated: list[str]) -> list[dict]:
    out = []
    for s, t in zip(segments, translated + [""] * len(segments)):
        d = dict(s)
        d["source_text"] = s.get("text", "")
        d["text"] = t or s.get("text", "")
        out.append(d)
    return out


def _translate_nvidia(texts: list[str], src: str, tgt: str, model_cfg: str,
                      payload: str, progress: ProgressFn | None) -> list[str]:
    model = nvidia.resolve_model("chat", model_cfg or "auto")
    ck = _cache_key("translation", "nvidia", model, payload)
    hit = cache_get(ck)
    if hit is not None:
        if progress:
            progress(1.0, "Cached translation")
        return hit
    if progress:
        progress(0.2, f"Translating with {model}…")
    out = nvidia.translate(texts, model, src, tgt)
    cache_put(ck, "nvidia", model, "translation", out)
    if progress:
        progress(1.0, "Translation complete")
    return out


def _translate_offline(texts: list[str], src: str, tgt: str, payload: str,
                       progress: ProgressFn | None) -> list[str]:
    if not argos_available():
        raise TranslationError(
            "Argos Translate is not installed (pip install argostranslate).")
    _prepare_argos()

    ck = _cache_key("translation", "offline", f"{src}_{tgt}", payload)
    hit = cache_get(ck)
    if hit is not None:
        if progress:
            progress(1.0, "Cached translation")
        return hit

    import argostranslate.translate as tr
    # ensure packages are loaded
    tr.get_installed_languages()
    pairs = argos_installed_pairs()
    if not any(p["from"] == src and p["to"] == tgt for p in pairs):
        raise TranslationError(
            f"Offline translation model {src}→{tgt} is not installed. "
            f"Download it from Settings → Offline Models (Argos {src}→{tgt}, "
            f"~85 MB), or switch to online mode. "
            f"Installed pairs: {[p['name'] for p in pairs] or 'none'}")

    langs = tr.get_installed_languages()
    from_lang = next((l for l in langs if l.code == src), None)
    to_lang = next((l for l in langs if l.code == tgt), None)
    if from_lang is None or to_lang is None:
        raise TranslationError(f"Languages {src}/{tgt} not available offline")
    translator = from_lang.get_translation(to_lang)
    if translator is None:
        raise TranslationError(f"No offline translator for {src}→{tgt}")

    out: list[str] = []
    total = len(texts)
    for i, t in enumerate(texts):
        if not t.strip():
            out.append("")
            continue
        try:
            out.append(translator.translate(t))
        except Exception as e:  # noqa: BLE001 — surface honestly per segment
            out.append(t)
            if progress:
                progress(i / total, f"Segment {i+1} fell back to source text: {e}")
        if progress and total:
            progress((i + 1) / total, f"Translated {i+1}/{total}")
    cache_put(ck, "offline", f"{src}_{tgt}", "translation", out)
    if progress:
        progress(1.0, "Translation complete")
    return out


def translate_text(text: str, source_lang: str, target_lang: str,
                   provider: str = "auto", model: str = "auto") -> str:
    segs = [{"start": 0, "end": 0, "text": text}]
    out = translate_segments(segs, source_lang, target_lang,
                             provider=provider, model=model)
    return out[0]["text"] if out else text
