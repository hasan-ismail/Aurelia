# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every colour, font and size of the overlay and tray icon, in one place (SPEC §5.8, §11.4).

Two palettes share one set of roles, so drawing code never branches on the theme:

  ice       – the spec's blue/ice look (default)
  jellyfish – Aurelia's Jellyfish preset: aqua glass with jellyfish drifting through it

Colours are plain RGBA tuples so this module stays importable without Qt; `qcolor()` converts.
"""
from __future__ import annotations

import winreg
from dataclasses import dataclass, replace

RGBA = tuple[int, int, int, int]


def hex_rgba(hex_color: str, alpha: float = 1.0) -> RGBA:
    """'#7FD4FF' at 35% -> (127, 212, 255, 89)."""
    h = hex_color.lstrip("#")
    if len(h) == 8:  # #AARRGGBB, as WPF writes colours
        h = h[2:]
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (r, g, b, round(255 * alpha))


def with_alpha(c: RGBA, alpha: float) -> RGBA:
    return (c[0], c[1], c[2], round(255 * alpha))


def mix(a: RGBA, b: RGBA, t: float) -> RGBA:
    """Linear blend from a (t=0) to b (t=1), alpha included."""
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


@dataclass(frozen=True)
class Palette:
    name: str
    bg: RGBA          # overlay background, top of the gradient
    bg_bottom: RGBA   # bottom of the "frosted" vertical gradient
    bg_edge: RGBA     # 1 px border and the faint top highlight
    ice: RGBA         # primary accent: level meter, shimmer, Listening dot
    glacier: RGBA     # secondary accent: progress track, hover, Transcribing dot
    frost: RGBA       # committed text, titles
    mist: RGBA        # pending text, sub-status
    ready: RGBA       # Ready checkmark
    warn: RGBA        # Paused / target lost
    error: RGBA       # errors
    glow: RGBA        # soft outer glow
    radius: float     # corner radius, px
    jellyfish: bool   # draw live jellyfish behind the content
    mark: str         # header/tray glyph: "snowflake" or "jellyfish"


ICE = Palette(
    name="ice",
    bg=hex_rgba("#0B1E33", 0.88),
    bg_bottom=hex_rgba("#12304F", 0.88),
    bg_edge=hex_rgba("#7FD4FF", 0.35),
    ice=hex_rgba("#7FD4FF"),
    glacier=hex_rgba("#3AA8E0"),
    frost=hex_rgba("#E8F6FF"),
    mist=hex_rgba("#9DB8CC"),
    ready=hex_rgba("#7FF0D8"),
    warn=hex_rgba("#FFC76B"),
    error=hex_rgba("#FF7A8A"),
    glow=hex_rgba("#7FD4FF", 0.10),
    radius=16,
    jellyfish=False,
    mark="snowflake",
)

# Aurelia's Jellyfish preset: accent #45D8F2, translucent dark glass, corner radius 22. The glass
# is a little deeper and greener than ice, like looking up through sea water.
JELLYFISH = Palette(
    name="jellyfish",
    bg=hex_rgba("#03202B", 0.86),
    bg_bottom=hex_rgba("#08394A", 0.86),
    bg_edge=hex_rgba("#45D8F2", 0.38),
    ice=hex_rgba("#45D8F2"),
    glacier=hex_rgba("#1C9DBA"),
    frost=hex_rgba("#E4FBFF"),
    mist=hex_rgba("#8FC3CF"),
    ready=hex_rgba("#7FF0D8"),
    warn=hex_rgba("#FFC76B"),
    error=hex_rgba("#FF7A8A"),
    glow=hex_rgba("#45D8F2", 0.14),
    radius=22,
    jellyfish=True,
    mark="jellyfish",
)


def resolve(theme_setting: str, aurelia_theme: str | None, aurelia_accent: str | None) -> Palette:
    """The palette for the config's `theme` ("auto" follows Aurelia's preset, §11.4).

    In the Jellyfish look the jellyfish take Aurelia's accent, exactly as Aurelia's own flyout
    tints them, so a user who nudged the preset's colour sees the same colour here.
    """
    use_jellyfish = theme_setting == "jellyfish" or (theme_setting == "auto" and aurelia_theme == "jellyfish")
    if not use_jellyfish:
        return ICE
    if aurelia_accent:
        try:
            accent = hex_rgba(aurelia_accent)
        except ValueError:
            return JELLYFISH
        return replace(
            JELLYFISH,
            ice=accent,
            glacier=mix(accent, (0, 40, 60, 255), 0.35),
            bg_edge=with_alpha(accent, 0.38),
            glow=with_alpha(accent, 0.14),
        )
    return JELLYFISH


def aurelia_theme_from_disk() -> tuple[str | None, str | None]:
    """Standalone mode has no Aurelia to push its theme, so read Aurelia's own settings file.

    Returns (aurelia_theme, aurelia_accent) as Aurelia would send them, or (None, None).
    """
    import json
    import os
    from pathlib import Path

    path = Path(os.environ.get("LOCALAPPDATA", "")) / "Aurelia" / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, None
    jelly = str(data.get("FlyoutJellyfishEnabled", "")).lower() == "true"
    accent = data.get("FlyoutAccentColor")
    return ("jellyfish" if jelly else "default"), (accent if isinstance(accent, str) else None)


def taskbar_is_light() -> bool:
    """Windows' "taskbar colour" setting; the tray glyph darkens on a light taskbar for contrast."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "SystemUsesLightTheme")[0] == 1
    except OSError:
        return False


def tray_color(p: Palette, light_taskbar: bool) -> RGBA:
    """`ice` on a dark taskbar; a deeper shade of it on a light one (ice on white is ~1.7:1)."""
    return mix(p.ice, (0, 50, 90, 255), 0.55) if light_taskbar else p.ice


# -- sizes (device-independent px) -----------------------------------------------------------

@dataclass(frozen=True)
class Metrics:
    width: int = 420             # the pill itself
    height: int = 90
    glow_blur: int = 18          # soft outer glow
    glow_margin: int = 24        # transparent margin around the pill that the glow paints into
    pad_x: int = 16
    pad_top: int = 12
    header_h: int = 18
    mark_size: int = 13          # snowflake / jellyfish glyph in the header
    meter_w: int = 28            # level meter column
    meter_bars: int = 5
    text_left_gap: int = 12      # between meter and text
    line_h: int = 20             # transcript line height
    dot: int = 8                 # status dot diameter
    close: int = 16              # ✕ hit box
    shimmer_h: int = 3
    bottom_margin: int = 56      # gap between the pill and the bottom of the work area
    fade_in_ms: int = 120
    fade_out_ms: int = 120
    splash_fade_ms: int = 200
    ready_hold_launch_ms: int = 1200
    ready_flash_ms: int = 600
    shimmer_period_s: float = 1.6
    frame_ms: int = 16           # animation tick (~60 fps), only while something animates
    level_hz: int = 30           # level meter updates, at most
    max_display_chars: int = 400 # committed text kept for the overlay


METRICS = Metrics()

FONT_FAMILIES = ["Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI"]
TITLE_FAMILIES = ["Segoe UI Variable Display", "Segoe UI Variable", "Segoe UI"]
TITLE_PX = 13
STATUS_PX = 12
TRANSCRIPT_PX = 14

# Jellyfish in the overlay: the same animal as Aurelia's JellyfishLayer, but fewer and fainter so
# the transcript stays easy to read on top of them.
JELLY_COUNT = 4
JELLY_ALPHA = 0.55

TITLE = "Aurelia Voice"


# -- Qt helpers (imported lazily so this module works without a QApplication) ---------------

def qcolor(c: RGBA):
    from PySide6.QtGui import QColor
    return QColor(c[0], c[1], c[2], c[3])


def font(role: str):
    """QFont for 'title', 'status' or 'transcript'."""
    from PySide6.QtGui import QFont
    f = QFont()
    if role == "title":
        f.setFamilies(TITLE_FAMILIES)
        f.setPixelSize(TITLE_PX)
        f.setWeight(QFont.Weight.DemiBold)
    elif role == "status":
        f.setFamilies(FONT_FAMILIES)
        f.setPixelSize(STATUS_PX)
    else:
        f.setFamilies(FONT_FAMILIES)
        f.setPixelSize(TRANSCRIPT_PX)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f
