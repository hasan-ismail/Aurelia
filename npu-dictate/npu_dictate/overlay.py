# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The overlay pill (SPEC §5.8, §10): loading splash, Ready, live transcript, notices, errors.

Everything is painted by hand from theme.py so the ice and Jellyfish looks share one layout.
It must never take keyboard focus from the window being dictated into — in any state, including
while it is clicked or dragged — so it is a non-activating tool window at both the Qt and the
Win32 level, and it answers WM_MOUSEACTIVATE with MA_NOACTIVATE.
"""
from __future__ import annotations

import ctypes
import logging
import math
import time
from enum import Enum

import numpy as np
from PySide6.QtCore import QElapsedTimer, QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QCursor, QFontMetricsF, QGuiApplication, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QTextCharFormat, QTextLayout)
from PySide6.QtWidgets import QWidget

from . import icons, theme, win32
from .jellyfish import JellyField

log = logging.getLogger(__name__)


class Mode(Enum):
    HIDDEN = "hidden"
    LOADING = "loading"
    READY = "ready"
    LIVE = "live"
    ERROR = "error"


class Activity(Enum):
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    FINISHING = "finishing"


class Notice(Enum):
    NONE = "none"
    PAUSED = "paused"          # target window lost (warn)
    MODIFIERS = "modifiers"    # waiting for Ctrl/Alt/… to be released (warn)
    BLOCKED = "blocked"        # can't type there at all (error)


def _box_blur(a: np.ndarray, r: int, axis: int) -> np.ndarray:
    if r <= 0:
        return a
    pad = [(0, 0), (0, 0)]
    pad[axis] = (r + 1, r)
    c = np.cumsum(np.pad(a, pad, mode="constant"), axis=axis, dtype=np.float64)
    n = a.shape[axis]
    hi = np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
    lo = np.take(c, np.arange(0, n), axis=axis)
    return ((hi - lo) / (2 * r + 1)).astype(np.float32)


class Overlay(QWidget):
    close_clicked = Signal()
    moved = Signal(str, int, int)   # screen key ("2560x1600"), x, y relative to that screen's work area

    def __init__(self, palette: theme.Palette, metrics: theme.Metrics = theme.METRICS) -> None:
        super().__init__(None)
        self.m = metrics
        self.p = palette
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setWindowTitle(theme.TITLE)
        g = self.m.glow_margin
        self.setFixedSize(QSize(self.m.width + 2 * g, self.m.height + 2 * g))
        self._body = QRectF(g, g, self.m.width, self.m.height)

        self._f_title = theme.font("title")
        self._f_status = theme.font("status")
        self._f_text = theme.font("transcript")
        self._fm_status = QFontMetricsF(self._f_status)

        # state
        self.mode = Mode.HIDDEN
        self.activity = Activity.LISTENING
        self.notice = Notice.NONE
        self.notice_text = ""
        self.loading_since = 0.0
        self.model_label = ""
        self.first_compile = False
        self.recording = False
        self.error_text = ""
        self.error_detail = ""
        self.hint = ""
        self.committed = ""
        self.pending = ""
        self._level = 0.0          # smoothed
        self._target_level = 0.0
        self._ready_t0 = 0.0
        self._hover_close = False
        self._press_close = False
        self._drag_from: QPoint | None = None
        self._dragged = False
        self._layout_cache: tuple | None = None
        self._glow_cache: dict = {}

        self._jelly = JellyField(theme.JELLY_COUNT)
        self._jelly.resize(self._body.width(), self._body.height())
        self._clock = QElapsedTimer()
        self._clock.start()
        self._last_tick = 0.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(self.m.frame_ms)
        self._anim_timer.timeout.connect(self._tick)
        self._second_timer = QTimer(self)   # seconds counter, also when animations are off
        self._second_timer.setInterval(250)
        self._second_timer.timeout.connect(self.update)
        self._ready_timer = QTimer(self)
        self._ready_timer.setSingleShot(True)
        self._ready_then = None
        self._ready_timer.timeout.connect(self._ready_done)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.finished.connect(self._fade_finished)
        self._fading_out = False
        self._native_ready = False

    # ------------------------------------------------------------------------------------------
    # public API (Qt main thread)
    # ------------------------------------------------------------------------------------------

    def set_palette(self, palette: theme.Palette) -> None:
        if palette != self.p:
            self.p = palette
            self._glow_cache.clear()
            self._update_animation()
            self.update()

    def show_loading(self, model_label: str, first_compile: bool, recording: bool, hint: str = "") -> None:
        if self.mode != Mode.LOADING:
            self.loading_since = time.monotonic()
        self.mode = Mode.LOADING
        self.model_label = model_label
        self.first_compile = first_compile
        self.recording = recording
        self.hint = hint
        self._ready_timer.stop()
        self._appear()

    def show_ready(self, hold_ms: int, then=None) -> None:
        """Checkmark + "Ready" for hold_ms, then call `then` (e.g. fade out, or go live)."""
        self.mode = Mode.READY
        self._ready_t0 = self._now()
        self._ready_then = then
        self._ready_timer.start(hold_ms)
        self._appear()

    def show_live(self, hint: str = "") -> None:
        self.mode = Mode.LIVE
        self.activity = Activity.LISTENING
        self.hint = hint
        self._ready_timer.stop()
        self._appear()

    def show_error(self, message: str, detail: str = "") -> None:
        self.mode = Mode.ERROR
        self.error_text = message
        self.error_detail = detail
        self._ready_timer.stop()
        self._appear()

    def set_activity(self, activity: Activity) -> None:
        if activity != self.activity:
            self.activity = activity
            self.update()

    def set_notice(self, notice: Notice, text: str = "") -> None:
        if (notice, text) != (self.notice, self.notice_text):
            self.notice, self.notice_text = notice, text
            self.update()   # the glow cache is keyed by colour, so warn/error glows are reused

    def set_text(self, committed: str, pending: str) -> None:
        committed = committed[-self.m.max_display_chars:].strip()
        pending = pending.strip()
        if (committed, pending) != (self.committed, self.pending):
            self.committed, self.pending = committed, pending
            self._layout_cache = None
            self.update()

    def clear_text(self) -> None:
        self.set_text("", "")

    def set_level(self, level: float) -> None:
        self._target_level = max(0.0, min(1.0, level))
        if not self._anim_timer.isActive():
            self._level = self._target_level
            self.update()

    def hide_animated(self, duration_ms: int | None = None) -> None:
        if not self.isVisible() or self._fading_out:
            return
        duration = self.m.fade_out_ms if duration_ms is None else duration_ms
        self._ready_timer.stop()
        if not win32.animations_enabled() or duration <= 0:
            self._finish_hide()
            return
        self._fading_out = True
        self._fade.stop()
        self._fade.setDuration(duration)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.start()

    def place(self, saved: dict | None) -> None:
        """Bottom-center of the monitor under the mouse, or where the user last dragged it there."""
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        key = self.screen_key(screen)
        if saved and key in saved:
            x, y = saved[key]
            pos = QPoint(area.left() + x, area.top() + y)
        else:
            pos = QPoint(area.center().x() - self.width() // 2,
                         area.bottom() - self.m.bottom_margin - self.m.height - self.m.glow_margin)
        # Keep the pill itself on screen even if resolution or scaling changed since it was saved.
        g = self.m.glow_margin
        pos.setX(min(max(pos.x(), area.left() - g), area.right() - self.width() + g))
        pos.setY(min(max(pos.y(), area.top() - g), area.bottom() - self.height() + g))
        self.move(pos)

    @staticmethod
    def screen_key(screen) -> str:
        geo = screen.geometry()
        return f"{geo.width()}x{geo.height()}"

    # ------------------------------------------------------------------------------------------
    # show / hide / never take focus
    # ------------------------------------------------------------------------------------------

    def _appear(self) -> None:
        self._fading_out = False
        if not self.isVisible():
            self._ensure_native()
            if win32.animations_enabled():
                self.setWindowOpacity(0.0)
                self.show()
                self._fade.stop()
                self._fade.setDuration(self.m.fade_in_ms)
                self._fade.setStartValue(0.0)
                self._fade.setEndValue(1.0)
                self._fade.start()
            else:
                self.setWindowOpacity(1.0)
                self.show()
            self._apply_native_styles()
        elif self._fade.state() == QPropertyAnimation.State.Running:
            self._fade.stop()
            self.setWindowOpacity(1.0)
        else:
            self.setWindowOpacity(1.0)
        self._update_animation()
        self.update()

    def _ensure_native(self) -> None:
        if not self._native_ready:
            self.winId()  # create the HWND now, so its ex-styles are right before it is ever shown
            self._apply_native_styles()
            self._native_ready = True

    def _apply_native_styles(self) -> None:
        try:
            win32.set_noactivate_toolwindow(int(self.winId()))
        except Exception:
            log.exception("setting WS_EX_NOACTIVATE failed")

    def nativeEvent(self, event_type, message):  # noqa: N802 (Qt name)
        try:
            if event_type == b"windows_generic_MSG" or event_type == "windows_generic_MSG":
                msg = win32.MSG.from_address(int(message))
                if msg.message == win32.WM_MOUSEACTIVATE:
                    return True, win32.MA_NOACTIVATE
        except Exception:
            pass
        return super().nativeEvent(event_type, message)

    def _fade_finished(self) -> None:
        if self._fading_out:
            self._finish_hide()

    def _finish_hide(self) -> None:
        self._fading_out = False
        self.hide()
        self.setWindowOpacity(1.0)
        self.mode = Mode.HIDDEN
        self.notice, self.notice_text = Notice.NONE, ""
        self._update_animation()

    def _ready_done(self) -> None:
        then, self._ready_then = self._ready_then, None
        if then:
            then()

    # ------------------------------------------------------------------------------------------
    # animation
    # ------------------------------------------------------------------------------------------

    def _now(self) -> float:
        return self._clock.elapsed() / 1000.0

    def _update_animation(self) -> None:
        visible = self.isVisible() and self.mode != Mode.HIDDEN
        animate = visible and win32.animations_enabled() and (
            self.p.jellyfish or self.mode in (Mode.LOADING, Mode.READY, Mode.LIVE))
        if animate and not self._anim_timer.isActive():
            self._last_tick = self._now()
            self._anim_timer.start()
        elif not animate and self._anim_timer.isActive():
            self._anim_timer.stop()
        if visible and self.mode == Mode.LOADING:
            self._second_timer.start()
        else:
            self._second_timer.stop()

    def _tick(self) -> None:
        now = self._now()
        dt, self._last_tick = now - self._last_tick, now
        if self.p.jellyfish:
            self._jelly.step(dt)
        # Meter: quick to rise, slow to fall, so it reads as a voice rather than flicker.
        k = 0.55 if self._target_level > self._level else 0.12
        self._level += (self._target_level - self._level) * k
        self.update()

    # ------------------------------------------------------------------------------------------
    # mouse: drag anywhere, ✕ to close — without ever activating
    # ------------------------------------------------------------------------------------------

    def _close_rect(self) -> QRectF:
        s = self.m.close
        return QRectF(self._body.right() - self.m.pad_x - s + 3, self._body.top() + self.m.pad_top + 1, s, s)

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self._close_rect().adjusted(-4, -4, 4, 4).contains(e.position()):
            self._press_close = True
        else:
            self._drag_from = e.globalPosition().toPoint() - self.pos()
            self._dragged = False
        self.update()

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        # Qt's default turns the second click into another press, i.e. a second ✕. Ignore it.
        e.accept()

    def mouseMoveEvent(self, e):  # noqa: N802
        hover = self._close_rect().adjusted(-4, -4, 4, 4).contains(e.position())
        if hover != self._hover_close:
            self._hover_close = hover
            self.update()
        if self._drag_from is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_from)
            self._dragged = True

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._press_close:
            self._press_close = False
            if self._close_rect().adjusted(-4, -4, 4, 4).contains(e.position()):
                self.close_clicked.emit()
        elif self._drag_from is not None and self._dragged:
            screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
            area = screen.availableGeometry()
            self.moved.emit(self.screen_key(screen), self.x() - area.left(), self.y() - area.top())
        self._drag_from = None
        self._dragged = False
        self.update()

    def leaveEvent(self, e):  # noqa: N802
        if self._hover_close:
            self._hover_close = False
            self.update()

    # ------------------------------------------------------------------------------------------
    # painting
    # ------------------------------------------------------------------------------------------

    def _edge_color(self) -> tuple:
        if self.mode == Mode.ERROR or self.notice == Notice.BLOCKED:
            return self.p.error
        if self.notice in (Notice.PAUSED, Notice.MODIFIERS):
            return self.p.warn
        return None

    def _glow_image(self) -> QImage:
        state = self._edge_color()
        color = theme.with_alpha(state, 0.16) if state else self.p.glow
        key = (color, self.p.radius)
        img = self._glow_cache.get(key)
        if img is not None:
            return img
        w, h = self.width(), self.height()
        base = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        base.fill(Qt.GlobalColor.transparent)
        q = QPainter(base)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(255, 255, 255))
        q.drawRoundedRect(self._body, self.p.radius, self.p.radius)
        q.end()
        alpha = np.frombuffer(base.constBits(), np.uint8).reshape(h, w, 4)[:, :, 3].astype(np.float32)
        r = max(1, self.m.glow_blur // 3)
        for _ in range(3):   # three box blurs ≈ a Gaussian
            alpha = _box_blur(_box_blur(alpha, r, 1), r, 0)
        a = np.clip(alpha * (color[3] / 255.0), 0, 255)
        out = np.empty((h, w, 4), np.uint8)
        out[:, :, 0] = (a * color[2] / 255).astype(np.uint8)   # premultiplied BGRA
        out[:, :, 1] = (a * color[1] / 255).astype(np.uint8)
        out[:, :, 2] = (a * color[0] / 255).astype(np.uint8)
        out[:, :, 3] = a.astype(np.uint8)
        img = QImage(out.data, w, h, w * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
        # The pill is translucent: don't let the glow tint its inside.
        q = QPainter(img)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(0, 0, 0))
        q.drawRoundedRect(self._body, self.p.radius, self.p.radius)
        q.end()
        self._glow_cache[key] = img   # a handful of entries at most: normal / warn / error, + masks
        return img

    def paintEvent(self, _event):  # noqa: N802
        if self.mode == Mode.HIDDEN:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        pal, m, body = self.p, self.m, self._body
        q = theme.qcolor

        p.drawImage(0, 0, self._glow_image())

        shape = QPainterPath()
        shape.addRoundedRect(body, pal.radius, pal.radius)
        grad = QLinearGradient(body.topLeft(), body.bottomLeft())
        grad.setColorAt(0.0, q(pal.bg))
        grad.setColorAt(1.0, q(pal.bg_bottom))
        p.fillPath(shape, QBrush(grad))

        if pal.jellyfish:
            self._paint_jellyfish(p, shape)

        # Faint highlight along the top edge: light catching the rim of the glass.
        hl = QLinearGradient(body.left(), 0, body.right(), 0)
        edge = self._edge_color() or pal.bg_edge
        hl.setColorAt(0.0, q(theme.with_alpha(edge, 0.0)))
        hl.setColorAt(0.5, q(theme.with_alpha(edge, min(1.0, edge[3] / 255 * 1.6))))
        hl.setColorAt(1.0, q(theme.with_alpha(edge, 0.0)))
        p.setPen(QPen(QBrush(hl), 1.0))
        r = pal.radius
        p.drawLine(QPointF(body.left() + r, body.top() + 1.5), QPointF(body.right() - r, body.top() + 1.5))

        border = theme.with_alpha(edge, 0.55) if self._edge_color() else pal.bg_edge
        p.setPen(QPen(q(border), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(body.adjusted(0.5, 0.5, -0.5, -0.5), r, r)

        self._paint_header(p)
        if self.mode == Mode.LOADING:
            self._paint_loading(p)
        elif self.mode == Mode.READY:
            self._paint_ready(p)
        elif self.mode == Mode.ERROR:
            self._paint_error(p)
        else:
            self._paint_live(p)
        p.end()

    # -- jellyfish layer --------------------------------------------------------------------------

    def _text_mask(self, w: int, h: int, dpr: float, with_meter: bool) -> QImage:
        """Alpha mask over the pill: full strength around the meter and edges, faint (but never
        gone) under the title and the text, blurred so there is no visible edge anywhere."""
        key = ("mask", w, h, dpr, with_meter)
        cached = self._glow_cache.get(key)
        if cached is not None:
            return cached
        mask = np.full((h, w), 255.0, dtype=np.float32)
        ox, oy = self._body.left(), self._body.top()
        text = self._content_rect(with_meter).adjusted(-6, -2, 6, 2)
        top = self._body.top() + self.m.pad_top - 2
        title = QRectF(self._body.left() + self.m.pad_x, top, 150, self.m.header_h + 4)
        status = QRectF(self._body.right() - 150, top, 150 - self.m.pad_x + 6, self.m.header_h + 4)
        for rect, keep in ((status, 0.45), (text, 0.28), (title, 0.28)):
            x0, y0 = int((rect.left() - ox) * dpr), int((rect.top() - oy) * dpr)
            x1, y1 = int((rect.right() - ox) * dpr), int((rect.bottom() - oy) * dpr)
            mask[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = 255 * keep
        r = max(1, int(7 * dpr))
        for _ in range(3):
            mask = _box_blur(_box_blur(mask, r, 1), r, 0)
        a = np.clip(mask, 0, 255).astype(np.uint8)
        rgba = np.zeros((h, w, 4), np.uint8)
        rgba[:, :, 3] = a                      # premultiplied black: only alpha matters for DestinationIn
        img = QImage(rgba.data, w, h, w * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
        img.setDevicePixelRatio(dpr)
        self._glow_cache[key] = img
        return img

    def _paint_jellyfish(self, p: QPainter, shape: QPainterPath) -> None:
        body = self._body
        dpr = self.devicePixelRatioF()
        w, h = max(1, int(body.width() * dpr)), max(1, int(body.height() * dpr))
        layer = getattr(self, "_jelly_layer", None)
        if layer is None or layer.width() != w or layer.height() != h:
            layer = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
            layer.setDevicePixelRatio(dpr)
            self._jelly_layer = layer
        layer.fill(Qt.GlobalColor.transparent)
        lp = QPainter(layer)
        lp.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._jelly.paint(lp, QPointF(0, 0), theme.qcolor(self.p.ice), theme.JELLY_ALPHA)
        lp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        lp.drawImage(0, 0, self._text_mask(w, h, dpr, self.mode == Mode.LIVE or self.recording))
        lp.end()
        p.save()
        p.setClipPath(shape)
        p.drawImage(body.topLeft(), layer)
        p.restore()

    # -- header ---------------------------------------------------------------------------------

    def _paint_header(self, p: QPainter) -> None:
        pal, m, body = self.p, self.m, self._body
        q = theme.qcolor
        top = body.top() + m.pad_top
        mark = QRectF(body.left() + m.pad_x, top + (m.header_h - m.mark_size) / 2, m.mark_size, m.mark_size)
        icons.draw_mark(p, mark, pal)
        p.setFont(self._f_title)
        p.setPen(q(pal.frost))
        p.drawText(QRectF(mark.right() + 7, top, 200, m.header_h),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, theme.TITLE)

        # ✕
        cr = self._close_rect()
        if self._hover_close or self._press_close:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(q(theme.with_alpha(pal.glacier, 0.45 if self._press_close else 0.28)))
            p.drawEllipse(cr.adjusted(-3, -3, 3, 3))
        c = cr.center()
        d = 3.6
        p.setPen(QPen(q(pal.frost if self._hover_close else pal.mist), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(c.x() - d, c.y() - d), QPointF(c.x() + d, c.y() + d))
        p.drawLine(QPointF(c.x() - d, c.y() + d), QPointF(c.x() + d, c.y() - d))

        # status dot + word, right-aligned before the ✕
        color, word, pulse = self._status()
        if color is None:
            return
        dot_x = cr.left() - 14 - m.dot
        dot = QRectF(dot_x, top + (m.header_h - m.dot) / 2, m.dot, m.dot)
        alpha = 1.0
        if pulse and win32.animations_enabled():
            alpha = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(self._now() * 2 * math.pi / 2.4))
        if self.activity == Activity.TRANSCRIBING and self.mode == Mode.LIVE and self.notice == Notice.NONE:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(q(theme.with_alpha(color, 0.22)))
            p.drawEllipse(dot.adjusted(-3.5, -3.5, 3.5, 3.5))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(q(theme.with_alpha(color, alpha * color[3] / 255)))
        p.drawEllipse(dot)
        if word:
            p.setFont(self._f_status)
            p.setPen(q(pal.mist))
            w = self._fm_status.horizontalAdvance(word)
            p.drawText(QRectF(dot.left() - 8 - w, top, w + 1, m.header_h),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, word)

    def _status(self):
        pal = self.p
        if self.mode == Mode.LOADING:
            return pal.ice, "Recording" if self.recording else "", True
        if self.mode == Mode.READY:
            return pal.ready, "", False
        if self.mode == Mode.ERROR:
            return pal.error, "Error", False
        if self.notice == Notice.BLOCKED:
            return pal.error, "Can't type", False
        if self.notice in (Notice.PAUSED, Notice.MODIFIERS):
            return pal.warn, "Paused", False
        if self.activity == Activity.FINISHING:
            return pal.glacier, "Finishing", False
        if self.activity == Activity.TRANSCRIBING:
            return pal.glacier, "Transcribing", False
        return pal.ice, "Listening", True

    # -- bodies --------------------------------------------------------------------------------

    def _content_rect(self, with_meter: bool) -> QRectF:
        m, body = self.m, self._body
        top = body.top() + m.pad_top + m.header_h + 8
        left = body.left() + m.pad_x + ((m.meter_w + m.text_left_gap) if with_meter else 0)
        return QRectF(left, top, body.right() - m.pad_x - left, body.bottom() - 10 - top)

    def _paint_meter(self, p: QPainter) -> None:
        m, body, pal = self.m, self._body, self.p
        q = theme.qcolor
        box = QRectF(body.left() + m.pad_x, body.top() + m.pad_top + m.header_h + 10, m.meter_w, body.height() - m.pad_top - m.header_h - 22)
        n = m.meter_bars
        gap = 2.5
        bw = (box.width() - gap * (n - 1)) / n
        shape = (0.55, 0.8, 1.0, 0.8, 0.55)
        t = self._now()
        for i in range(n):
            wobble = 0.82 + 0.18 * math.sin(t * 9.0 + i * 1.7) if win32.animations_enabled() else 1.0
            level = self._level * shape[i % len(shape)] * wobble
            h = max(bw, box.height() * (0.10 + 0.90 * level))
            x = box.left() + i * (bw + gap)
            y = box.center().y() - h / 2
            alpha = 0.45 + 0.55 * min(1.0, self._level * 1.6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(q(theme.with_alpha(pal.ice, alpha)))
            p.drawRoundedRect(QRectF(x, y, bw, h), bw / 2, bw / 2)

    def _paint_shimmer(self, p: QPainter, rect: QRectF) -> None:
        pal = self.p
        q = theme.qcolor
        h = self.m.shimmer_h
        track = QRectF(rect.left(), rect.bottom() - h, rect.width(), h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(q(theme.with_alpha(pal.glacier, 0.30)))
        p.drawRoundedRect(track, h / 2, h / 2)
        # a frosted top line on the track
        p.setBrush(q(theme.with_alpha(pal.frost, 0.10)))
        p.drawRoundedRect(QRectF(track.left(), track.top(), track.width(), 1), 0.5, 0.5)
        if win32.animations_enabled():
            period = self.m.shimmer_period_s
            u = (self._now() % period) / period
            u = 0.5 - 0.5 * math.cos(u * math.pi)      # ease in and out of each sweep
            span = track.width() * 0.38
            x = track.left() - span + (track.width() + span) * u
            sweep = QLinearGradient(x, 0, x + span, 0)
            sweep.setColorAt(0.0, q(theme.with_alpha(pal.ice, 0.0)))
            sweep.setColorAt(0.5, q(theme.with_alpha(pal.ice, 0.95)))
            sweep.setColorAt(1.0, q(theme.with_alpha(pal.ice, 0.0)))
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(track, h / 2, h / 2)
            p.setClipPath(clip)
            p.fillRect(QRectF(x, track.top(), span, h), QBrush(sweep))
            p.restore()
        else:  # reduced motion: a still, softly lit track
            p.setBrush(q(theme.with_alpha(pal.ice, 0.55)))
            p.drawRoundedRect(QRectF(track.left(), track.top(), track.width() * 0.35, h), h / 2, h / 2)

    def _paint_loading(self, p: QPainter) -> None:
        pal = self.p
        q = theme.qcolor
        if self.recording:
            self._paint_meter(p)
        rect = self._content_rect(self.recording)
        seconds = int(time.monotonic() - self.loading_since)
        p.setFont(self._f_status)
        p.setPen(q(pal.frost))
        p.drawText(QRectF(rect.left(), rect.top(), rect.width(), 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f"Loading model… {seconds}s")
        if self.recording:
            sub = "Keep talking — nothing will be lost"
        elif self.first_compile:
            sub = "First-time NPU compile — can take ~40s"
        else:
            sub = self.model_label
        p.setPen(q(pal.mist))
        p.drawText(QRectF(rect.left(), rect.top() + 17, rect.width(), 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   self._fm_status.elidedText(sub, Qt.TextElideMode.ElideRight, rect.width()))
        self._paint_shimmer(p, rect.adjusted(0, 0, 0, 2))

    def _paint_ready(self, p: QPainter) -> None:
        pal = self.p
        q = theme.qcolor
        rect = self._content_rect(False)
        cy = rect.top() + 15
        # The check draws itself in over a quarter second.
        k = 1.0
        if win32.animations_enabled():
            k = min(1.0, (self._now() - self._ready_t0) / 0.26)
        pts = [QPointF(rect.left() + 1, cy), QPointF(rect.left() + 6, cy + 5), QPointF(rect.left() + 15, cy - 6)]
        seg1 = math.dist((pts[0].x(), pts[0].y()), (pts[1].x(), pts[1].y()))
        seg2 = math.dist((pts[1].x(), pts[1].y()), (pts[2].x(), pts[2].y()))
        drawn = (seg1 + seg2) * k
        path = QPainterPath(pts[0])
        if drawn <= seg1:
            f = drawn / seg1
            path.lineTo(pts[0] + (pts[1] - pts[0]) * f)
        else:
            path.lineTo(pts[1])
            f = (drawn - seg1) / seg2
            path.lineTo(pts[1] + (pts[2] - pts[1]) * f)
        p.setPen(QPen(q(pal.ready), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.setFont(self._f_text)
        p.setPen(q(pal.frost))
        p.drawText(QRectF(rect.left() + 24, cy - 10, rect.width() - 24, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Ready")
        if self.model_label:
            p.setFont(self._f_status)
            p.setPen(q(pal.mist))
            p.drawText(QRectF(rect.left() + 24, cy + 9, rect.width() - 24, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       self._fm_status.elidedText(self.model_label, Qt.TextElideMode.ElideRight, rect.width() - 24))

    def _paint_error(self, p: QPainter) -> None:
        pal = self.p
        q = theme.qcolor
        rect = self._content_rect(False)
        p.setFont(self._f_text)
        p.setPen(q(pal.frost))
        fm = QFontMetricsF(self._f_text)
        p.drawText(QRectF(rect.left(), rect.top(), rect.width(), 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(self.error_text, Qt.TextElideMode.ElideRight, rect.width()))
        if self.error_detail:
            p.setFont(self._f_status)
            p.setPen(q(pal.mist))
            p.drawText(QRectF(rect.left(), rect.top() + 21, rect.width(), 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       self._fm_status.elidedText(self.error_detail, Qt.TextElideMode.ElideRight, rect.width()))

    def _paint_live(self, p: QPainter) -> None:
        pal, m = self.p, self.m
        q = theme.qcolor
        self._paint_meter(p)
        rect = self._content_rect(True)
        p.setFont(self._f_text)
        if self.notice != Notice.NONE:
            color = pal.error if self.notice == Notice.BLOCKED else pal.warn
            p.setPen(q(color))
            fm = QFontMetricsF(self._f_status)
            p.setFont(self._f_status)
            p.drawText(QRectF(rect.left(), rect.top(), rect.width(), m.line_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(self.notice_text, Qt.TextElideMode.ElideRight, rect.width()))
            self._draw_transcript(p, QRectF(rect.left(), rect.top() + m.line_h, rect.width(), m.line_h), max_lines=1)
            return
        if not self.committed and not self.pending:
            p.setFont(self._f_text)
            p.setPen(q(pal.mist))
            p.drawText(QRectF(rect.left(), rect.top(), rect.width(), m.line_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       "Finishing…" if self.activity == Activity.FINISHING else "Start talking…")
            if self.hint:
                p.setFont(self._f_status)
                p.setPen(q(theme.with_alpha(pal.mist, 0.75)))
                p.drawText(QRectF(rect.left(), rect.top() + m.line_h, rect.width(), m.line_h),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.hint)
            return
        self._draw_transcript(p, QRectF(rect.left(), rect.top(), rect.width(), 2 * m.line_h), max_lines=2)

    # -- transcript: newest words always visible, older ones elided on the left -----------------

    def _layout(self, text: str, split: int, width: float) -> tuple[QTextLayout, list]:
        layout = QTextLayout(text, self._f_text)
        frost, mist = QTextCharFormat(), QTextCharFormat()
        frost.setForeground(theme.qcolor(self.p.frost))
        mist.setForeground(theme.qcolor(self.p.mist))
        ranges = []
        for start, length, fmt in ((0, split, frost), (split, len(text) - split, mist)):
            if length > 0:
                r = QTextLayout.FormatRange()
                r.start, r.length, r.format = start, length, fmt
                ranges.append(r)
        layout.setFormats(ranges)
        lines = []
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            lines.append(line)
        layout.endLayout()
        return layout, lines

    def _build_visible(self, tokens: list[tuple[str, bool]], first: int, width: float) -> tuple[QTextLayout, list]:
        """Lay out tokens[first:], prefixed with "…" when earlier words are cut off."""
        shown = tokens[first:]
        committed = " ".join(w for w, c in shown if c)
        pending = " ".join(w for w, c in shown if not c)
        prefix = "…" if first > 0 else ""
        text = prefix + committed + (" " if committed and pending else "") + pending
        split = len(prefix) + len(committed) if committed else 0
        return self._layout(text, split, width)

    def _elide_chars(self, width: float, max_lines: int) -> tuple[QTextLayout, list]:
        """Newest characters that fit in max_lines behind a "…" (binary search on the cut)."""
        full = self.committed + (" " if self.committed and self.pending else "") + self.pending
        split = len(self.committed)
        lo, hi = 0, len(full)
        while lo < hi:
            mid = (lo + hi) // 2
            _, lines = self._layout("…" + full[mid:], max(0, split - mid) + 1, width)
            if len(lines) <= max_lines:
                hi = mid
            else:
                lo = mid + 1
        return self._layout("…" + full[lo:], max(0, split - lo) + 1 if split > lo else 0, width)

    def _draw_transcript(self, p: QPainter, rect: QRectF, max_lines: int) -> None:
        key = (self.committed, self.pending, rect.width(), max_lines, self.p.frost, self.p.mist)
        if self._layout_cache is None or self._layout_cache[0] != key:
            tokens = [(w, True) for w in self.committed.split()] + [(w, False) for w in self.pending.split()]
            layout, lines = self._build_visible(tokens, 0, rect.width())
            fm = QFontMetricsF(self._f_text)
            if len(lines) > max_lines and any(fm.horizontalAdvance(w) > rect.width() for w, _ in tokens):
                # A "word" wider than the line — Chinese or Japanese, which have no spaces to cut
                # at. Dropping whole words would drop whole sentences, so cut by character.
                layout, lines = self._elide_chars(rect.width(), max_lines)
            elif len(lines) > max_lines:
                # Estimate the first visible word from where the last `max_lines` lines begin,
                # then step forward a word at a time until the rest fits behind the "…".
                start_char = lines[len(lines) - max_lines].textStart()
                first, chars = 0, 0
                while first < len(tokens) and chars + len(tokens[first][0]) < start_char:
                    chars += len(tokens[first][0]) + 1
                    first += 1
                first = max(1, first)
                layout, lines = self._build_visible(tokens, first, rect.width())
                while len(lines) > max_lines and first < len(tokens) - 1:
                    first += 1
                    layout, lines = self._build_visible(tokens, first, rect.width())
                if len(lines) > max_lines or first >= len(tokens):
                    # One word too long to fit — typically Chinese or Japanese, which have no
                    # spaces to cut at. Elide character by character instead.
                    layout, lines = self._elide_chars(rect.width(), max_lines)
            self._layout_cache = (key, layout, lines)
        _, layout, lines = self._layout_cache
        lh = self.m.line_h
        for i, line in enumerate(lines[:max_lines]):
            y = rect.top() + i * lh + (lh - line.height()) / 2
            line.draw(p, QPointF(rect.left(), y - line.y()))
