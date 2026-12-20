# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Render every overlay state, in both themes, to one PNG contact sheet — without showing a window.

    python tools\\overlay_preview.py [out.png]

Useful for reviewing the design and for README screenshots. Each state is composited over a dark
and a light backdrop, since the pill is translucent.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from npu_dictate import theme  # noqa: E402
from npu_dictate.overlay import Activity, Mode, Notice, Overlay  # noqa: E402

TEXT = ("I am writing this note to test live dictation on the neural processing unit. The words should "
        "appear in the document a moment after I say them")
PENDING = "and nothing should be"


def states():
    yield "Loading (launch, first compile)", dict(mode=Mode.LOADING, first_compile=True, recording=False, loading_since=time.monotonic() - 12)
    yield "Loading (warm cache)", dict(mode=Mode.LOADING, first_compile=False, recording=False, loading_since=time.monotonic() - 2)
    yield "Loading while recording (cold hotkey)", dict(mode=Mode.LOADING, recording=True, loading_since=time.monotonic() - 4, _level=0.6)
    yield "Ready", dict(mode=Mode.READY, _ready_t0=-10)
    yield "Listening (nothing said yet)", dict(mode=Mode.LIVE, activity=Activity.LISTENING, hint="Ctrl + Alt + V or ✕ to finish", _level=0.15)
    yield "Transcribing", dict(mode=Mode.LIVE, activity=Activity.TRANSCRIBING, committed=TEXT, pending=PENDING, _level=0.7)
    yield "Paused — target window lost", dict(mode=Mode.LIVE, activity=Activity.TRANSCRIBING, committed=TEXT, pending=PENDING,
                                             notice=Notice.PAUSED, notice_text="Target window lost — click back into it", _level=0.4)
    yield "Can't type (elevated window)", dict(mode=Mode.LIVE, committed=TEXT, notice=Notice.BLOCKED,
                                              notice_text="Can't type into this window (elevated?)", _level=0.2)
    yield "Error", dict(mode=Mode.ERROR, error_text="NPU load failed — see log", error_detail="Retry from the tray, or switch to GPU")


def render(palette: theme.Palette, fields: dict) -> QImage:
    ov = Overlay(palette)
    ov.model_label = "whisper-base-int8 · NPU"
    for k, v in fields.items():
        setattr(ov, k, v)
    ov._target_level = ov._level
    if palette.jellyfish:
        for _ in range(240):            # let the jellyfish swim into natural positions
            ov._jelly.step(1 / 30)
    img = ov.grab().toImage()
    ov.deleteLater()
    return img


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("overlay_preview.png")
    app = QApplication(sys.argv)
    items = list(states())
    sample = render(theme.ICE, items[0][1])
    cell_w, cell_h = sample.width(), sample.height() + 22
    cols = 4  # ice/dark, ice/light, jelly/dark, jelly/light
    sheet = QImage(cell_w * cols, cell_h * len(items) + 30, QImage.Format.Format_ARGB32_Premultiplied)
    sheet.fill(QColor(30, 30, 30))
    p = QPainter(sheet)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    label_font = QFont("Segoe UI", 9)
    p.setFont(label_font)
    p.setPen(QColor(220, 220, 220))
    for c, title in enumerate(["Ice · dark desktop", "Ice · light desktop", "Jellyfish · dark desktop", "Jellyfish · light desktop"]):
        p.drawText(QRectF(c * cell_w, 4, cell_w, 22), Qt.AlignmentFlag.AlignCenter, title)
    jelly = theme.resolve("auto", "jellyfish", "#FF45D8F2")
    for r, (name, fields) in enumerate(items):
        y = 30 + r * cell_h
        for c, (pal, light) in enumerate(((theme.ICE, False), (theme.ICE, True), (jelly, False), (jelly, True))):
            x = c * cell_w
            bg = QLinearGradient(QPointF(x, y), QPointF(x + cell_w, y + cell_h))
            if light:
                bg.setColorAt(0, QColor(236, 240, 245)); bg.setColorAt(1, QColor(214, 222, 232))
            else:
                bg.setColorAt(0, QColor(28, 34, 48)); bg.setColorAt(1, QColor(52, 40, 70))
            p.fillRect(QRectF(x, y, cell_w, cell_h), bg)
            p.drawImage(x, y + 18, render(pal, fields))
            p.setPen(QColor(40, 40, 40) if light else QColor(210, 210, 210))
            p.drawText(QRectF(x + 8, y + 2, cell_w, 16), Qt.AlignmentFlag.AlignLeft, name)
    p.end()
    sheet.save(str(out))
    print(out.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
