# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The controller's state machine, with the microphone, model and keyboard replaced by fakes.

Each test is a scenario that went wrong in code review: they must never break again.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from npu_dictate import asr  # noqa: E402
from npu_dictate.engine import EngineStopped, SegStarted, SourceFailed, SourceOpened  # noqa: E402
from npu_dictate.typer import TyperState  # noqa: E402

DOC = 0x1234          # the user's document window
TASKBAR = 0x5678


class FakeEngine:
    def __init__(self):
        self.started, self.stops, self.alive = [], [], False

    @property
    def running(self):
        return self.alive

    def start(self, session, source, settings):
        if self.alive:
            raise RuntimeError("engine already running")
        self.started.append(session)
        self.alive = True

    def stop(self, discard=False):
        self.stops.append(discard)

    def join(self, timeout=None):
        pass

    def preload(self):
        pass


class FakeAsr:
    avg_latency_ms = None

    def __init__(self):
        self.calls, self.gen = [], 0

    def load(self, *a):
        self.gen += 1
        self.calls.append(("load", a))
        return self.gen

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append((name, a))

    def called(self, name):
        return [a for n, a in self.calls if n == name]


class FakeTyper:
    def __init__(self):
        self.typed, self.cleared, self.targets, self.pending, self.type_delay_ms = [], 0, [], "", 8

    def type_text(self, t):
        self.typed.append(t)

    def clear(self):
        self.cleared += 1
        self.pending = ""

    def set_target(self, h):
        self.targets.append(h)

    def start(self):
        pass

    def stop(self):
        pass


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setenv("NPU_DICTATE_HOME", str(tmp_path))
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from npu_dictate import app as appmod
    from npu_dictate.config import Config

    foreground = {"hwnd": DOC}
    monkeypatch.setattr(appmod.win32, "get_foreground_window", lambda: foreground["hwnd"])
    monkeypatch.setattr(appmod.win32, "get_root_owner", lambda h: h)
    monkeypatch.setattr(appmod.win32, "get_window_text", lambda h: "doc")
    monkeypatch.setattr(appmod.win32, "is_window", lambda h: bool(h))
    monkeypatch.setattr(appmod.win32, "get_window_thread_process_id", lambda h: (1, 999999))
    monkeypatch.setattr(appmod.win32, "get_class_name",
                        lambda h: "Shell_TrayWnd" if h == TASKBAR else "Chrome_WidgetWin_1")
    monkeypatch.setattr(appmod.win32, "set_noactivate_toolwindow", lambda h: None)

    made = []

    def build(model_state="READY"):
        c = appmod.Controller(Config(), managed=False)
        c.asr.stop()
        c.engine, c.asr, c.typer = FakeEngine(), FakeAsr(), FakeTyper()
        c._audio_source = lambda: None
        c.model_state = model_state
        c.foreground = foreground
        made.append(c)
        return c

    yield build
    for c in made:
        c.overlay.hide()
        c.overlay.deleteLater()
        c.tray.hide()
    app.processEvents()


def test_double_click_on_close_while_finishing_keeps_the_last_phrase(make):
    c = make()
    c.toggle()
    s = c.session
    c.on_engine_event(SegStarted(s, 1))
    c.on_asr_event(asr.PartialResult(s, 1, "hello there my friend", 0.9, 1, 1))
    c.on_asr_event(asr.PartialResult(s, 1, "hello there my friend how", 0.9, 1, 1))
    c.on_close_clicked()
    c.on_close_clicked()                      # a double-click is two of these
    c.on_engine_event(EngineStopped(s, False))
    c.on_asr_event(asr.FinalResult(s, 1, "Hello there my friend, how are you today?", 0.9, 1, 1))
    typed = "".join(c.typer.typed)
    assert typed.endswith("how are you today?"), typed
    assert not c.dictating


def test_a_stuck_finish_can_be_ended_with_a_second_stop(make, monkeypatch):
    from npu_dictate import app as appmod
    monkeypatch.setattr(appmod, "FINISH_PATIENCE_S", 0.0)
    c = make()
    c.toggle()
    s = c.session
    c.on_engine_event(SegStarted(s, 1))
    c.toggle()                                # stop -> finishing, final never arrives
    c.on_engine_event(EngineStopped(s, False))
    assert c.finishing
    c.toggle()                                # second press gives up
    assert not c.dictating and not c.finishing


def test_hotkey_right_after_idle_unload_takes_the_cold_path(make):
    c = make()
    c.on_idle()
    assert c.model_state == "UNLOADED"        # immediately, not when the worker confirms
    c.toggle()
    assert c.dictating and c.model_state == "LOADING"
    assert c.asr.called("load"), "a reload must be requested"
    c.on_asr_event(asr.Unloaded(100.0))       # the late confirmation of the old unload
    assert c.model_state == "LOADING"         # must not clobber the reload


def test_start_waits_for_the_previous_capture_instead_of_failing(make, qtbot=None):
    from PySide6.QtWidgets import QApplication
    import time
    c = make(model_state="LOADING")
    c.toggle()                                # cold start
    c.toggle()                                # cancel while loading; the old thread lingers
    c.engine.alive = True                     # ...still winding down
    c.toggle()                                # new session must not raise
    assert c.dictating and not c.engine_running
    c.engine.alive = False                    # the old capture ends
    deadline = time.monotonic() + 2
    while not c.engine_running and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.02)
    assert c.engine_running and c.engine.started[-1] == c.session


def test_a_superseded_load_failure_does_not_cancel_dictation(make):
    c = make(model_state="UNLOADED")
    c.toggle()                                # cold: load gen 1
    first_gen = c.load_gen
    c.begin_load(show_splash=False)           # user picked another model: gen 2
    c.on_asr_event(asr.LoadFailed("x", "NPU", "NPU load failed — see log", "trace", first_gen))
    assert c.dictating, "the stale failure must be ignored"
    c.on_asr_event(asr.Loaded("y", "NPU", 1.0, 500.0, False, c.load_gen))
    assert c.model_state == "READY"


def test_mic_failure_at_start_restarts_the_idle_timer(make):
    c = make()
    c.toggle()
    assert not c.idle_timer.isActive()
    c.on_engine_event(SourceFailed(c.session, "Microphone unavailable"))
    assert not c.dictating
    assert c.idle_timer.isActive()


def test_mic_lost_mid_session_still_types_what_was_said(make):
    c = make()
    c.toggle()
    s = c.session
    c.on_engine_event(SourceOpened(s, "mic"))
    c.on_engine_event(SegStarted(s, 1))
    c.on_engine_event(SourceFailed(s, "The microphone stopped — was it unplugged?"))
    assert c.dictating and c.finishing
    c.on_engine_event(EngineStopped(s, False))
    c.on_asr_event(asr.FinalResult(s, 1, "Words before the unplug.", 0.9, 1, 1))
    assert "".join(c.typer.typed).strip() == "Words before the unplug."
    assert not c.dictating


def test_tray_start_types_into_the_next_window_clicked(make):
    c = make()
    c.foreground["hwnd"] = TASKBAR            # clicking the tray icon brings the taskbar forward
    c.toggle(via_hotkey=False)
    assert c.pending_target and c.typer.targets[-1] == 0
    c.on_typer_state(TyperState.BLOCKED, "No window to type into")
    assert c.overlay.notice_text == "Click where you want the text to go"
    c.on_foreground_changed(TASKBAR)          # still not a place to type
    assert c.pending_target
    c.on_foreground_changed(DOC)              # the user clicks into their document
    assert not c.pending_target and c.typer.targets[-1] == DOC


def test_hotkey_start_targets_the_window_in_front(make):
    c = make()
    c.toggle()
    assert c.typer.targets[-1] == DOC and not c.pending_target
