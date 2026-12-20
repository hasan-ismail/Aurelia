# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The config file: %APPDATA%\\npu-dictate\\config.json, created with defaults on first run.

Kept deliberately boring: a dict of JSON values with known defaults, validated on load, written
atomically. Unknown keys are preserved so a newer Aurelia can add settings without an older
sidecar throwing them away.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import APP_ID

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "hotkey": "ctrl+alt+v",
    "model_dir": r"C:\npu\whisper-base-int8",
    "models_root": r"C:\npu",
    "device": "NPU",
    "cache_dir": r"C:\npu\npu_cache",
    "language": "en",
    "mic_device": None,
    "silence_ms": 700,
    "partial_interval_ms": 400,
    "type_delay_ms": 8,
    "leading_space": True,
    "fix_mid_sentence_caps": True,
    "hallucination_phrases": ["Thank you.", "Thanks for watching!", "you", "."],
    "debug_save_audio": False,
    "overlay_pos": None,
    "show_splash_on_launch": True,
    "idle_unload_minutes": 15,
    "theme": "auto",
}

# Pushed by Aurelia at runtime (SPEC §11.3). Accepted by set(), never written to disk.
RUNTIME_KEYS: dict[str, Any] = {
    "aurelia_theme": None,
    "aurelia_accent": None,
}

DEVICES = ("NPU", "GPU", "CPU")
THEMES = ("auto", "ice", "jellyfish")

# Whisper's language codes. Anything else makes generate() throw, so it's rejected up front.
WHISPER_LANGUAGES = frozenset(
    "en zh de es ru ko fr ja pt tr pl ca nl ar sv it id hi fi vi he uk el ms cs ro da hu ta no th ur "
    "hr bg lt la mi ml cy sk te fa lv bn sr az sl kn et mk br eu is hy ne mn bs kk sq sw gl mr pa si "
    "km sn yo so af oc ka be tg sd gu am yi lo uz fo ht ps tk nn mt sa lb my bo tl mg as tt haw ln "
    "ha ba jw su yue".split()
)

# (min, max) for numeric settings; out-of-range values are clamped rather than rejected, so a
# hand-edited file never stops the app from starting.
_RANGES: dict[str, tuple[int, int]] = {
    "silence_ms": (200, 5000),
    "partial_interval_ms": (150, 3000),
    "type_delay_ms": (0, 200),
    "idle_unload_minutes": (0, 24 * 60),
}


def app_dir() -> Path:
    """Folder for config and logs. NPU_DICTATE_HOME overrides it (tests, portable use)."""
    override = os.environ.get("NPU_DICTATE_HOME")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / APP_ID


def log_dir() -> Path:
    return app_dir() / "logs"


def _coerce(key: str, value: Any) -> Any:
    """Return a valid value for key, or raise ValueError. Used for loading and for set()."""
    default = DEFAULTS.get(key, RUNTIME_KEYS.get(key))
    if key in _RANGES:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a number")
        lo, hi = _RANGES[key]
        return int(min(max(int(round(value)), lo), hi))
    if key == "device":
        if not isinstance(value, str) or value.upper() not in DEVICES:
            raise ValueError(f"device must be one of {', '.join(DEVICES)}")
        return value.upper()
    if key == "theme":
        if value not in THEMES:
            raise ValueError(f"theme must be one of {', '.join(THEMES)}")
        return value
    if key == "language":
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise ValueError("language must be a language code or null")
        code = value.strip().lower().removeprefix("<|").removesuffix("|>")
        if code not in WHISPER_LANGUAGES:
            raise ValueError(f"{value!r} is not a language Whisper knows (use a code like 'en' or 'fr')")
        return code
    if key == "mic_device":
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise ValueError("mic_device must be a string or null")
        return value.strip()
    if key == "hotkey":
        from .hotkey import format_hotkey, parse_hotkey  # no cycle: hotkey only needs win32
        if not isinstance(value, str):
            raise ValueError("hotkey must be a string like 'ctrl+alt+v'")
        return format_hotkey(*parse_hotkey(value))   # ValueError explains what's wrong
    if key == "hallucination_phrases":
        if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
            raise ValueError("hallucination_phrases must be a list of strings")
        return list(value)
    if key == "overlay_pos":
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("overlay_pos must be an object or null")
        clean: dict[str, list[int]] = {}
        for screen, pos in value.items():
            if isinstance(pos, (list, tuple)) and len(pos) == 2 and all(isinstance(v, (int, float)) for v in pos):
                clean[str(screen)] = [int(pos[0]), int(pos[1])]
        return clean
    if key in ("aurelia_theme", "aurelia_accent"):
        return value if value is None or isinstance(value, str) else str(value)
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        return value
    if isinstance(default, str):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} must be a non-empty string")
        return value.strip()
    return value


class Config:
    """Thread-safe settings with change callbacks. Only the Qt main thread should call set()."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (app_dir() / "config.json")
        self._lock = threading.RLock()
        self._data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self._runtime: dict[str, Any] = dict(RUNTIME_KEYS)
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self.load()

    # -- reading ---------------------------------------------------------------------------

    def __getitem__(self, key: str) -> Any:
        with self._lock:
            if key in self._runtime:
                return self._runtime[key]
            return copy.deepcopy(self._data[key])

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            if key in self._runtime:
                return self._runtime[key]
            return copy.deepcopy(self._data.get(key, default))

    def snapshot(self) -> dict[str, Any]:
        """The persisted settings (what Aurelia mirrors), as a deep copy."""
        with self._lock:
            return copy.deepcopy(self._data)

    # -- writing ---------------------------------------------------------------------------

    def on_change(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """callback(changed) with {key: new_value} after every effective change."""
        self._listeners.append(callback)

    def set(self, values: dict[str, Any], *, notify: bool = True) -> dict[str, Any]:
        """Validate, apply and persist. Returns {key: value} actually changed. Raises ValueError
        (nothing applied) if any value is invalid, so a bad request can't half-apply."""
        clean: dict[str, Any] = {}
        for key, value in values.items():
            if key not in DEFAULTS and key not in RUNTIME_KEYS:
                log.warning("ignoring unknown setting %r", key)
                continue
            clean[key] = _coerce(key, value)

        changed: dict[str, Any] = {}
        persist = False
        with self._lock:
            before = copy.deepcopy(self._data)
            for key, value in clean.items():
                target = self._runtime if key in RUNTIME_KEYS else self._data
                if target.get(key) != value:
                    target[key] = value
                    changed[key] = copy.deepcopy(value)
                    persist = persist or key in DEFAULTS
            if persist:
                try:
                    self._save_locked()
                except OSError:
                    # Never half-apply: what's in memory must match what's on disk, and the
                    # listeners (model reload, hotkey, Aurelia) must match both.
                    self._data = before
                    raise
        if changed and notify:
            for callback in list(self._listeners):
                try:
                    callback(changed)
                except Exception:  # a broken listener must not stop the others
                    log.exception("config listener failed")
        return changed

    # -- file ------------------------------------------------------------------------------

    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                self._save_locked()
                log.info("created %s with defaults", self.path)
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if not isinstance(raw, dict):
                    raise ValueError("top level is not an object")
            except (OSError, ValueError) as exc:
                backup = self.path.with_suffix(".json.bad")
                log.error("config %s is unreadable (%s); keeping a copy at %s and using defaults", self.path, exc, backup)
                try:
                    self.path.replace(backup)
                except OSError:
                    pass
                self._data = copy.deepcopy(DEFAULTS)
                self._save_locked()
                return

            data = copy.deepcopy(DEFAULTS)
            for key, value in raw.items():
                if key in RUNTIME_KEYS:
                    continue
                if key not in DEFAULTS:
                    data[key] = value  # preserve unknown keys verbatim
                    continue
                try:
                    data[key] = _coerce(key, value)
                except ValueError as exc:
                    log.warning("config: %s; using the default", exc)
            missing = [k for k in DEFAULTS if k not in raw]
            self._data = data
            if missing:
                self._save_locked()  # write new keys so the file documents every setting

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        # Atomic on NTFS: readers see the old or the new file, never half. Aurelia reading the
        # file, or a virus scanner, can hold it open for a moment, so retry briefly.
        for attempt in range(8):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.05 * (attempt + 1))


def list_models(models_root: str) -> list[str]:
    """Folder names under models_root that hold an OpenVINO Whisper model."""
    try:
        root = Path(models_root)
        return sorted(p.name for p in root.iterdir() if (p / "openvino_encoder_model.xml").is_file())
    except OSError:
        return []


def model_name(model_dir: str) -> str:
    return Path(model_dir).name or model_dir
