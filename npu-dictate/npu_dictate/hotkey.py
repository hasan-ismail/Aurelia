# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Global hotkey: parse "ctrl+alt+v" strings and listen for the combo with RegisterHotKey.

RegisterHotKey(NULL, ...) posts WM_HOTKEY to the *calling thread's* message queue, so
registration, unregistration and the GetMessageW loop all live on one dedicated thread.
Other threads talk to it with PostThreadMessageW plus a queue for the payloads.
"""

from __future__ import annotations

import ctypes
import logging
import queue
import re
import threading
from collections.abc import Callable

from .win32 import (
    ERROR_HOTKEY_ALREADY_REGISTERED,
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MOD_WIN,
    MSG,
    PM_NOREMOVE,
    WM_APP,
    WM_HOTKEY,
    WM_QUIT,
    WM_USER,
    GetCurrentThreadId,
    GetMessageW,
    PeekMessageW,
    PostThreadMessageW,
    RegisterHotKey,
    UnregisterHotKey,
)

log = logging.getLogger(__name__)

__all__ = ["HotkeyListener", "display_hotkey", "format_hotkey", "parse_hotkey"]

# ------------------------------------------------------------------ key tables

# (flag, canonical name, display name) in canonical order.
_MODIFIERS: tuple[tuple[int, str, str], ...] = (
    (MOD_CONTROL, "ctrl", "Ctrl"),
    (MOD_ALT, "alt", "Alt"),
    (MOD_SHIFT, "shift", "Shift"),
    (MOD_WIN, "win", "Win"),
)
_MODIFIER_ALIASES: dict[str, int] = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "windows": MOD_WIN,
    "super": MOD_WIN,
    "meta": MOD_WIN,
    "cmd": MOD_WIN,
}
_MOD_DISPLAY = {flag: display for flag, _, display in _MODIFIERS}

# canonical name -> (vk, display name). Canonical names never contain '+' or spaces,
# so format_hotkey() output always parses back.
_KEYS: dict[str, tuple[int, str]] = {}
for _c in "abcdefghijklmnopqrstuvwxyz":
    _KEYS[_c] = (ord(_c.upper()), _c.upper())
for _d in "0123456789":
    _KEYS[_d] = (ord(_d), _d)
for _n in range(1, 25):
    _KEYS[f"f{_n}"] = (0x6F + _n, f"F{_n}")  # VK_F1 = 0x70 ... VK_F24 = 0x87
for _n in range(10):
    _KEYS[f"numpad{_n}"] = (0x60 + _n, f"Num {_n}")  # VK_NUMPAD0..9
_KEYS.update(
    {
        "space": (0x20, "Space"),
        "enter": (0x0D, "Enter"),
        "tab": (0x09, "Tab"),
        "esc": (0x1B, "Esc"),
        "backspace": (0x08, "Backspace"),
        "delete": (0x2E, "Delete"),
        "insert": (0x2D, "Insert"),
        "home": (0x24, "Home"),
        "end": (0x23, "End"),
        "pageup": (0x21, "Page Up"),
        "pagedown": (0x22, "Page Down"),
        "left": (0x25, "Left"),
        "up": (0x26, "Up"),
        "right": (0x27, "Right"),
        "down": (0x28, "Down"),
        "pause": (0x13, "Pause"),
        "printscreen": (0x2C, "Print Screen"),
        "nummul": (0x6A, "Num *"),
        "numadd": (0x6B, "Num +"),
        "numsub": (0x6D, "Num -"),
        "numdec": (0x6E, "Num ."),
        "numdiv": (0x6F, "Num /"),
        # OEM punctuation, named by the character on a US layout.
        "`": (0xC0, "`"),  # VK_OEM_3
        "-": (0xBD, "-"),  # VK_OEM_MINUS
        "=": (0xBB, "="),  # VK_OEM_PLUS
        "[": (0xDB, "["),  # VK_OEM_4
        "]": (0xDD, "]"),  # VK_OEM_6
        "\\": (0xDC, "\\"),  # VK_OEM_5
        ";": (0xBA, ";"),  # VK_OEM_1
        "'": (0xDE, "'"),  # VK_OEM_7
        ",": (0xBC, ","),  # VK_OEM_COMMA
        ".": (0xBE, "."),  # VK_OEM_PERIOD
        "/": (0xBF, "/"),  # VK_OEM_2
    }
)

# Alternative spellings, including the WPF/WinForms Key names Aurelia's C# side may use.
_KEY_ALIASES: dict[str, str] = {
    "return": "enter",
    "escape": "esc",
    "del": "delete",
    "ins": "insert",
    "pgup": "pageup",
    "prior": "pageup",
    "pgdn": "pagedown",
    "next": "pagedown",
    "prtsc": "printscreen",
    "prtscn": "printscreen",
    "snapshot": "printscreen",
    "back": "backspace",
    "spacebar": "space",
    "uparrow": "up",
    "downarrow": "down",
    "leftarrow": "left",
    "rightarrow": "right",
    "num*": "nummul",
    "multiply": "nummul",
    "num+": "numadd",
    "add": "numadd",
    "num-": "numsub",
    "subtract": "numsub",
    "num.": "numdec",
    "decimal": "numdec",
    "num/": "numdiv",
    "divide": "numdiv",
    "backtick": "`",
    "grave": "`",
    "tilde": "`",
    "oemtilde": "`",
    "oem3": "`",
    "minus": "-",
    "oemminus": "-",
    "equals": "=",
    "equal": "=",
    "plus": "=",
    "oemplus": "=",
    "lbracket": "[",
    "openbracket": "[",
    "oemopenbrackets": "[",
    "oem4": "[",
    "rbracket": "]",
    "closebracket": "]",
    "oemclosebrackets": "]",
    "oem6": "]",
    "backslash": "\\",
    "oempipe": "\\",
    "oem5": "\\",
    "semicolon": ";",
    "oemsemicolon": ";",
    "oem1": ";",
    "quote": "'",
    "apostrophe": "'",
    "oemquotes": "'",
    "oem7": "'",
    "comma": ",",
    "oemcomma": ",",
    "period": ".",
    "dot": ".",
    "oemperiod": ".",
    "slash": "/",
    "oemquestion": "/",
    "oem2": "/",
}
for _n in range(10):
    _KEY_ALIASES[f"num{_n}"] = f"numpad{_n}"
    _KEY_ALIASES[f"d{_n}"] = str(_n)  # WPF Key.D0..D9

_VK_TO_KEY: dict[int, str] = {vk: name for name, (vk, _) in _KEYS.items()}
_F13_TO_F24 = frozenset(range(0x7C, 0x88))
_F1_TO_F12 = frozenset(range(0x70, 0x7C))

# "num+" / "Num +" contain the separator; turn them into a single token before splitting.
_NUM_PLUS_RE = re.compile(r"num\s*\+(?=\s*(?:\+|$))")


def _lookup_key(token: str) -> int | None:
    name = _KEY_ALIASES.get(token, token)
    entry = _KEYS.get(name)
    return entry[0] if entry else None


def parse_hotkey(text: str) -> tuple[int, int]:
    """Parse "Ctrl + Alt + V" style text into (MOD_* flags, virtual-key code).

    MOD_NOREPEAT is not included; the listener adds it at registration. Combos that
    would swallow normal typing (a bare key, Shift + key, a bare F1–F12) are rejected.
    """
    if text is None or not str(text).strip():
        raise ValueError("The hotkey is empty")
    original = str(text).strip()
    normalized = _NUM_PLUS_RE.sub("numadd", original.lower())
    tokens = [re.sub(r"\s+", "", part) for part in normalized.split("+")]
    if any(not tok for tok in tokens):
        raise ValueError(f"'{original}' has an empty part between '+' signs (write 'plus' for the =/+ key)")

    modifiers = 0
    vk: int | None = None
    key_token = ""
    for tok in tokens:
        flag = _MODIFIER_ALIASES.get(tok)
        if flag is not None:
            if modifiers & flag:
                raise ValueError(f"'{original}' lists {_MOD_DISPLAY[flag]} twice")
            modifiers |= flag
            continue
        code = _lookup_key(tok)
        if code is None:
            raise ValueError(f"Unknown key '{tok}' in '{original}'")
        if vk is not None:
            raise ValueError(f"'{original}' has two keys ('{key_token}' and '{tok}'); a hotkey uses exactly one")
        vk, key_token = code, tok

    if vk is None:
        raise ValueError(f"'{original}' has no key; add a letter, digit or F-key, e.g. Ctrl + Alt + V")

    if not modifiers & (MOD_CONTROL | MOD_ALT | MOD_WIN) and vk not in _F13_TO_F24:
        pretty = format_display(modifiers, vk)
        if modifiers & MOD_SHIFT:
            raise ValueError(f"{pretty} would block typing capitals; add Ctrl, Alt or Win")
        if vk in _F1_TO_F12:
            raise ValueError(f"{pretty} on its own is used by apps; add Ctrl, Alt or Win (only F13–F24 work alone)")
        raise ValueError(f"{pretty} on its own would block normal typing; add Ctrl, Alt or Win")
    return modifiers, vk


def format_hotkey(modifiers: int, vk: int) -> str:
    """Canonical lowercase form, e.g. "ctrl+alt+v"; parse_hotkey() reads it back."""
    name = _VK_TO_KEY.get(vk)
    if name is None:
        raise ValueError(f"No key name for virtual-key code 0x{vk:02X}")
    parts = [canon for flag, canon, _ in _MODIFIERS if modifiers & flag]
    parts.append(name)
    return "+".join(parts)


def format_display(modifiers: int, vk: int) -> str:
    """Pretty form of (modifiers, vk), e.g. "Ctrl + Alt + V"."""
    name = _VK_TO_KEY.get(vk)
    key = _KEYS[name][1] if name else f"0x{vk:02X}"
    parts = [display for flag, _, display in _MODIFIERS if modifiers & flag]
    parts.append(key)
    return " + ".join(parts)


def display_hotkey(text: str) -> str:
    """Pretty form for the UI ("ctrl+alt+v" -> "Ctrl + Alt + V"); unparsable text is returned stripped."""
    try:
        return format_display(*parse_hotkey(text))
    except ValueError:
        return str(text or "").strip()


# --------------------------------------------------------------------- listener

_WM_COMMAND = WM_APP + 1  # "there are commands in the queue"
_HOTKEY_ID = 0x4E44  # application hotkey ids must be in 0x0000–0xBFFF


class HotkeyListener:
    """Owns the RegisterHotKey thread.

    Callbacks run on the hotkey thread; the app wraps them into Qt signals. Exceptions
    from callbacks are logged and swallowed so they can never kill the message loop.
    """

    def __init__(
        self,
        on_pressed: Callable[[], None],
        on_result: Callable[[str, bool, str | None], None],
    ) -> None:
        self._on_pressed = on_pressed
        self._on_result = on_result
        self._commands: queue.SimpleQueue[tuple[str, str | None]] = queue.SimpleQueue()
        self._start_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        #: The hotkey string that is registered right now (kept while suspended);
        #: None before the first success and after a failed registration.
        self.current: str | None = None
        # Owned by the hotkey thread:
        self._wanted: str | None = None  # last hotkey text that parsed, registered on resume
        self._registered = False
        self._suspended = False

    # -- public API (any thread) ---------------------------------------------

    def start(self) -> None:
        """Start the hotkey thread (idempotent) and wait until its message queue exists."""
        with self._start_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._ready.clear()
            self._thread = threading.Thread(target=self._run, name="aurelia-voice-hotkey", daemon=True)
            self._thread.start()
        if not self._ready.wait(5.0):
            raise RuntimeError("The hotkey thread did not start")

    def register(self, hotkey: str) -> None:
        """Replace the hotkey (async). The outcome arrives through on_result."""
        self._send("register", hotkey)

    def suspend(self) -> None:
        """Unregister temporarily, e.g. while Aurelia's recorder captures a new combo."""
        self._send("suspend")

    def resume(self) -> None:
        """Re-register after suspend(); on_result reports the outcome again."""
        self._send("resume")

    def stop(self) -> None:
        """Unregister and end the thread (waits up to 2 s)."""
        with self._start_lock:
            thread = self._thread
            self._thread = None
        if thread is None or not thread.is_alive():
            return
        if not PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0):
            log.warning("PostThreadMessageW(WM_QUIT) failed: error %d", ctypes.get_last_error())
        if thread is threading.current_thread():
            return  # called from a callback: the loop exits once the callback returns
        thread.join(2.0)
        if thread.is_alive():
            log.warning("Hotkey thread did not stop within 2 s")

    # -- hotkey thread ----------------------------------------------------------

    def _send(self, command: str, arg: str | None = None) -> None:
        self.start()
        self._commands.put((command, arg))
        # The thread drains the whole queue on every wake-up, so a lost post only delays
        # a command until the next one; it can never reorder or drop payloads.
        if not PostThreadMessageW(self._thread_id, _WM_COMMAND, 0, 0):
            log.warning("PostThreadMessageW failed: error %d", ctypes.get_last_error())

    def _run(self) -> None:
        msg = MSG()
        # A thread has no message queue until it calls a USER function like this one;
        # PostThreadMessageW to it would fail before that.
        PeekMessageW(ctypes.byref(msg), None, WM_USER, WM_USER, PM_NOREMOVE)
        self._thread_id = GetCurrentThreadId()
        self._ready.set()
        try:
            self._drain()
            while True:
                result = GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result == 0:  # WM_QUIT
                    break
                if result == -1:
                    log.error("GetMessageW failed: error %d", ctypes.get_last_error())
                    break
                if msg.message == WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    self._call(self._on_pressed)
                elif msg.message == _WM_COMMAND:
                    self._drain()
        except Exception:  # noqa: BLE001 - keep going down cleanly, but leave a trace
            log.exception("Hotkey thread crashed")
        finally:
            # UnregisterHotKey(NULL, id) only works on the thread that registered it.
            self._unregister()
            self.current = None

    def _drain(self) -> None:
        while True:
            try:
                command, arg = self._commands.get_nowait()
            except queue.Empty:
                return
            if command == "register":
                self._do_register(arg or "")
            elif command == "suspend":
                self._suspended = True
                self._unregister()
            elif command == "resume":
                self._do_resume()

    def _do_register(self, text: str) -> None:
        try:
            parse_hotkey(text)
        except ValueError as exc:
            # Keep whatever was registered before; a typo shouldn't disable dictation.
            self._report(text, False, str(exc))
            return
        self._wanted = text
        if self._suspended:
            return  # registered (and reported) on resume
        self._unregister()
        self._register_wanted()

    def _do_resume(self) -> None:
        self._suspended = False
        if self._registered and self.current is not None:
            self._report(self.current, True, None)
        elif self._wanted is not None:
            self._register_wanted()

    def _register_wanted(self) -> None:
        text = self._wanted
        if text is None:
            return
        modifiers, vk = parse_hotkey(text)
        if RegisterHotKey(None, _HOTKEY_ID, modifiers | MOD_NOREPEAT, vk):
            self._registered = True
            self.current = text
            log.info("Hotkey registered: %s", display_hotkey(text))
            self._report(text, True, None)
            return
        error = ctypes.get_last_error()
        self.current = None
        if error == ERROR_HOTKEY_ALREADY_REGISTERED:
            message = f"{display_hotkey(text)} is already used by another app"
        else:
            message = f"Couldn't register {display_hotkey(text)}: {ctypes.FormatError(error).strip()} (error {error})"
        log.warning("Hotkey registration failed: %s", message)
        self._report(text, False, message)

    def _unregister(self) -> None:
        if self._registered:
            if not UnregisterHotKey(None, _HOTKEY_ID):
                log.debug("UnregisterHotKey failed: error %d", ctypes.get_last_error())
            self._registered = False

    def _report(self, hotkey: str, ok: bool, error: str | None) -> None:
        self._call(self._on_result, hotkey, ok, error)

    @staticmethod
    def _call(callback: Callable[..., None], *args: object) -> None:
        try:
            callback(*args)
        except Exception:  # noqa: BLE001 - a callback bug must not kill the loop
            log.exception("Hotkey callback failed")
