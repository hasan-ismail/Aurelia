# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Types committed text into the target window with SendInput (SPEC §5.6).

Typed text can never be taken back, so every word is gated: no modifier may be held
(Ctrl+B in Docs instead of "b"), the target window must still be in front, and the
target must not be elevated (UIPI drops our input, often silently). Text that can't be
typed yet stays queued; nothing is ever dropped or retyped. The clipboard is never used.
"""

from __future__ import annotations

import ctypes
import logging
import re
import threading
import time
from collections.abc import Callable
from enum import Enum

from .win32 import (
    INPUT,
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    VK_CONTROL,
    VK_LWIN,
    VK_MENU,
    VK_RETURN,
    VK_RWIN,
    VK_SHIFT,
    VK_TAB,
    current_process_elevated,
    get_foreground_window,
    get_root_owner,
    get_window_thread_process_id,
    is_key_down,
    is_process_elevated,
    is_window,
    key_input,
    send_input,
)

log = logging.getLogger(__name__)

__all__ = ["Typer", "TyperState"]


class TyperState(str, Enum):
    IDLE = "idle"
    TYPING = "typing"
    TARGET_LOST = "target_lost"
    WAITING_MODIFIERS = "waiting_modifiers"
    BLOCKED = "blocked"


MSG_WAITING_MODIFIERS = "Release Ctrl/Alt/Shift/Win to keep typing"
MSG_ELEVATED = "Can't type into this window (elevated?)"
MSG_TARGET_CLOSED = "The window you were dictating into was closed"
MSG_NO_TARGET = "No window to type into"

# Marks our injected events (KEYBDINPUT.dwExtraInfo) so a future keyboard hook
# (push-to-talk, Phase 2) can recognise and ignore them.
INJECTED_TAG = 0x4E504454  # "NPDT"

_MODIFIER_KEYS = (VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN)
# One word per SendInput call; the whitespace before a word travels with it.
_WORD_RE = re.compile(r"\s*\S+|\s+")
# Set-1 scan codes, so apps that look at wScan see the real keys.
_SCAN = {VK_RETURN: 0x1C, VK_TAB: 0x0F}

# A planned key press: (source text, virtual key or 0, UTF-16 code unit when vk is 0).
_Unit = tuple[str, int, int]


def _plan(word: str) -> list[_Unit]:
    """Split a word into key presses: one per UTF-16 code unit, Return/Tab as real keys.

    The source text of each press is kept so an interrupted word can be re-queued from
    exactly the press that failed (even between the halves of a surrogate pair).
    """
    units: list[_Unit] = []
    for ch in word:
        if ch == "\r":
            continue
        if ch == "\n":
            units.append((ch, VK_RETURN, 0))
        elif ch == "\t":
            units.append((ch, VK_TAB, 0))
        else:
            data = ch.encode("utf-16-le", "surrogatepass")
            codes = [int.from_bytes(data[i : i + 2], "little") for i in range(0, len(data), 2)]
            if len(codes) == 1:
                units.append((ch, 0, codes[0]))
            else:  # astral character (emoji): two presses, each carrying one surrogate
                units.extend((chr(code), 0, code) for code in codes)
    return units


def _inputs(units: list[_Unit]) -> list[INPUT]:
    """Key-down then key-up for every unit, so unit i owns events 2i and 2i+1."""
    events: list[INPUT] = []
    for _, vk, code in units:
        if vk:
            scan = _SCAN.get(vk, 0)
            events.append(key_input(vk, scan, 0, INJECTED_TAG))
            events.append(key_input(vk, scan, KEYEVENTF_KEYUP, INJECTED_TAG))
        else:
            events.append(key_input(0, code, KEYEVENTF_UNICODE, INJECTED_TAG))
            events.append(key_input(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, INJECTED_TAG))
    return events


def _modifiers_held() -> bool:
    return any(is_key_down(vk) for vk in _MODIFIER_KEYS)


class Typer:
    """Background typist with a queue; thread-safe and non-blocking for callers.

    on_state(state, message) is called from the worker thread, only on transitions,
    and with IDLE whenever the queue drains.
    """

    MODIFIER_POLL_S = 0.010
    MODIFIER_REPORT_AFTER_S = 2.0
    TARGET_POLL_S = 0.050
    BLOCKED_RETRY_S = 0.500

    def __init__(
        self,
        type_delay_ms: int = 8,
        on_state: Callable[[TyperState, str | None], None] | None = None,
    ) -> None:
        self.type_delay_ms = type_delay_ms
        self._on_state = on_state
        self._cond = threading.Condition()
        self._buf = ""  # text not yet handed to SendInput
        self._inflight = ""  # the word inside SendInput right now
        self._target = 0
        self._generation = 0  # bumped by clear(): in-flight decisions about old text are void
        # The worker runs while it is self._thread; stop() clears it. A per-thread check
        # (rather than a flag) means a restart can never leave two workers typing.
        self._thread: threading.Thread | None = None
        # Worker-only state:
        self._state: tuple[TyperState, str | None] = (TyperState.IDLE, None)
        self._elevated_by_pid: dict[int, bool | None] = {}

    # -- public API (any thread) -------------------------------------------------

    def start(self) -> None:
        """Start the worker thread (idempotent)."""
        with self._cond:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, name="aurelia-voice-typer", daemon=True)
            self._thread.start()

    def set_target(self, hwnd: int) -> None:
        """The window that was in front when dictation started; 0 means type nowhere."""
        with self._cond:
            self._target = int(hwnd or 0)
            # Fresh elevation cache per session: the app runs for days and pids get reused.
            self._elevated_by_pid = {}
            self._cond.notify_all()

    def type_text(self, text: str) -> None:
        """Queue text for typing. Never blocks on typing."""
        if not text:
            return
        with self._cond:
            self._buf += text
            self._cond.notify_all()

    def clear(self) -> None:
        """Drop everything queued (cancel). A word already inside SendInput still lands."""
        with self._cond:
            self._buf = ""
            self._generation += 1
            self._cond.notify_all()

    @property
    def pending(self) -> str:
        """Text queued but not typed yet."""
        with self._cond:
            return self._inflight + self._buf

    def wait_idle(self, timeout: float) -> bool:
        """Wait until the queue drains; False on timeout (e.g. target lost, worker stopped)."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._buf or self._inflight:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._cond.wait(left)
            return True

    def stop(self) -> None:
        """Stop the worker (waits up to 2 s). Queued text stays in `pending`."""
        with self._cond:
            thread = self._thread
            self._thread = None
            self._cond.notify_all()
        if thread is not None and thread is not threading.current_thread():
            thread.join(2.0)

    # -- worker -----------------------------------------------------------------

    def _stopping(self) -> bool:
        return self._thread is not threading.current_thread()

    def _run(self) -> None:
        try:
            while True:
                with self._cond:
                    while not self._buf and not self._stopping():
                        if self._state[0] is not TyperState.IDLE:
                            break  # report IDLE outside the lock, then come back to wait
                        self._cond.wait()
                    if self._stopping():
                        return
                    has_text = bool(self._buf)
                    generation = self._generation
                if not has_text:
                    self._set_state(TyperState.IDLE)
                    continue
                if self._wait_until_safe(generation):
                    self._send_next_word(generation)
        except Exception:  # noqa: BLE001 - never die silently; text stays queued
            log.exception("Typer worker crashed")

    def _wait_until_safe(self, generation: int) -> bool:
        """Block until a word may be typed. False if the text was cleared or we're stopping.

        Every gate is re-checked on every pass, because they change independently:
        the user may switch windows while still holding Alt from Alt+Tab.
        """
        modifiers_since: float | None = None
        while True:
            with self._cond:
                if self._stopping() or self._generation != generation or not self._buf:
                    return False
                target = self._target

            # Target lock first: the most important rule is never typing into the wrong window.
            if not target:
                self._set_state(TyperState.BLOCKED, MSG_NO_TARGET)
                self._wait(self.BLOCKED_RETRY_S)
                continue
            if not is_window(target):
                self._set_state(TyperState.BLOCKED, MSG_TARGET_CLOSED)
                self._wait(self.BLOCKED_RETRY_S)
                continue
            if get_root_owner(get_foreground_window()) != get_root_owner(target):
                self._set_state(TyperState.TARGET_LOST)
                self._wait(self.TARGET_POLL_S)
                continue
            if self._target_elevated(target):
                self._set_state(TyperState.BLOCKED, MSG_ELEVATED)
                self._wait(self.BLOCKED_RETRY_S)
                continue

            # Modifiers last: they change fastest, so check them right before sending.
            if _modifiers_held():
                now = time.monotonic()
                if modifiers_since is None:
                    modifiers_since = now
                elif now - modifiers_since >= self.MODIFIER_REPORT_AFTER_S:
                    self._set_state(TyperState.WAITING_MODIFIERS, MSG_WAITING_MODIFIERS)
                self._wait(self.MODIFIER_POLL_S)
                continue
            return True

    def _send_next_word(self, generation: int) -> None:
        with self._cond:
            if self._stopping() or self._generation != generation or not self._buf:
                return
            match = _WORD_RE.match(self._buf)
            word = match.group(0) if match else self._buf
            self._buf = self._buf[len(word) :]
            self._inflight = word

        units = _plan(word)
        events = _inputs(units)
        if events:
            self._set_state(TyperState.TYPING)
        sent = send_input(events) if events else 0

        if sent >= len(events):
            with self._cond:
                self._inflight = ""
                self._cond.notify_all()
            self._pace(generation)
            return

        # Blocked part-way (UIPI, secure desktop, BlockInput): keep what wasn't typed.
        error = ctypes.get_last_error()
        units_sent = sent // 2
        if sent % 2:
            # A key-down went out without its key-up: send that key-up now so no key stays
            # logically pressed. The press itself already produced its character.
            send_input([events[sent]])
            units_sent += 1
        remainder = "".join(src for src, _, _ in units[units_sent:])
        log.warning("SendInput inserted %d of %d events (error %d); %r stays queued", sent, len(events), error, remainder)
        with self._cond:
            self._inflight = ""
            if self._generation == generation:
                self._buf = remainder + self._buf
            self._cond.notify_all()
        self._set_state(TyperState.BLOCKED, MSG_ELEVATED)
        self._wait(self.BLOCKED_RETRY_S)

    def _target_elevated(self, target: int) -> bool:
        """True only if the target is known to be elevated and we aren't (cached per process)."""
        if current_process_elevated():
            return False
        _, pid = get_window_thread_process_id(target)
        if pid not in self._elevated_by_pid:
            self._elevated_by_pid[pid] = is_process_elevated(pid)
        return self._elevated_by_pid[pid] is True

    def _wait(self, seconds: float) -> None:
        """Poll sleep; any notify (new text, new target, clear, stop) ends it early."""
        with self._cond:
            if not self._stopping():
                self._cond.wait(seconds)

    def _pace(self, generation: int) -> None:
        """Inter-word delay; only stop() or clear() cut it short, new text doesn't."""
        deadline = time.monotonic() + max(0, self.type_delay_ms) / 1000.0
        with self._cond:
            while not self._stopping() and self._generation == generation:
                left = deadline - time.monotonic()
                if left <= 0:
                    return
                self._cond.wait(left)

    def _set_state(self, state: TyperState, message: str | None = None) -> None:
        if (state, message) == self._state:
            return
        self._state = (state, message)
        log.debug("Typer state: %s %s", state.value, message or "")
        if self._on_state is not None:
            try:
                self._on_state(state, message)
            except Exception:  # noqa: BLE001 - a UI bug must not stop typing
                log.exception("Typer on_state callback failed")
