# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The snowflake (or jellyfish) tray icon and its menu (SPEC §3, §5.9).

The menu is rebuilt each time it opens, from the controller's current state, so it can never
show stale models, microphones or check marks.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import icons, theme, win32

log = logging.getLogger(__name__)

LANGUAGES: list[tuple[str | None, str]] = [
    (None, "Detect automatically"), ("en", "English"), ("ar", "Arabic"), ("zh", "Chinese"), ("nl", "Dutch"),
    ("fr", "French"), ("de", "German"), ("hi", "Hindi"), ("id", "Indonesian"), ("it", "Italian"),
    ("ja", "Japanese"), ("ko", "Korean"), ("ms", "Malay"), ("fa", "Persian"), ("pl", "Polish"),
    ("pt", "Portuguese"), ("ru", "Russian"), ("es", "Spanish"), ("sv", "Swedish"), ("tr", "Turkish"),
    ("uk", "Ukrainian"), ("ur", "Urdu"), ("vi", "Vietnamese"),
]


@dataclass
class TrayState:
    model_state: str = "UNLOADED"       # UNLOADED | LOADING | READY
    dictating: bool = False
    device: str = "NPU"
    model_name: str = ""
    model_dir: str = ""
    models_root: str = ""
    models: list[str] = field(default_factory=list)
    microphones: list[str] = field(default_factory=list)
    mic: str | None = None
    language: str | None = "en"
    leading_space: bool = True
    debug_audio: bool = False
    latency_ms: float | None = None
    hotkey: str = "Ctrl + Alt + V"
    hotkey_ok: bool = True
    load_failed: bool = False


def _menu_stylesheet(p: theme.Palette) -> str:
    c = lambda rgba: f"rgba({rgba[0]},{rgba[1]},{rgba[2]},{rgba[3]})"  # noqa: E731
    bg = theme.with_alpha(p.bg, 0.97)
    return f"""
        QMenu {{ background: {c(bg)}; color: {c(p.frost)}; border: 1px solid {c(p.bg_edge)};
                 padding: 6px; font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: 13px; }}
        QMenu::item {{ padding: 6px 28px 6px 26px; border-radius: 6px; margin: 1px 0; }}
        QMenu::item:selected {{ background: {c(theme.with_alpha(p.glacier, 0.35))}; }}
        QMenu::item:disabled {{ color: {c(p.mist)}; }}
        QMenu::separator {{ height: 1px; background: {c(theme.with_alpha(p.bg_edge, 0.5))}; margin: 5px 8px; }}
        QMenu::indicator {{ width: 14px; height: 14px; left: 7px; }}
        QMenu::right-arrow {{ width: 8px; height: 8px; right: 8px; }}
    """


class Tray(QObject):
    toggle_requested = Signal()
    model_selected = Signal(str)            # full model folder path
    device_selected = Signal(str)
    mic_selected = Signal(object)           # name or None (system default)
    language_selected = Signal(object)      # code or None (auto)
    leading_space_toggled = Signal(bool)
    debug_audio_toggled = Signal(bool)
    settings_requested = Signal()
    retry_requested = Signal()
    switch_to_gpu_requested = Signal()
    quit_requested = Signal()

    def __init__(self, palette: theme.Palette, managed: bool) -> None:
        super().__init__()
        self.palette = palette
        self.managed = managed
        self.state = TrayState()
        self._light_taskbar = theme.taskbar_is_light()
        self.icon = QSystemTrayIcon()
        self.menu = QMenu()
        self._subs: list[QMenu] = []
        self._style_menu(self.menu)
        self.menu.aboutToShow.connect(self._rebuild)
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._activated)
        self._refresh_icon()
        self._refresh_tooltip()

    def show(self) -> None:
        self.icon.show()

    def hide(self) -> None:
        self.icon.hide()

    def set_palette(self, palette: theme.Palette) -> None:
        self.palette = palette
        self._style_menu(self.menu)
        self._refresh_icon()

    def update(self, **changes) -> None:
        for k, v in changes.items():
            setattr(self.state, k, v)
        if {"model_state", "load_failed"} & changes.keys():
            self._refresh_icon()
        self._refresh_tooltip()

    def toast(self, message: str, kind: str = "info", title: str = theme.TITLE) -> None:
        icon = {"info": QSystemTrayIcon.MessageIcon.Information, "warn": QSystemTrayIcon.MessageIcon.Warning,
                "error": QSystemTrayIcon.MessageIcon.Critical}[kind]
        if self.icon.isVisible() and QSystemTrayIcon.supportsMessages():
            self.icon.showMessage(title, message, icon, 5000)
        log.info("toast (%s): %s", kind, message)

    # -- internals -----------------------------------------------------------------------------

    def _refresh_icon(self) -> None:
        light = theme.taskbar_is_light()
        self._light_taskbar = light
        dimmed = self.state.model_state != "READY"
        self.icon.setIcon(icons.tray_icon(self.palette, dimmed, light))

    def _refresh_tooltip(self) -> None:
        s = self.state
        if s.model_state == "READY":
            model = f"Model: loaded ({s.device})"
        elif s.model_state == "LOADING":
            model = f"Model: loading on {s.device}…"
        elif s.load_failed:
            model = f"Model: {s.device} load failed"
        else:
            model = "Model: unloaded — next use will load"
        lines = [theme.TITLE + (" — dictating" if s.dictating else ""), model]
        detail = s.model_name
        if s.latency_ms is not None:
            detail += f" · {s.latency_ms:.0f} ms/pass"
        lines.append(detail)
        lines.append(s.hotkey if s.hotkey_ok else f"{s.hotkey} (unavailable)")
        self.icon.setToolTip("\n".join(lines)[:127])   # Windows truncates tray tooltips at 127

    def _style_menu(self, menu: QMenu) -> None:
        menu.setStyleSheet(_menu_stylesheet(self.palette))
        if menu.property("aureliaStyled"):
            return
        menu.setProperty("aureliaStyled", True)

        def round_corners() -> None:
            # Windows 11 rounds and shadows the popup natively; harmless no-op elsewhere.
            try:
                hwnd = int(menu.winId())
                win32.set_round_corners(hwnd)
                win32.try_set_dark_mode(hwnd, True)
            except Exception:
                pass

        menu.aboutToShow.connect(round_corners)

    def _sub(self, title: str) -> QMenu:
        sub = QMenu(title, self.menu)
        self._style_menu(sub)
        self.menu.addMenu(sub)
        self._subs.append(sub)
        return sub

    def _activated(self, reason) -> None:
        # Only a single click. A double-click arrives as Trigger *and* DoubleClick, which would
        # start dictation and stop it again straight away.
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_requested.emit()

    def _rebuild(self) -> None:
        s = self.state
        m = self.menu
        m.clear()
        for sub in self._subs:   # rebuilt every time: don't let old submenus pile up
            sub.deleteLater()
        self._subs.clear()

        start = m.addAction("Stop dictation" if s.dictating else "Start dictation")
        start.triggered.connect(self.toggle_requested.emit)
        f = start.font()
        f.setWeight(f.Weight.DemiBold)
        start.setFont(f)
        if not s.hotkey_ok:
            note = m.addAction(f"{s.hotkey} is used by another app")
            note.setEnabled(False)

        if s.load_failed:
            m.addSeparator()
            retry = m.addAction("Retry loading the model")
            retry.triggered.connect(self.retry_requested.emit)
            if s.device != "GPU":
                gpu = m.addAction("Switch to GPU")
                gpu.triggered.connect(self.switch_to_gpu_requested.emit)
        m.addSeparator()

        models = self._sub("Model")
        group = QActionGroup(models)
        if not s.models:
            none = models.addAction("No models found")
            none.setEnabled(False)
        for name in s.models:
            a = models.addAction(name)
            a.setCheckable(True)
            a.setChecked(name == s.model_name)
            group.addAction(a)
            path = f"{s.models_root.rstrip(chr(92))}\\{name}"
            a.triggered.connect(lambda _=False, p=path: self.model_selected.emit(p))

        devices = self._sub("Device")
        group = QActionGroup(devices)
        for dev, label in (("NPU", "NPU — fastest, lowest power"), ("GPU", "GPU"), ("CPU", "CPU")):
            a = devices.addAction(label)
            a.setCheckable(True)
            a.setChecked(dev == s.device)
            group.addAction(a)
            a.triggered.connect(lambda _=False, d=dev: self.device_selected.emit(d))

        mics = self._sub("Microphone")
        group = QActionGroup(mics)
        for name in [None] + s.microphones:
            a = mics.addAction(name or "System default")
            a.setCheckable(True)
            a.setChecked(name == s.mic)
            group.addAction(a)
            a.triggered.connect(lambda _=False, n=name: self.mic_selected.emit(n))

        langs = self._sub("Language")
        group = QActionGroup(langs)
        for code, label in LANGUAGES:
            a = langs.addAction(label)
            a.setCheckable(True)
            a.setChecked(code == s.language)
            group.addAction(a)
            a.triggered.connect(lambda _=False, c=code: self.language_selected.emit(c))

        lead = m.addAction("Leading space")
        lead.setCheckable(True)
        lead.setChecked(s.leading_space)
        lead.toggled.connect(self.leading_space_toggled.emit)

        m.addSeparator()
        settings = m.addAction("Settings…" if self.managed else "Open config")
        settings.triggered.connect(self.settings_requested.emit)
        debug = m.addAction("Debug: save audio")
        debug.setCheckable(True)
        debug.setChecked(s.debug_audio)
        debug.toggled.connect(self.debug_audio_toggled.emit)
        m.addSeparator()
        quit_ = m.addAction("Quit")
        quit_.triggered.connect(self.quit_requested.emit)
