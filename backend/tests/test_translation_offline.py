"""Tests: offline translation (Argos) — real model, real output."""
from __future__ import annotations

import pytest

from backend.app.services import translation_service as ts


pytestmark = pytest.mark.skipif(
    not ts.argos_available(), reason="argostranslate not installed")


def _has_pair(src="en", tgt="es") -> bool:
    return any(p["from"] == src and p["to"] == tgt
               for p in ts.argos_installed_pairs())


@pytest.mark.skipif(not _has_pair(), reason="en→es argos model not installed")
def test_offline_translate_segments():
    segs = [
        {"start": 0.0, "end": 2.0, "text": "Hello, how are you today?"},
        {"start": 2.5, "end": 5.0, "text": "The weather is beautiful this morning."},
        {"start": 5.5, "end": 8.0, "text": "Please subscribe to the channel."},
    ]
    out = ts.translate_segments(segs, "en", "es", provider="offline")
    assert len(out) == 3
    # translation must actually differ from source (real MT, not passthrough)
    assert out[0]["text"] != "Hello, how are you today?"
    assert out[0]["source_text"] == "Hello, how are you today?"
    # timestamps preserved
    assert out[1]["start"] == 2.5
    # non-empty Spanish output
    assert len(out[0]["text"]) > 3


@pytest.mark.skipif(not _has_pair(), reason="en→es argos model not installed")
def test_identity_pair_short_circuits():
    segs = [{"start": 0, "end": 1, "text": "Same language"}]
    out = ts.translate_segments(segs, "en", "en", provider="offline")
    assert out[0]["text"] == "Same language"


@pytest.mark.skipif(not _has_pair(), reason="en→es argos model not installed")
def test_empty_segments():
    out = ts.translate_segments([], "en", "es", provider="offline")
    assert out == []


@pytest.mark.skipif(not _has_pair(), reason="en→es argos model not installed")
def test_missing_pair_reports_model():
    with pytest.raises(ts.TranslationError) as ei:
        ts.translate_segments([{"start": 0, "end": 1, "text": "hi"}],
                              "en", "ja", provider="offline")
    msg = str(ei.value)
    assert "not installed" in msg          # names the missing model
    assert "Settings → Offline Models" in msg  # offers download path
