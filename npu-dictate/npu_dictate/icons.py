# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The header mark and tray icon, drawn with QPainter so they look identical everywhere.

* Snowflake (ice theme): six arms with short branches, no emoji font involved.
* Jellyfish (Jellyfish theme): a tiny domed bell with trailing tentacles, the same silhouette as
  the animals drifting through the overlay.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient

from . import theme

TRAY_SIZES = (16, 20, 24, 32, 40, 48)  # 100%–300% scaling; 16 and 32 are the spec's two


def draw_snowflake(p: QPainter, center: QPointF, radius: float, color: QColor) -> None:
    """Six arms, each with a pair of branches at 55% and a smaller pair at 80% of its length."""
    pen = QPen(color, max(1.0, radius * 0.14), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    small = radius < 7  # at 16 px a second pair of branches just turns to mush
    for i in range(6):
        a = math.radians(90 + i * 60)
        dx, dy = math.cos(a), -math.sin(a)
        tip = QPointF(center.x() + dx * radius, center.y() + dy * radius)
        p.drawLine(center, tip)
        for at, length in ((0.55, 0.30),) if small else ((0.50, 0.30), (0.78, 0.18)):
            base = QPointF(center.x() + dx * radius * at, center.y() + dy * radius * at)
            for side in (-1, 1):
                b = a + side * math.radians(45)
                p.drawLine(base, QPointF(base.x() + math.cos(b) * radius * length,
                                         base.y() - math.sin(b) * radius * length))
    if not small:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(center, radius * 0.11, radius * 0.11)


def draw_jellyfish_glyph(p: QPainter, rect: QRectF, color: QColor) -> None:
    """A bell over four short tentacles, filling rect (square works best)."""
    w, h = rect.width(), rect.height()
    cx = rect.center().x()
    bell_top = rect.top() + h * 0.06
    bell_bottom = rect.top() + h * 0.52
    bw = w * 0.42

    bell = QPainterPath(QPointF(cx - bw, bell_bottom))
    bell.cubicTo(QPointF(cx - bw * 1.02, bell_top - h * 0.02), QPointF(cx + bw * 1.02, bell_top - h * 0.02),
                 QPointF(cx + bw, bell_bottom))
    bell.cubicTo(QPointF(cx + bw * 0.5, bell_bottom + h * 0.10), QPointF(cx - bw * 0.5, bell_bottom + h * 0.10),
                 QPointF(cx - bw, bell_bottom))

    lit = QColor(color)
    lit = QColor(
        round(lit.red() + (255 - lit.red()) * 0.55),
        round(lit.green() + (255 - lit.green()) * 0.55),
        round(lit.blue() + (255 - lit.blue()) * 0.55),
        color.alpha(),
    )
    fill = QRadialGradient(QPointF(cx, bell_top + h * 0.10), bw * 1.4)
    fill.setColorAt(0.0, lit)
    fill.setColorAt(1.0, color)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(fill)
    p.drawPath(bell)

    pen = QPen(color, max(1.0, w * 0.075), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for i, offset in enumerate((-0.62, -0.21, 0.21, 0.62)):
        x0 = cx + offset * bw
        path = QPainterPath(QPointF(x0, bell_bottom + h * 0.04))
        sway = (w * 0.07) * (1 if i % 2 else -1)
        path.cubicTo(QPointF(x0 + sway, bell_bottom + h * 0.18), QPointF(x0 - sway, bell_bottom + h * 0.30),
                     QPointF(x0 + sway * 0.5, rect.bottom() - h * 0.04))
        p.drawPath(path)


def draw_mark(p: QPainter, rect: QRectF, palette: theme.Palette, color: QColor | None = None) -> None:
    color = color or theme.qcolor(palette.ice)
    if palette.mark == "jellyfish":
        draw_jellyfish_glyph(p, rect, color)
    else:
        draw_snowflake(p, rect.center(), min(rect.width(), rect.height()) / 2 - 0.5, color)


def tray_icon(palette: theme.Palette, dimmed: bool, light_taskbar: bool) -> QIcon:
    """The tray icon at every size Windows asks for; 50% opacity while the model isn't loaded."""
    icon = QIcon()
    color = theme.qcolor(theme.tray_color(palette, light_taskbar))
    for size in TRAY_SIZES:
        img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(0.5 if dimmed else 1.0)
        inset = size * 0.06
        draw_mark(p, QRectF(inset, inset, size - 2 * inset, size - 2 * inset), palette, color)
        p.end()
        icon.addPixmap(QPixmap.fromImage(img))
    return icon


def app_icon(palette: theme.Palette) -> QIcon:
    """A larger icon (window/notifications): the mark on a rounded navy tile."""
    icon = QIcon()
    for size in (32, 48, 64, 128, 256):
        img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tile = QRectF(0, 0, size, size).adjusted(size * 0.04, size * 0.04, -size * 0.04, -size * 0.04)
        grad = QLinearGradient(tile.topLeft(), tile.bottomLeft())
        grad.setColorAt(0, theme.qcolor(theme.with_alpha(palette.bg, 1.0)))
        grad.setColorAt(1, theme.qcolor(theme.with_alpha(palette.bg_bottom, 1.0)))
        p.setPen(QPen(theme.qcolor(palette.bg_edge), max(1.0, size / 64)))
        p.setBrush(grad)
        p.drawRoundedRect(tile, size * 0.22, size * 0.22)
        inner = tile.adjusted(size * 0.2, size * 0.2, -size * 0.2, -size * 0.2)
        draw_mark(p, inner, palette)
        p.end()
        icon.addPixmap(QPixmap.fromImage(img))
    return icon
