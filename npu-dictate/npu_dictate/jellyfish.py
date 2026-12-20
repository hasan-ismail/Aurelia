# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Jellyfish drifting upward behind the overlay: a QPainter port of Aurelia's JellyfishLayer.

Same animal as Aurelia's flyout (Aurelia/Controls/JellyfishLayer.cs): a domed bell with ribs, a
pair of flared veils, wide ribbon arms that undulate and taper, and fine trailing tentacles —
all vector geometry, no artwork. Kept faithful so the two look like one product.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient


@dataclass
class _Medusa:
    x: float = 0.0
    y: float = 0.0
    scale: float = 1.0
    speed: float = 10.0
    sway_amp: float = 5.0
    sway_freq: float = 0.15
    pulse_freq: float = 0.4
    phase: float = 0.0
    alpha: float = 0.6
    lean: float = 0.0


class JellyField:
    def __init__(self, max_count: int = 4, seed: int | None = None) -> None:
        self.max_count = max_count
        self._rng = random.Random(seed)
        self._medusae: list[_Medusa] = []
        self._w = self._h = 0.0
        self.time = 0.0

    def resize(self, w: float, h: float) -> None:
        if (w, h) == (self._w, self._h):
            return
        self._w, self._h = w, h
        self._populate()

    def _populate(self) -> None:
        self._medusae.clear()
        w, h = self._w, self._h
        if w <= 0 or h <= 0:
            return
        fit = min(max(h / 105.0, 0.28), 1.3)
        count = min(max(round(w / 85.0), 1), self.max_count)
        for _ in range(count):
            bh = 13 * fit
            m = _Medusa(
                y=-bh * 0.8 + self._rng.random() * (h + bh * 3),
                scale=fit * (0.78 + self._rng.random() * 0.5),
                speed=7 + self._rng.random() * 10,
                sway_amp=3 + self._rng.random() * 7,
                sway_freq=0.10 + self._rng.random() * 0.16,
                pulse_freq=0.30 + self._rng.random() * 0.22,
                phase=self._rng.random() * math.pi * 2,
                alpha=0.50 + self._rng.random() * 0.30,
                lean=(self._rng.random() - 0.5) * 0.5,
            )
            m.x = self._random_x(m)
            self._medusae.append(m)

    def _random_x(self, m: _Medusa) -> float:
        # Keep the whole bell clear of the sides: horizontally they drift but never fade.
        inset = 17 * m.scale * 1.7 + m.sway_amp
        return self._w / 2 if self._w <= inset * 2 else inset + self._rng.random() * (self._w - inset * 2)

    def step(self, dt: float) -> None:
        dt = min(dt, 0.1)  # a hitch or resume from sleep must not teleport everything
        self.time += dt
        for m in self._medusae:
            m.y -= m.speed * dt
            bh = 13 * m.scale
            if m.y < -bh * 0.8:  # recycled once the edge fade has taken it to nothing
                m.y = self._h + bh * 2.2
                m.x = self._random_x(m)

    def paint(self, p: QPainter, origin: QPointF, tint: QColor, alpha_scale: float) -> None:
        p.save()
        p.translate(origin)
        for m in self._medusae:
            self._draw(p, m, tint, alpha_scale)
        p.restore()

    # -- drawing --------------------------------------------------------------------------

    @staticmethod
    def _shade(tint: QColor, alpha: float, lift: float = 0.0) -> QColor:
        mix = lambda c: int(min(255, max(0, c + (255 - c) * lift)))  # noqa: E731  ("lift" = milky core)
        return QColor(mix(tint.red()), mix(tint.green()), mix(tint.blue()), int(min(255, max(0, alpha * 255))))

    def _draw(self, p: QPainter, m: _Medusa, tint: QColor, alpha_scale: float) -> None:
        t = self.time
        pulse = math.sin(t * m.pulse_freq * math.pi * 2 + m.phase)
        sway = math.sin(t * m.sway_freq * math.pi * 2 + m.phase) * m.sway_amp
        cx, cy = m.x + sway, m.y
        bw = 17 * m.scale * (1 + pulse * 0.13)   # squash and stretch: wider bell = flatter bell
        bh = 13 * m.scale * (1 - pulse * 0.17)
        bell_top, bell_bottom = cy - bh * 2.1, cy + bh * 0.5
        fade_in = min(max((self._h - bell_top) / (bh * 3.0), 0), 1)
        fade_out = min(max(bell_bottom / (bh * 3.0), 0), 1)
        a = m.alpha * min(fade_in, fade_out) * alpha_scale
        if a <= 0.01:
            return
        self._veils(p, m, cx, cy, bw, bh, a, tint)
        self._tentacles(p, m, cx, cy, bw, bh, a, tint)
        self._ribbons(p, m, cx, cy, bw, bh, a, tint)
        self._bell(p, m, cx, cy, bw, bh, a, tint)

    def _bell(self, p, m, cx, cy, bw, bh, a, tint) -> None:
        dome = QPainterPath(QPointF(cx - bw, cy))
        dome.cubicTo(QPointF(cx - bw * 1.02, cy - bh * 1.95), QPointF(cx + bw * 1.02, cy - bh * 1.95), QPointF(cx + bw, cy))
        dome.cubicTo(QPointF(cx + bw * 0.52, cy + bh * 0.38), QPointF(cx - bw * 0.52, cy + bh * 0.38), QPointF(cx - bw, cy))
        box = dome.boundingRect()
        grad = QRadialGradient(QPointF(box.left() + box.width() * 0.5, box.top() + box.height() * 0.30),
                               max(box.width() * 0.72, box.height() * 0.85),
                               QPointF(box.left() + box.width() * 0.5, box.top() + box.height() * 0.18))
        grad.setColorAt(0.0, self._shade(tint, a * 1.00, 0.55))
        grad.setColorAt(0.45, self._shade(tint, a * 0.70, 0.20))
        grad.setColorAt(0.80, self._shade(tint, a * 0.30, 0.00))
        grad.setColorAt(1.0, self._shade(tint, 0.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawPath(dome)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(self._shade(tint, a * 0.90, 0.65), max(0.9, 1.6 * m.scale)))
        p.drawPath(dome)
        p.setPen(QPen(self._shade(tint, a * 0.45, 0.35), max(0.6, 1.1 * m.scale)))
        ribs = 5
        for i in range(ribs):
            k = (i + 0.5) / ribs * 2 - 1
            top_x, hem_x = cx + k * bw * 0.34, cx + k * bw * 0.94
            rib = QPainterPath(QPointF(top_x, cy - bh * 1.35))
            rib.cubicTo(QPointF(top_x + (hem_x - top_x) * 0.4, cy - bh * 0.7), QPointF(hem_x, cy - bh * 0.35),
                        QPointF(hem_x, cy + bh * 0.05))
            p.drawPath(rib)

    def _veils(self, p, m, cx, cy, bw, bh, a, tint) -> None:
        wobble = math.sin(self.time * m.sway_freq * math.pi * 2 + m.phase - 0.8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._shade(tint, a * 0.20, 0.25))
        for side in (-1, 1):
            outer = side * bw * (1.55 + wobble * 0.12)
            veil = QPainterPath(QPointF(cx + side * bw * 0.35, cy - bh * 1.1))
            veil.cubicTo(QPointF(cx + outer, cy - bh * 1.1), QPointF(cx + outer * 1.05, cy + bh * 1.4),
                         QPointF(cx + side * bw * 0.75, cy + bh * 2.3))
            veil.cubicTo(QPointF(cx + side * bw * 0.72, cy + bh * 0.7), QPointF(cx + side * bw * 0.62, cy - bh * 0.4),
                         QPointF(cx + side * bw * 0.35, cy - bh * 1.1))
            p.drawPath(veil)

    def _ribbons(self, p, m, cx, cy, bw, bh, a, tint) -> None:
        ribbons, samples = 3, 16
        p.setPen(Qt.PenStyle.NoPen)
        for r in range(ribbons):
            offset = (r - (ribbons - 1) / 2.0) / max(1, (ribbons - 1) / 2.0)
            root_x = cx + offset * bw * 0.45
            length = bh * (2.8 + (r % 2) * 0.9)
            phase = m.phase - r * 0.7
            left, right = [], []
            for i in range(samples):
                u = i / (samples - 1)
                wave = math.sin(self.time * 0.9 * math.pi + phase - u * 3.4)
                x = root_x + wave * bw * 0.55 * u + m.lean * length * u * 0.5
                y = cy + bh * 0.25 + length * u
                half = bw * 0.50 * (1 - u) * (1 - u * 0.25) + bw * 0.08 * math.sin(u * 14 + phase)
                left.append(QPointF(x - half, y))
                right.append(QPointF(x + half, y))
            poly = QPolygonF(left + right[::-1])
            box = poly.boundingRect()
            grad = QLinearGradient(QPointF(0, box.top()), QPointF(0, box.bottom()))
            grad.setColorAt(0.0, self._shade(tint, a * 0.72, 0.30))
            grad.setColorAt(0.40, self._shade(tint, a * 0.38, 0.10))
            grad.setColorAt(0.85, self._shade(tint, 0.0))
            p.setBrush(QBrush(grad))
            p.drawPolygon(poly)

    def _tentacles(self, p, m, cx, cy, bw, bh, a, tint) -> None:
        tentacles, samples = 5, 14
        p.setBrush(Qt.BrushStyle.NoBrush)
        for k in range(tentacles):
            offset = (k - (tentacles - 1) / 2.0) / ((tentacles - 1) / 2.0)
            root_x = cx + offset * bw * 0.85
            length = bh * (3.6 + (k % 3) * 0.9)
            phase = m.phase - k * 0.45
            path = QPainterPath()
            for i in range(samples):
                u = i / (samples - 1)
                wave = math.sin(self.time * 0.8 * math.pi + phase - u * 4.2)
                pt = QPointF(root_x + wave * bw * 0.42 * u + m.lean * length * u * 0.55, cy + bh * 0.2 + length * u)
                path.moveTo(pt) if i == 0 else path.lineTo(pt)
            box = path.boundingRect()
            grad = QLinearGradient(QPointF(0, box.top()), QPointF(0, box.bottom()))
            grad.setColorAt(0.0, self._shade(tint, a * 0.50, 0.15))
            grad.setColorAt(0.45, self._shade(tint, a * 0.28, 0.10))
            grad.setColorAt(0.9, self._shade(tint, 0.0))
            pen = QPen(QBrush(grad), max(0.8, 1.3 * m.scale))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawPath(path)
