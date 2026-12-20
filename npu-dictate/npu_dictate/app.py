# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The tray app: wiring and the controller state machine (SPEC §3, §4, §10, §11).

Model:     UNLOADED → LOADING → READY, READY → UNLOADED on idle unload, LOADING → UNLOADED on failure.
Dictation: idle → live → finishing → idle (or cancelled during a cold load).

Every worker thread (ASR, engine, hotkey, typer, IPC) talks to the controller only through Qt
signals, so all state changes and all UI updates happen on the Qt main thread.

This module must stay light: no torch/transformers/optimum/nncf, and openvino_genai is imported
only by the ASR worker when it first loads a model (tests/test_no_heavy_imports.py).
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication

from . import DISPLAY_NAME, __version__, asr, icons, theme, win32
from .config import Config, list_models, log_dir, model_name
from .engine import (DictationEngine, EngineSettings, EngineStopped, Level, MicSource, SegDiscarded, SegStarted,
                     SourceFailed, SourceOpened, WavSource, list_input_devices)
from .hotkey import HotkeyListener, display_hotkey
from .joiner import TextJoiner
from .overlay import Activity, Mode, Notice, Overlay
from .transcript import TranscriptAssembler, Update
from .tray import Tray
from .typer import MSG_TARGET_CLOSED, Typer, TyperState

log = logging.getLogger(__name__)

# LocalAgreement-2 plus one word of holdback: measured on tools/simulate.py, holding back the newest
# word stops end-of-hypothesis periods from being typed mid-sentence ("second. the sentence") for
# about 60 ms more mean latency (0.67 s vs 0.61 s; every word still within 1.5 s).
HOLDBACK_WORDS = 1
ERROR_LINGER_MS = 6000
FINISH_PATIENCE_S = 4.0   # after this long in "Finishing", a second stop gives up on what's left
SHELL_CLASSES = frozenset({"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
                           "TopLevelWindowForOverflowXamlIsland", "Progman", "WorkerW",
                           "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow"})
MUTEX_NAME = "Local\\AureliaVoice.npu-dictate"


class Controller(QObject):
    # Cross-thread hops: workers emit, the main thread handles.
    asr_event = Signal(object)
    engine_event = Signal(object)
    hotkey_pressed = Signal()
    hotkey_result = Signal(str, bool, object)
    typer_state = Signal(object, object)

    def __init__(self, cfg: Config, managed: bool) -> None:
        super().__init__()
        self.cfg = cfg
        self.managed = managed
        if not managed:  # run on its own: still match Aurelia's look (Jellyfish) if Aurelia is installed
            aurelia_theme, accent = theme.aurelia_theme_from_disk()
            if aurelia_theme:
                cfg.set({"aurelia_theme": aurelia_theme, "aurelia_accent": accent}, notify=False)
        self.palette = self._resolve_palette()

        self.model_state = "UNLOADED"
        self.load_error: str | None = None
        self.loading_first_compile = False
        self.session = 0
        self.dictating = False
        self.finishing = False
        self.engine_running = False
        self.splash = False             # the launch/reload splash is on screen (no dictation)
        self.source_open = False        # the mic opened for this session (vs. failed to open)
        self.finishing_since = 0.0
        self.pending_target = False     # started from the tray/Aurelia: bind to the next window clicked
        self.load_gen = 0               # generation of the load we're waiting for; older events are stale
        self._start_retries = 0
        self.hotkey_ok = True
        self.hotkey_error: str | None = None
        self.typer_blocked = False
        self._error_timer = QTimer(self, singleShot=True)
        self._error_timer.timeout.connect(self._error_expired)

        self.overlay = Overlay(self.palette)
        self.overlay.close_clicked.connect(self.on_close_clicked)
        self.overlay.moved.connect(self.on_overlay_moved)

        self.tray = Tray(self.palette, managed)
        self._wire_tray()

        self.joiner = TextJoiner(cfg["leading_space"], cfg["fix_mid_sentence_caps"])
        self.assembler = TranscriptAssembler(self.joiner, cfg["hallucination_phrases"], HOLDBACK_WORDS)

        self.asr = asr.AsrWorker(self.asr_event.emit)
        self.asr.set_language(cfg["language"])
        self.engine = DictationEngine(self.asr, self.engine_event.emit, prompt=self.assembler.prompt)
        self.typer = Typer(cfg["type_delay_ms"], on_state=lambda s, m: self.typer_state.emit(s, m))
        self.hotkey = HotkeyListener(on_pressed=self.hotkey_pressed.emit,
                                     on_result=lambda h, ok, e: self.hotkey_result.emit(h, ok, e))

        self.asr_event.connect(self.on_asr_event)
        self.engine_event.connect(self.on_engine_event)
        self.hotkey_pressed.connect(self.toggle)
        self.hotkey_result.connect(self.on_hotkey_result)
        self.typer_state.connect(self.on_typer_state)

        self.idle_timer = QTimer(self, singleShot=True)
        self.idle_timer.timeout.connect(self.on_idle)

        self.ipc = None
        if managed:
            from .ipc import IpcChannel
            self.ipc = IpcChannel()
            self.ipc.command.connect(self.on_ipc_command)
            self.ipc.disconnected.connect(QApplication.quit)

        cfg.on_change(self.on_config_changed)
        self._microphones = list_input_devices()

    # ==========================================================================================
    # startup / shutdown
    # ==========================================================================================

    def _watch_foreground(self) -> None:
        """EVENT_SYSTEM_FOREGROUND, delivered on this (Qt main) thread by its message loop."""
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        WinEventProc = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                          ctypes.c_long, ctypes.c_long, ctypes.c_uint32, ctypes.c_uint32)
        user32.SetWinEventHook.restype = ctypes.c_void_p
        user32.SetWinEventHook.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, WinEventProc,
                                           ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]

        def on_event(_hook, _event, hwnd, _obj, _child, _thread, _time):
            try:
                self.on_foreground_changed(int(hwnd or 0))
            except Exception:
                log.exception("foreground hook failed")

        self._fg_proc = WinEventProc(on_event)   # keep a reference: ctypes callbacks die with it
        EVENT_SYSTEM_FOREGROUND, WINEVENT_OUTOFCONTEXT = 0x0003, 0x0000
        self._fg_hook = user32.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None,
                                               self._fg_proc, 0, 0, WINEVENT_OUTOFCONTEXT)
        if not self._fg_hook:
            log.warning("couldn't watch the foreground window (error %d)", ctypes.get_last_error())

    def start(self) -> None:
        self._watch_foreground()
        self.typer.start()
        self.hotkey.start()
        self.hotkey.register(self.cfg["hotkey"])
        self._refresh_tray()
        self.tray.show()
        if self.ipc:
            self.ipc.start()
            self.ipc.send({"event": "hello", "version": __version__, "pid": os.getpid(),
                           "config": self.cfg.snapshot(), "models": list_models(self.cfg["models_root"]),
                           "microphones": self._microphones})
        # The VAD session costs ~50 ms to create: do it now, not on the first hotkey press.
        threading.Thread(target=self._preload_vad, name="vad-preload", daemon=True).start()
        self.begin_load(show_splash=self.cfg["show_splash_on_launch"])
        if not self.cfg["show_splash_on_launch"]:
            log.info("splash disabled; loading silently")

    def _preload_vad(self) -> None:
        try:
            self.engine.preload()
        except Exception:
            log.exception("VAD preload failed")

    def shutdown(self) -> None:
        log.info("shutting down")
        if getattr(self, "_fg_hook", None):
            ctypes.WinDLL("user32").UnhookWinEvent(ctypes.c_void_p(self._fg_hook))
            self._fg_hook = None
        self.engine.stop(discard=True)
        self.hotkey.stop()
        self.typer.stop()
        self.asr.stop()
        self.tray.hide()

    # ==========================================================================================
    # model lifecycle (§10)
    # ==========================================================================================

    def begin_load(self, show_splash: bool) -> None:
        model_dir, device, cache = self.cfg["model_dir"], self.cfg["device"], self.cfg["cache_dir"]
        self.load_error = None
        self.model_state = "LOADING"
        self.loading_first_compile = device == "NPU" and not asr.cache_has_blobs(cache)
        if show_splash and not self.dictating:
            self.splash = True
            self._error_timer.stop()
            if not self.overlay.isVisible():
                self.overlay.place(self.cfg["overlay_pos"])
            self.overlay.show_loading(self._model_label(), self.loading_first_compile, recording=False)
        elif self.dictating:
            self.overlay.show_loading(self._model_label(), self.loading_first_compile, recording=True,
                                      hint=self._finish_hint())
        self.load_gen = self.asr.load(model_dir, device, cache)
        self._status_changed()

    def _model_label(self) -> str:
        return f"{model_name(self.cfg['model_dir'])} · {self.cfg['device']}"

    @Slot(object)
    def on_asr_event(self, ev) -> None:
        if isinstance(ev, (asr.LoadStarted, asr.Loaded, asr.LoadFailed)) and ev.gen != self.load_gen:
            log.info("ignoring %s from a superseded load (%s on %s)", type(ev).__name__, ev.model, ev.device)
            return
        if isinstance(ev, asr.LoadStarted):
            self.loading_first_compile = ev.first_compile
        elif isinstance(ev, asr.Loaded):
            self.model_state = "READY"
            self.load_error = None
            if self.dictating:
                # Cold hotkey press: flash Ready, then the buffered speech flows through as usual.
                self.overlay.model_label = self._model_label()
                self.overlay.show_ready(theme.METRICS.ready_flash_ms, then=self._go_live)
            elif self.splash:
                self.overlay.model_label = self._model_label()
                self.overlay.show_ready(theme.METRICS.ready_hold_launch_ms, then=self._end_splash)
            else:
                self.tray.toast(f"Ready — {self._model_label()}")
            self.restart_idle_timer()
            self._status_changed()
        elif isinstance(ev, asr.LoadFailed):
            self.model_state = "UNLOADED"
            self.load_error = ev.message
            self.splash = False
            if self.dictating:
                self._cancel_session()
            if not self.overlay.isVisible():
                self.overlay.place(self.cfg["overlay_pos"])
            detail = "Retry from the tray" + (", or switch to GPU" if ev.device != "GPU" else "")
            self.overlay.show_error(ev.message, detail)
            self._error_timer.start(ERROR_LINGER_MS)
            self.tray.toast(f"{ev.message}. {detail}.", "error")
            self._status_changed()
        elif isinstance(ev, asr.Unloaded):
            if self.model_state == "LOADING":
                return                      # a newer load is already on its way
            self.model_state = "UNLOADED"
            if self.dictating:              # someone pressed the hotkey as the model went away
                self.begin_load(show_splash=False)
            self._status_changed()
        elif isinstance(ev, asr.PartialResult):
            if ev.session == self.session and self.dictating:
                up = self.assembler.partial(ev.seg_id, ev.text, ev.avg_prob)
                if up is not None:
                    self._apply(up)
        elif isinstance(ev, asr.FinalResult):
            if ev.session == self.session and self.dictating:
                log.info("segment %d: %.1f s audio, %.0f ms, %r", ev.seg_id, ev.audio_s, ev.ms, ev.text)
                self._apply(self.assembler.final(ev.seg_id, ev.text, ev.avg_prob))
                self._after_segment_change()
                self.tray.update(latency_ms=self.asr.avg_latency_ms)
        elif isinstance(ev, asr.FinalDropped):
            if ev.session == self.session and self.dictating:
                self._apply(self.assembler.final_dropped(ev.seg_id))
                self._after_segment_change()

    def _go_live(self) -> None:
        if self.dictating:
            self.overlay.show_live(self._finish_hint())
            self.overlay.set_text(self.assembler.committed, self.assembler.pending)
            if self.finishing:
                self.overlay.set_activity(Activity.FINISHING)
            elif not self.assembler.idle:
                self.overlay.set_activity(Activity.TRANSCRIBING)

    def _end_splash(self) -> None:
        self.splash = False
        if not self.dictating:
            self.overlay.hide_animated(theme.METRICS.splash_fade_ms)

    def _error_expired(self) -> None:
        if self.overlay.mode == Mode.ERROR and not self.dictating:
            self.overlay.hide_animated()

    def restart_idle_timer(self) -> None:
        minutes = self.cfg["idle_unload_minutes"]
        if minutes <= 0 or self.model_state != "READY" or self.dictating:
            self.idle_timer.stop()
        else:
            self.idle_timer.start(minutes * 60_000)

    def on_idle(self) -> None:
        if self.model_state == "READY" and not self.dictating:
            log.info("idle for %d min: unloading the model", self.cfg["idle_unload_minutes"])
            # UNLOADED right away, not when the worker confirms: a hotkey press in between must
            # take the cold path (record + reload), not the hot one on a model that's going away.
            self.model_state = "UNLOADED"
            self.asr.unload()
            self._status_changed()

    # ==========================================================================================
    # dictation
    # ==========================================================================================

    @Slot()
    def toggle(self, via_hotkey: bool = True) -> None:
        if not self.dictating:
            self.start_dictation(via_hotkey)
        elif self.finishing:
            # Pressed again while finishing. Give up on what's left if it's stuck: text waiting for
            # a lost window, or a final pass that hasn't come back after a few seconds.
            if self.typer_blocked or time.monotonic() - self.finishing_since > FINISH_PATIENCE_S:
                self._abandon_rest()
        elif self.model_state != "READY":
            self._cancel_session()   # cold load still running: cancel and drop the buffer (§10.3)
        else:
            self.stop_dictation()

    def start_dictation(self, via_hotkey: bool = True) -> None:
        target = win32.get_root_owner(win32.get_foreground_window())
        if not self._typeable(target):
            # Started from the tray or Aurelia's settings, so the window in front is the taskbar
            # or Aurelia itself: type into whatever the user clicks into next instead.
            target = 0
        self.pending_target = target == 0
        self.session += 1
        self.dictating = True
        self.finishing = False
        self.typer_blocked = False
        self.splash = False
        self._error_timer.stop()
        self.idle_timer.stop()
        self.joiner.leading_space = self.cfg["leading_space"]
        self.joiner.fix_mid_sentence_caps = self.cfg["fix_mid_sentence_caps"]
        self.assembler.phrases = self.cfg["hallucination_phrases"]
        self.assembler.start_session()
        self.typer.clear()
        self.typer.set_target(target)
        log.info("dictation %d started; target %#x %r", self.session, target, win32.get_window_text(target) if target else "")

        self.overlay.set_notice(Notice.NONE)
        self.overlay.clear_text()
        self.overlay.set_level(0.0)
        if not self.overlay.isVisible():
            self.overlay.place(self.cfg["overlay_pos"])
        if self.model_state == "READY":
            self.overlay.show_live(self._finish_hint())          # hot: straight to Listening (§10.4)
        else:
            self.overlay.show_loading(self._model_label(), self.loading_first_compile, recording=True,
                                      hint=self._finish_hint())  # cold: record while loading (§10.3)
            if self.model_state == "UNLOADED":
                self.begin_load(show_splash=False)

        self.source_open = False
        self.engine_running = False   # this session's capture; an old one's "stopped" is filtered out
        self._start_retries = 0
        self._start_engine(self.session)
        self._status_changed()

    def _start_engine(self, session: int) -> None:
        """Start capture for this session. A previous session's thread can still be winding down
        (a slow Bluetooth mic, a cancel a moment ago): wait for it rather than fail."""
        if session != self.session or not self.dictating:
            return
        self.engine.join(timeout=0.2)
        if self.engine.running:
            self._start_retries += 1
            if self._start_retries > 40:   # ~4 s more: the old capture is wedged
                log.error("previous audio session never ended; giving up on dictation %d", session)
                self._fail_session("The microphone is still busy — try again in a moment")
                return
            QTimer.singleShot(100, lambda: self._start_engine(session))
            return
        audio_dir = (log_dir() / "audio") if self.cfg["debug_save_audio"] else None
        try:
            self.engine.start(session, self._audio_source(),
                              EngineSettings(self.cfg["silence_ms"], self.cfg["partial_interval_ms"], audio_dir))
        except Exception as exc:
            log.exception("starting audio capture failed")
            self._fail_session(f"Couldn't start the microphone: {exc}")
            return
        self.engine_running = True

    def _typeable(self, hwnd: int) -> bool:
        """A window dictation may type into: not ours, not Aurelia's, not the taskbar or desktop."""
        if not hwnd or not win32.is_window(hwnd):
            return False
        _, pid = win32.get_window_thread_process_id(hwnd)
        if pid == os.getpid():
            return False
        cls = win32.get_class_name(hwnd)
        return not (cls in SHELL_CLASSES or cls.startswith("HwndWrapper[AureliaFlyouts;"))

    def on_foreground_changed(self, hwnd: int) -> None:
        """WinEvent hook: when dictation was started from the tray/Aurelia, the first real window
        the user clicks into becomes the target."""
        if not (self.dictating and self.pending_target):
            return
        root = win32.get_root_owner(hwnd)
        if self._typeable(root):
            self.pending_target = False
            self.typer.set_target(root)
            self.overlay.set_notice(Notice.NONE)
            log.info("dictation %d: typing into %#x %r", self.session, root, win32.get_window_text(root))

    def _audio_source(self):
        """The microphone — or, for automated end-to-end tests only, a WAV file played in real
        time (NPU_DICTATE_TEST_AUDIO=path), so the whole app can be tested without anyone talking."""
        test_wav = os.environ.get("NPU_DICTATE_TEST_AUDIO")
        if test_wav:
            log.warning("TEST MODE: using %s instead of the microphone", test_wav)
            return WavSource(test_wav, realtime=True)
        return MicSource(self.cfg["mic_device"])

    def stop_dictation(self) -> None:
        """Hotkey or ✕ while live: flush what was said, type it, then fade out (§3.5)."""
        self.finishing = True
        self.finishing_since = time.monotonic()
        self.overlay.set_activity(Activity.FINISHING)
        self.engine.stop(discard=False)
        self._maybe_finish()

    def _cancel_session(self) -> None:
        self.engine.stop(discard=True)
        self.asr.cancel_session(self.session)
        self.typer.clear()
        log.info("dictation %d cancelled", self.session)
        self._end_session()

    def _abandon_rest(self) -> None:
        """Finishing is stuck (text waiting for a lost window, or a pass that never came back):
        drop what's left and close."""
        log.info("dictation %d: giving up on %d queued characters and %d pending phrase(s)",
                 self.session, len(self.typer.pending), self.assembler.waiting)
        self.engine.stop(discard=True)
        self.asr.cancel_session(self.session)
        self.typer.clear()
        self._end_session()

    def _give_up_on_closed_target(self, session: int) -> None:
        if session == self.session and self.dictating and self.typer_blocked:
            log.info("dictation %d: the target window was closed; ending", session)
            self._abandon_rest()

    def _fail_session(self, message: str, detail: str = "Pick another microphone in Settings") -> None:
        if self.dictating:
            self.engine.stop(discard=True)
            self.asr.cancel_session(self.session)
            self.typer.clear()
            self.dictating = False
            self.finishing = False
            self.pending_target = False
        self.overlay.show_error(message, detail)
        self._error_timer.start(ERROR_LINGER_MS)
        self.tray.toast(message, "error")
        self.restart_idle_timer()
        self._status_changed()

    def _maybe_finish(self) -> None:
        if self.finishing and not self.engine_running and self.assembler.idle and not self.typer.pending:
            self._end_session()

    def _end_session(self) -> None:
        self.dictating = False
        self.finishing = False
        self.typer_blocked = False
        self.pending_target = False
        if self.overlay.mode != Mode.ERROR:
            self.overlay.hide_animated()
        self.restart_idle_timer()
        self._status_changed()

    def _finish_hint(self) -> str:
        return f"{display_hotkey(self.cfg['hotkey'])} or ✕ to finish"

    def _apply(self, up: Update) -> None:
        if up.type_text:
            self.typer.type_text(up.type_text)
        if self.overlay.mode == Mode.LIVE:
            self.overlay.set_text(up.committed, up.pending)

    def _after_segment_change(self) -> None:
        if self.assembler.idle and not self.finishing and self.overlay.mode == Mode.LIVE:
            self.overlay.set_activity(Activity.LISTENING)
        self._maybe_finish()

    @Slot(object)
    def on_engine_event(self, ev) -> None:
        if getattr(ev, "session", None) != self.session:
            return
        if isinstance(ev, Level):
            self.overlay.set_level(ev.level)
        elif isinstance(ev, SegStarted):
            self.assembler.segment_started(ev.seg_id)
            if self.overlay.mode == Mode.LIVE and not self.finishing:
                self.overlay.set_activity(Activity.TRANSCRIBING)
        elif isinstance(ev, SegDiscarded):
            self._apply(self.assembler.segment_discarded(ev.seg_id))
            self._after_segment_change()
        elif isinstance(ev, SourceOpened):
            self.source_open = True
            log.info("listening on %r", ev.name)
        elif isinstance(ev, SourceFailed):
            if self.source_open and self.dictating:
                # The mic went away mid-session: what was already said is still being transcribed,
                # so finish normally (type it) and show the problem.
                self.finishing = True
                self.finishing_since = time.monotonic()
                self.overlay.show_error(ev.message, "Pick another microphone in Settings")
                self._error_timer.start(ERROR_LINGER_MS)
                self.tray.toast(ev.message, "error")
                self._status_changed()
            else:
                self.engine_running = False
                self._fail_session(ev.message)
        elif isinstance(ev, EngineStopped):
            self.engine_running = False
            self._maybe_finish()

    @Slot(object, object)
    def on_typer_state(self, state, message) -> None:
        if state == TyperState.TARGET_LOST:
            self.typer_blocked = True
            self.overlay.set_notice(Notice.PAUSED, "Target window lost — click back into it")
        elif state == TyperState.WAITING_MODIFIERS:
            self.overlay.set_notice(Notice.MODIFIERS, message or "Release Ctrl/Alt/Shift/Win to keep typing")
        elif state == TyperState.BLOCKED:
            if self.pending_target:   # no target yet: not an error, just say what to do
                self.overlay.set_notice(Notice.PAUSED, "Click where you want the text to go")
                return
            self.typer_blocked = True
            self.overlay.set_notice(Notice.BLOCKED, message or "Can't type into this window (elevated?)")
            if message == MSG_TARGET_CLOSED:
                # The window is gone and text never goes anywhere else: say so, then finish.
                session = self.session
                QTimer.singleShot(3000, lambda: self._give_up_on_closed_target(session))
            else:
                self.tray.toast(message or "Can't type into this window (elevated?)", "warn")
        else:  # TYPING / IDLE
            self.typer_blocked = False
            self.overlay.set_notice(Notice.NONE)
            if state == TyperState.IDLE:
                self._maybe_finish()

    @Slot()
    def on_close_clicked(self) -> None:
        if self.dictating:
            if self.finishing:
                # A second ✕ (or a double-click) while finishing must not throw the last phrase
                # away; only give up when it's genuinely stuck.
                if self.typer_blocked or time.monotonic() - self.finishing_since > FINISH_PATIENCE_S:
                    self._abandon_rest()
            elif self.model_state != "READY":
                self._cancel_session()
            else:
                self.stop_dictation()
        else:
            self.splash = False        # the load carries on in the background
            self.overlay.hide_animated()

    @Slot(str, int, int)
    def on_overlay_moved(self, screen_key: str, x: int, y: int) -> None:
        positions = dict(self.cfg["overlay_pos"] or {})
        positions[screen_key] = [x, y]
        self._set({"overlay_pos": positions})

    # ==========================================================================================
    # hotkey
    # ==========================================================================================

    @Slot(str, bool, object)
    def on_hotkey_result(self, hotkey: str, ok: bool, error) -> None:
        self.hotkey_ok, self.hotkey_error = ok, error
        if not ok:
            log.warning("hotkey %s: %s", hotkey, error)
            self.tray.toast(f"{error}. Dictation is still available from the tray menu.", "warn")
        self.tray.update(hotkey=display_hotkey(hotkey) if ok else hotkey, hotkey_ok=ok)
        if self.ipc:
            try:
                display = display_hotkey(hotkey)
            except ValueError:
                display = hotkey
            self.ipc.send({"event": "hotkey", "hotkey": hotkey, "display": display, "ok": ok, "error": error})

    # ==========================================================================================
    # config, tray, theme
    # ==========================================================================================

    def _resolve_palette(self) -> theme.Palette:
        return theme.resolve(self.cfg["theme"], self.cfg["aurelia_theme"], self.cfg["aurelia_accent"])

    def on_config_changed(self, changed: dict) -> None:
        if "hotkey" in changed:
            self.hotkey.register(changed["hotkey"])
        if {"model_dir", "device", "cache_dir"} & changed.keys():
            self.begin_load(show_splash=True)
        if "language" in changed:
            self.asr.set_language(changed["language"])
        if "leading_space" in changed:
            self.joiner.leading_space = changed["leading_space"]
        if "fix_mid_sentence_caps" in changed:
            self.joiner.fix_mid_sentence_caps = changed["fix_mid_sentence_caps"]
        if "type_delay_ms" in changed:
            self.typer.type_delay_ms = changed["type_delay_ms"]
        if "hallucination_phrases" in changed:
            self.assembler.phrases = changed["hallucination_phrases"]
        if "idle_unload_minutes" in changed:
            self.restart_idle_timer()
        if {"theme", "aurelia_theme", "aurelia_accent"} & changed.keys():
            self.palette = self._resolve_palette()
            self.overlay.set_palette(self.palette)
            self.tray.set_palette(self.palette)
        if "models_root" in changed and self.ipc:
            self._send_devices()
        self._refresh_tray()
        persisted = {k: v for k, v in changed.items() if not k.startswith("aurelia_")}
        if self.ipc and persisted:
            self.ipc.send({"event": "config", "config": self.cfg.snapshot()})

    def _wire_tray(self) -> None:
        t = self.tray
        t.toggle_requested.connect(lambda: self.toggle(via_hotkey=False))
        t.model_selected.connect(lambda path: self._set({"model_dir": path}))
        t.device_selected.connect(lambda dev: self._set({"device": dev}))
        t.mic_selected.connect(lambda name: self._set({"mic_device": name}))
        t.language_selected.connect(lambda code: self._set({"language": code}))
        t.leading_space_toggled.connect(lambda on: self._set({"leading_space": on}))
        t.debug_audio_toggled.connect(lambda on: self._set({"debug_save_audio": on}))
        t.settings_requested.connect(self.on_settings_requested)
        t.retry_requested.connect(lambda: self.begin_load(show_splash=True))
        t.switch_to_gpu_requested.connect(lambda: self._set({"device": "GPU"}))
        t.quit_requested.connect(self.on_quit_requested)

    def _set(self, values: dict) -> None:
        try:
            self.cfg.set(values)
        except ValueError as exc:
            log.warning("rejected setting: %s", exc)
        except OSError as exc:
            log.error("couldn't save settings: %s", exc)
            self.tray.toast("Couldn't save the setting — see log", "warn")

    def _refresh_tray(self) -> None:
        c = self.cfg
        try:
            hk = display_hotkey(c["hotkey"])
        except ValueError:
            hk = c["hotkey"]
        self.tray.update(
            model_state=self.model_state, dictating=self.dictating, device=c["device"],
            model_name=model_name(c["model_dir"]), model_dir=c["model_dir"], models_root=c["models_root"],
            models=list_models(c["models_root"]), microphones=self._microphones, mic=c["mic_device"],
            language=c["language"], leading_space=c["leading_space"], debug_audio=c["debug_save_audio"],
            latency_ms=self.asr.avg_latency_ms, hotkey=hk, hotkey_ok=self.hotkey_ok,
            load_failed=self.load_error is not None and self.model_state == "UNLOADED",
        )

    def _status_changed(self) -> None:
        self._refresh_tray()
        if self.ipc:
            self.ipc.send({"event": "status", "model": self.model_state, "dictating": self.dictating,
                           "device": self.cfg["device"], "model_name": model_name(self.cfg["model_dir"]),
                           "latency_ms": self.asr.avg_latency_ms, "error": self.load_error})

    def _send_devices(self) -> None:
        self._microphones = list_input_devices()
        self.ipc.send({"event": "devices", "models": list_models(self.cfg["models_root"]),
                       "microphones": self._microphones})

    def on_settings_requested(self) -> None:
        if self.ipc:
            self.ipc.send({"event": "open_settings"})
        else:
            os.startfile(self.cfg.path)  # standalone: the config file is the settings

    def on_quit_requested(self) -> None:
        if self.ipc:
            self.ipc.send({"event": "quit_requested"})  # Aurelia switches voice typing off
        QApplication.quit()

    # ==========================================================================================
    # managed mode commands (§11.3)
    # ==========================================================================================

    @Slot(dict)
    def on_ipc_command(self, msg: dict) -> None:
        cmd = msg.get("cmd")
        if cmd == "set":
            values = msg.get("values")
            if isinstance(values, dict):
                try:
                    self.cfg.set(values)
                except (ValueError, OSError) as exc:
                    log.warning("Aurelia's setting was not applied: %s", exc)
                    self.ipc.send({"event": "config", "config": self.cfg.snapshot()})  # resync its view
        elif cmd == "toggle":
            self.toggle(via_hotkey=False)
        elif cmd == "start":
            if not self.dictating:
                self.start_dictation(via_hotkey=False)
        elif cmd == "stop":
            if self.dictating:
                self.toggle()
        elif cmd == "suspend_hotkey":
            self.hotkey.suspend()
        elif cmd == "resume_hotkey":
            self.hotkey.resume()
        elif cmd == "retry":
            self.begin_load(show_splash=True)
        elif cmd == "refresh_devices":
            self._send_devices()
            self._refresh_tray()
        elif cmd == "quit":
            QApplication.quit()
        else:
            log.debug("ignoring unknown command %r", cmd)


def _single_instance() -> object | None:
    """A named mutex, so two copies never fight over the hotkey and the tray."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    name = MUTEX_NAME
    home = os.environ.get("NPU_DICTATE_HOME")
    if home:  # a separate config folder (tests, portable copies) is a separate instance
        import hashlib
        name += "." + hashlib.sha1(os.path.normcase(os.path.abspath(home)).encode("utf-8")).hexdigest()[:10]
    handle = kernel32.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def run_app(cfg: Config, managed: bool) -> int:
    win32.set_app_user_model_id("Aurelia.Voice")
    mutex = _single_instance()
    if mutex is None:
        message = "Aurelia Voice is already running (another copy has the hotkey). Quit it from its tray icon."
        log.error(message)
        if managed:
            # Aurelia shows the last stderr line when it gives up restarting us, and the status error
            # right away; both should say what is actually wrong.
            for stream, text in ((sys.stdout, '{"event":"status","model":"UNLOADED","dictating":false,"error":"%s"}\n' % message),
                                 (sys.stderr, message + "\n")):
                if stream is not None:
                    try:
                        stream.write(text)
                        stream.flush()
                    except OSError:
                        pass
        return 3

    app = QApplication(sys.argv)
    app.setApplicationName(DISPLAY_NAME)
    app.setQuitOnLastWindowClosed(False)   # a tray app: the overlay closing must not quit
    app.setWindowIcon(icons.app_icon(theme.ICE))
    controller = Controller(cfg, managed)
    app.aboutToQuit.connect(controller.shutdown)
    controller.start()
    code = app.exec()
    log.info("exited with code %d", code)
    return code
