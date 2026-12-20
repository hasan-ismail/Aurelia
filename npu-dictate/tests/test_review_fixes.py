# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Regression tests for defects found in code review (no model, no microphone needed)."""
from __future__ import annotations

import json
import os
import threading
import time

import numpy as np
import pytest

from npu_dictate import asr
from npu_dictate.config import Config


# -- config ----------------------------------------------------------------------------------

def test_language_must_be_a_whisper_code(tmp_path):
    cfg = Config(tmp_path / "config.json")
    for bad in ("english", "pt-BR", "xx", "<|xx|>", 5):
        with pytest.raises(ValueError):
            cfg.set({"language": bad})
    assert cfg.set({"language": "FR"}) == {"language": "fr"}
    assert cfg.set({"language": "<|de|>"}) == {"language": "de"}
    assert cfg.set({"language": None}) == {"language": None}


def test_hotkey_is_validated_and_canonical(tmp_path):
    cfg = Config(tmp_path / "config.json")
    with pytest.raises(ValueError):
        cfg.set({"hotkey": "v"})           # no modifier: would block typing the letter
    with pytest.raises(ValueError):
        cfg.set({"hotkey": "ctrl+banana"})
    assert cfg.set({"hotkey": "Alt + Ctrl + Space"}) == {"hotkey": "ctrl+alt+space"}


def test_bad_values_in_the_file_fall_back(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"language": "klingon", "hotkey": "v"}))
    cfg = Config(path)
    assert cfg["language"] == "en" and cfg["hotkey"] == "ctrl+alt+v"


def test_failed_save_does_not_half_apply(tmp_path, monkeypatch):
    cfg = Config(tmp_path / "config.json")
    seen = []
    cfg.on_change(seen.append)

    def locked(*_a, **_k):
        raise PermissionError("file is in use")

    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(OSError):
        cfg.set({"device": "GPU"})
    assert cfg["device"] == "NPU"        # rolled back in memory
    assert seen == []                    # and nobody was told about a change that didn't happen


# -- ASR worker ---------------------------------------------------------------------------------

class _ExplodingBackend:
    alive = True

    def generate(self, *_a, **_k):
        raise RuntimeError("generate failed")

    def release(self):
        pass


def _worker(backend=None):
    events = []
    got = threading.Event()

    def on_event(ev):
        events.append(ev)
        got.set()

    return asr.AsrWorker(on_event, backend=backend), events, got


def test_a_failed_final_still_gets_an_answer():
    """Otherwise the session waits for it forever ("Finishing…")."""
    w, events, got = _worker(_ExplodingBackend())
    try:
        w._ready = True
        w.submit_final(7, 3, np.zeros(16000, np.float32), 0.9)
        assert got.wait(3)
        assert any(isinstance(e, asr.FinalDropped) and e.session == 7 and e.seg_id == 3 for e in events)
    finally:
        w.stop()


def test_load_replaces_a_queued_unload():
    w, _events, _got = _worker()
    try:
        with w._cv:                      # hold the worker so both requests stay queued
            w._jobs.append(asr._Job("unload"))
            gen = w._gen + 1
            w._gen = gen - 1
        g = w.load("C:/nowhere", "CPU", "C:/nowhere-cache")
        assert g == gen
        assert all(j.kind != "unload" for j in w._jobs)
    finally:
        w.stop()


def test_load_events_carry_their_generation():
    w, events, got = _worker()
    try:
        g = w.load(str(os.devnull), "CPU", os.devnull)   # not a model folder: fails fast
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not any(isinstance(e, asr.LoadFailed) for e in events):
            time.sleep(0.02)
        failed = [e for e in events if isinstance(e, asr.LoadFailed)]
        assert failed and failed[0].gen == g
    finally:
        w.stop()


# -- overlay ------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_text_without_spaces_is_elided_by_character(qapp):
    from npu_dictate import theme
    from npu_dictate.overlay import Mode, Overlay
    ov = Overlay(theme.ICE)
    ov.mode = Mode.LIVE
    ov.set_text("今天天气很好我们一起去公园散步然后去吃午饭" * 6, "还有很多事情要做")
    ov.grab()   # paints, which lays the transcript out
    layout, lines = ov._layout_cache[1], ov._layout_cache[2]
    text = layout.text()
    assert text.startswith("…") and len(text) > 10, text
    assert text.endswith("还有很多事情要做")      # the newest words are what's visible
    assert len(lines) <= 2
    ov.deleteLater()


def test_long_latin_text_keeps_the_newest_words(qapp):
    from npu_dictate import theme
    from npu_dictate.overlay import Mode, Overlay
    ov = Overlay(theme.JELLYFISH)
    ov.mode = Mode.LIVE
    ov.set_text("word " * 200 + "the very last words", "still pending")
    ov.grab()
    text = ov._layout_cache[1].text()
    assert text.startswith("…") and text.endswith("still pending")
    assert len(ov._layout_cache[2]) <= 2
    ov.deleteLater()
