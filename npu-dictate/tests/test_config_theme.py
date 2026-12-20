# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Config file handling and theme resolution."""
from __future__ import annotations

import json

import pytest

from npu_dictate import theme
from npu_dictate.config import DEFAULTS, Config


def test_first_run_writes_every_default(tmp_path):
    path = tmp_path / "config.json"
    Config(path)
    assert json.loads(path.read_text(encoding="utf-8")) == DEFAULTS


def test_spec_defaults():
    assert DEFAULTS["hotkey"] == "ctrl+alt+v"
    assert DEFAULTS["show_splash_on_launch"] is True
    assert DEFAULTS["idle_unload_minutes"] == 15
    assert DEFAULTS["theme"] == "auto"


def test_bad_values_fall_back_and_unknown_keys_survive(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"silence_ms": 99999, "device": "TPU", "leading_space": "yes", "future_key": [1, 2]}))
    cfg = Config(path)
    assert cfg["silence_ms"] == 5000           # clamped
    assert cfg["device"] == DEFAULTS["device"]  # invalid -> default
    assert cfg["leading_space"] is True
    saved = json.loads(path.read_text())
    assert saved["future_key"] == [1, 2]
    assert "idle_unload_minutes" in saved     # missing keys get written


def test_corrupt_file_is_kept_aside(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not json")
    cfg = Config(path)
    assert cfg["hotkey"] == "ctrl+alt+v"
    assert (tmp_path / "config.json.bad").read_text() == "{not json"


def test_set_validates_atomically_and_notifies(tmp_path):
    cfg = Config(tmp_path / "config.json")
    seen = []
    cfg.on_change(seen.append)
    with pytest.raises(ValueError):
        cfg.set({"silence_ms": 900, "device": "nope"})
    assert cfg["silence_ms"] == 700           # nothing applied
    assert cfg.set({"silence_ms": 900, "language": ""}) == {"silence_ms": 900, "language": None}
    assert seen == [{"silence_ms": 900, "language": None}]
    assert cfg.set({"silence_ms": 900}) == {}  # no-op change: no notification
    assert len(seen) == 1
    assert json.loads((tmp_path / "config.json").read_text())["silence_ms"] == 900


def test_runtime_keys_are_never_persisted(tmp_path):
    path = tmp_path / "config.json"
    cfg = Config(path)
    cfg.set({"aurelia_theme": "jellyfish", "aurelia_accent": "#45D8F2"})
    assert cfg["aurelia_theme"] == "jellyfish"
    assert "aurelia_theme" not in json.loads(path.read_text())


def test_overlay_positions_are_sanitized(tmp_path):
    cfg = Config(tmp_path / "config.json")
    cfg.set({"overlay_pos": {"2560x1600": [10.7, 20], "bad": "x"}})
    assert cfg["overlay_pos"] == {"2560x1600": [10, 20]}


def test_theme_resolution():
    assert theme.resolve("auto", None, None) is theme.ICE
    assert theme.resolve("auto", "default", "#FF0000") is theme.ICE
    assert theme.resolve("ice", "jellyfish", None) is theme.ICE
    jelly = theme.resolve("auto", "jellyfish", None)
    assert jelly.jellyfish and jelly.mark == "jellyfish" and jelly.radius == 22
    tinted = theme.resolve("jellyfish", None, "#FF8A3D")
    assert tinted.ice[:3] == (0xFF, 0x8A, 0x3D) and tinted.jellyfish
    assert theme.resolve("jellyfish", None, "garbage") == theme.JELLYFISH


def test_ice_palette_matches_the_spec():
    p = theme.ICE
    assert p.bg == theme.hex_rgba("#0B1E33", 0.88)
    assert p.bg_edge == theme.hex_rgba("#7FD4FF", 0.35)
    assert p.ice[:3] == (0x7F, 0xD4, 0xFF) and p.glacier[:3] == (0x3A, 0xA8, 0xE0)
    assert p.frost[:3] == (0xE8, 0xF6, 0xFF) and p.mist[:3] == (0x9D, 0xB8, 0xCC)
    assert p.ready[:3] == (0x7F, 0xF0, 0xD8) and p.warn[:3] == (0xFF, 0xC7, 0x6B) and p.error[:3] == (0xFF, 0x7A, 0x8A)
    assert p.radius == 16 and theme.METRICS.glow_blur == 18
    assert p.glow == theme.hex_rgba("#7FD4FF", 0.10)
