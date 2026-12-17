"""Tests: settings persistence, feature toggles independence, secrets."""
from __future__ import annotations

import json

from backend.app import config


def test_defaults_loaded():
    s = config.load_settings()
    assert s["auto_transcription"] is True
    assert s["processing_mode"] == "hybrid"


def test_save_and_reload(tmp_path, monkeypatch):
    p = tmp_path / "settings.json"
    monkeypatch.setattr(config, "SETTINGS_PATH", p)
    config.save_settings({"auto_transcription": False,
                          "dual_captions": True,
                          "playback_speed": 1.5})
    s = config.load_settings()
    assert s["auto_transcription"] is False
    assert s["dual_captions"] is True
    assert s["playback_speed"] == 1.5
    # untouched keys keep defaults
    assert s["auto_translation"] is True


def test_unknown_keys_ignored(tmp_path, monkeypatch):
    p = tmp_path / "settings.json"
    monkeypatch.setattr(config, "SETTINGS_PATH", p)
    config.save_settings({"bogus_key": 123})
    s = config.load_settings()
    assert "bogus_key" not in s


def test_toggles_are_independent(tmp_path, monkeypatch):
    """Turning captions off must not disable dubbing and vice versa."""
    p = tmp_path / "settings.json"
    monkeypatch.setattr(config, "SETTINGS_PATH", p)
    config.save_settings({
        "original_captions": False,
        "translated_captions": False,
        "dual_captions": False,
        "auto_dubbing": True,
        "dubbed_audio": True,
        "auto_transcription": True,
    })
    s = config.load_settings()
    assert s["original_captions"] is False
    assert s["auto_dubbing"] is True        # dubbing unaffected by captions
    assert s["dubbed_audio"] is True
    assert s["auto_transcription"] is True

    config.save_settings({"auto_dubbing": False, "original_captions": True})
    s = config.load_settings()
    assert s["auto_dubbing"] is False
    assert s["auto_translation"] is True    # translation unaffected


def test_settings_survive_corruption(tmp_path, monkeypatch):
    p = tmp_path / "settings.json"
    p.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(config, "SETTINGS_PATH", p)
    s = config.load_settings()
    assert s["auto_transcription"] is True  # falls back to defaults


def test_api_key_not_in_settings(tmp_path, monkeypatch):
    """API keys live in secrets store, never in settings or frontend."""
    sec = tmp_path / "secrets.json"
    monkeypatch.setattr(config, "SECRETS_PATH", sec)
    config.set_nvidia_api_key("nvapi-test-key-1234567890")
    s = config.load_settings()
    assert "nvidia_api_key" not in json.dumps(s)
    masked = config.nvidia_key_masked()
    assert masked is not None
    assert "test-key-1234567890" not in masked
    assert masked.startswith("nvapi-")
    # file permissions on unix
    import os
    mode = os.stat(sec).st_mode & 0o777
    assert mode == 0o600
