# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""End-to-end check of the Win32 layer on the real desktop (takes ~5 s).

    C:\\npu\\npu-env\\Scripts\\python.exe tools\\typer_check.py [--quiet 2] [--wait 20]

A child process opens two small windows (A and B), each with a Win32 EDIT control, the
same control family Notepad uses. The parent drives the real Typer at them and reads the
text back with WM_GETTEXT. Checked: exact text incl. accents, emoji and a newline; the
target lock (focus moves to B mid-typing: typing pauses, nothing lands in B, the rest
arrives after A is back); the modifier wait (an injected Shift is held: nothing is typed
until it is released); a closed target; the hotkey thread (register, conflict, injected
press, suspend/resume); and the overlay's no-activate window style.

It briefly takes focus and injects keystrokes (Shift, and Ctrl+Alt+Shift+F24): don't
type while it runs. Every injected modifier is released in a finally block, and the
window that had focus before is given it back at the end.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from npu_dictate.win32 import (  # noqa: E402
    GWL_EXSTYLE,
    INPUT,
    KEYEVENTF_KEYUP,
    LRESULT,
    MSG,
    ULONG_PTR,
    VK_CONTROL,
    VK_LSHIFT,
    VK_LWIN,
    VK_MENU,
    VK_RSHIFT,
    VK_RWIN,
    VK_SHIFT,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST,
    GetWindowLongPtrW,
    animations_enabled,
    current_process_elevated,
    get_class_name,
    get_foreground_window,
    get_root_owner,
    get_window_text,
    get_window_thread_process_id,
    is_key_down,
    is_process_elevated,
    is_window,
    key_input,
    process_rss_bytes,
    send_input,
    set_app_user_model_id,
    set_noactivate_toolwindow,
    set_round_corners,
    try_set_backdrop,
    try_set_dark_mode,
)

# --------------------------------------------------------------- shared Win32 bits

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def _proto(dll: ctypes.WinDLL, name: str, restype: object, *argtypes: object):  # noqa: ANN202
    func = getattr(dll, name)
    func.restype = restype
    func.argtypes = argtypes
    return func


WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


_LPMSG = ctypes.POINTER(MSG)
GetModuleHandleW = _proto(kernel32, "GetModuleHandleW", wintypes.HMODULE, wintypes.LPCWSTR)
GetCurrentThreadId = _proto(kernel32, "GetCurrentThreadId", wintypes.DWORD)
RegisterClassW = _proto(user32, "RegisterClassW", wintypes.ATOM, ctypes.POINTER(WNDCLASSW))
CreateWindowExW = _proto(
    user32, "CreateWindowExW", wintypes.HWND,
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
)
DestroyWindow = _proto(user32, "DestroyWindow", wintypes.BOOL, wintypes.HWND)
DefWindowProcW = _proto(user32, "DefWindowProcW", LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
GetMessageW = _proto(user32, "GetMessageW", wintypes.BOOL, _LPMSG, wintypes.HWND, wintypes.UINT, wintypes.UINT)
TranslateMessage = _proto(user32, "TranslateMessage", wintypes.BOOL, _LPMSG)
DispatchMessageW = _proto(user32, "DispatchMessageW", LRESULT, _LPMSG)
PostQuitMessage = _proto(user32, "PostQuitMessage", None, ctypes.c_int)
PostMessageW = _proto(user32, "PostMessageW", wintypes.BOOL, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
ShowWindow = _proto(user32, "ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
BringWindowToTop = _proto(user32, "BringWindowToTop", wintypes.BOOL, wintypes.HWND)
SetForegroundWindow = _proto(user32, "SetForegroundWindow", wintypes.BOOL, wintypes.HWND)
GetForegroundWindow = _proto(user32, "GetForegroundWindow", wintypes.HWND)
SetFocus = _proto(user32, "SetFocus", wintypes.HWND, wintypes.HWND)
AttachThreadInput = _proto(user32, "AttachThreadInput", wintypes.BOOL, wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
GetWindowThreadProcessId = _proto(
    user32, "GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
)
SetWindowTextW = _proto(user32, "SetWindowTextW", wintypes.BOOL, wintypes.HWND, wintypes.LPCWSTR)
GetWindowTextW = _proto(user32, "GetWindowTextW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
MoveWindow = _proto(
    user32, "MoveWindow", wintypes.BOOL,
    wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL,
)
LoadCursorW = _proto(user32, "LoadCursorW", wintypes.HANDLE, wintypes.HINSTANCE, ctypes.c_void_p)
SendMessageTimeoutW = _proto(
    user32, "SendMessageTimeoutW", LRESULT,
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
    ctypes.POINTER(ULONG_PTR),
)



class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


GetLastInputInfo = _proto(user32, "GetLastInputInfo", wintypes.BOOL, ctypes.POINTER(LASTINPUTINFO))
GetTickCount = _proto(kernel32, "GetTickCount", wintypes.DWORD)

WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_POPUP = 0x80000000
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_VSCROLL = 0x00200000
WS_EX_CLIENTEDGE = 0x00000200
ES_MULTILINE = 0x0004
ES_AUTOVSCROLL = 0x0040
ES_WANTRETURN = 0x1000
WM_DESTROY = 0x0002
WM_SIZE = 0x0005
WM_SETFOCUS = 0x0007
WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_COMMAND = 0x0111
WM_APP_COMMAND = 0x8000 + 7
EN_CHANGE = 0x0300
SW_SHOW = 5
SW_SHOWNOACTIVATE = 4
SMTO_ABORTIFHUNG = 0x0002
COLOR_WINDOW = 5
IDC_ARROW = 32512
CREATE_NO_WINDOW = 0x08000000
VK_F24 = 0x87
SHIFT_SCAN = 0x2A

TITLE = "Aurelia Voice typer check"
CLASS_NAME = "AureliaVoiceTyperCheck"


# ------------------------------------------------------------------- child process


def child_main() -> int:
    """Two top-level windows with an EDIT each; commands arrive on stdin, replies on stdout."""
    hinst = GetModuleHandleW(None)
    edits: dict[int, int] = {}  # top-level hwnd -> its EDIT
    names: dict[str, int] = {}
    commands: queue.SimpleQueue[str] = queue.SimpleQueue()
    trigger: dict[str, str] = {}  # word -> window to switch to once edit A ends with it

    def reply(line: str) -> None:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()

    def text_of(hwnd: int) -> str:
        buf = ctypes.create_unicode_buffer(4096)
        GetWindowTextW(hwnd, buf, len(buf))
        return buf.value

    def activate(hwnd: int) -> bool:
        # Windows only lets the foreground process move the foreground. Attaching to the
        # current foreground thread's input state lets us take it from there.
        me = GetCurrentThreadId()
        for _ in range(10):
            if GetForegroundWindow() == hwnd:
                break
            fg = GetForegroundWindow()
            fg_tid = GetWindowThreadProcessId(fg, None) if fg else 0
            attached = bool(fg_tid and fg_tid != me and AttachThreadInput(me, fg_tid, True))
            try:
                ShowWindow(hwnd, SW_SHOW)
                BringWindowToTop(hwnd)
                SetForegroundWindow(hwnd)
            finally:
                if attached:
                    AttachThreadInput(me, fg_tid, False)
            if GetForegroundWindow() != hwnd:
                time.sleep(0.05)
        if hwnd in edits:
            SetFocus(edits[hwnd])
        return GetForegroundWindow() == hwnd

    def handle(line: str) -> None:
        parts = line.split()
        if not parts:
            return
        cmd = parts[0]
        if cmd == "activate":
            ok = activate(names[parts[1]])
            reply(f"activated {parts[1]} {int(ok)}")
        elif cmd == "clear":
            trigger.clear()
            for edit in edits.values():
                SetWindowTextW(edit, "")
            reply("cleared")
        elif cmd == "arm":  # arm <window> <word>: switch to <window> when edit A ends with <word>
            trigger[parts[2]] = parts[1]
            reply("armed")
        elif cmd == "quit":
            restore = int(parts[1]) if len(parts) > 1 else 0
            if is_window(restore):
                activate(restore)  # we're in front, so we may hand focus back
            reply("bye")
            for hwnd in list(edits):
                DestroyWindow(hwnd)

    @WNDPROC
    def wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_SETFOCUS and hwnd in edits:
            SetFocus(edits[hwnd])
            return 0
        if msg == WM_SIZE and hwnd in edits:
            width, height = lparam & 0xFFFF, (lparam >> 16) & 0xFFFF
            MoveWindow(edits[hwnd], 6, 6, max(0, width - 12), max(0, height - 12), True)
            return 0
        if msg == WM_COMMAND and (wparam >> 16) == EN_CHANGE and trigger and lparam == edits.get(names.get("A", 0)):
            current = text_of(lparam)
            for word, window in list(trigger.items()):
                if current.endswith(word):
                    del trigger[word]
                    # Switch right after the word's last character, i.e. in the gap
                    # between two SendInput calls, so the test is deterministic.
                    reply(f"switched {window} {int(activate(names[window]))}")
            return 0
        if msg == WM_APP_COMMAND:
            while True:
                try:
                    handle(commands.get_nowait())
                except queue.Empty:
                    break
            return 0
        if msg == WM_DESTROY:
            edits.pop(hwnd, None)
            if not edits:
                PostQuitMessage(0)
            return 0
        return DefWindowProcW(hwnd, msg, wparam, lparam)

    wc = WNDCLASSW()
    wc.lpfnWndProc = wndproc
    wc.hInstance = hinst
    wc.hCursor = LoadCursorW(None, IDC_ARROW)
    wc.hbrBackground = COLOR_WINDOW + 1
    wc.lpszClassName = CLASS_NAME
    if not RegisterClassW(ctypes.byref(wc)):
        reply(f"error RegisterClassW {ctypes.get_last_error()}")
        return 1

    for index, name in enumerate("AB"):
        hwnd = CreateWindowExW(
            0, CLASS_NAME, f"{TITLE}: {name}", WS_OVERLAPPEDWINDOW,
            40 + index * 500, 40, 480, 220, None, None, hinst, None,
        )
        edit = CreateWindowExW(
            WS_EX_CLIENTEDGE, "EDIT", "",
            WS_CHILD | WS_VISIBLE | WS_VSCROLL | ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN,
            6, 6, 440, 160, hwnd, None, hinst, None,
        )
        if not hwnd or not edit:
            reply(f"error CreateWindowExW {ctypes.get_last_error()}")
            return 1
        edits[hwnd] = edit
        names[name] = hwnd
        # The first ShowWindow in a process may obey the parent's STARTUPINFO instead.
        ShowWindow(hwnd, SW_SHOW)
        ShowWindow(hwnd, SW_SHOW)

    def read_stdin() -> None:
        for raw in sys.stdin:
            commands.put(raw.strip())
            PostMessageW(names["A"], WM_APP_COMMAND, 0, 0)
        commands.put("quit")  # parent went away
        PostMessageW(names["A"], WM_APP_COMMAND, 0, 0)

    def watchdog() -> None:  # never outlive a wedged parent
        time.sleep(60)
        commands.put("quit")
        PostMessageW(names["A"], WM_APP_COMMAND, 0, 0)

    threading.Thread(target=read_stdin, daemon=True).start()
    threading.Thread(target=watchdog, daemon=True).start()

    ok = activate(names["A"])
    a, b = names["A"], names["B"]
    # Our own pid: a venv's Scripts\python.exe is a launcher that runs the real
    # interpreter as *its* child, so Popen.pid is not the process owning the windows.
    reply(f"ready {a} {edits[a]} {b} {edits[b]} {int(ok)} {os.getpid()}")

    msg = MSG()
    while GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        TranslateMessage(ctypes.byref(msg))
        DispatchMessageW(ctypes.byref(msg))
    return 0


# ------------------------------------------------------------------ parent process


class Check:
    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def __call__(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}{'  ' + detail if detail else ''}", flush=True)
        return bool(ok)

    @property
    def failed(self) -> list[str]:
        return [name for name, ok, _ in self.results if not ok]


def wait_for(predicate: Callable[[], bool], timeout: float, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


def read_edit(hwnd: int) -> str:
    """Text of another process's EDIT; WM_GETTEXT is marshalled across processes by Windows."""
    result = ULONG_PTR(0)
    if not SendMessageTimeoutW(hwnd, WM_GETTEXTLENGTH, 0, 0, SMTO_ABORTIFHUNG, 2000, ctypes.byref(result)):
        raise OSError(f"WM_GETTEXTLENGTH failed: {ctypes.get_last_error()}")
    buf = ctypes.create_unicode_buffer(result.value + 2)
    if not SendMessageTimeoutW(
        hwnd, WM_GETTEXT, len(buf), ctypes.addressof(buf), SMTO_ABORTIFHUNG, 2000, ctypes.byref(result)
    ):
        raise OSError(f"WM_GETTEXT failed: {ctypes.get_last_error()}")
    return buf.value.replace("\r\n", "\n")


class Child:
    def __init__(self) -> None:
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 1  # SW_SHOWNORMAL
        self.proc = subprocess.Popen(
            [sys.executable, "-I", str(Path(__file__).resolve()), "--child"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            creationflags=CREATE_NO_WINDOW,
            startupinfo=startup,
            cwd=str(Path(__file__).resolve().parents[1]),
        )
        self.lines: queue.SimpleQueue[str] = queue.SimpleQueue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.put(line.strip())

    def send(self, line: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def expect(self, prefix: str, timeout: float = 5.0) -> list[str]:
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"child never said {prefix!r}")
            try:
                line = self.lines.get(timeout=left)
            except queue.Empty:
                continue
            if line.startswith("error"):
                raise RuntimeError(f"child: {line}")
            if line.split()[0] == prefix:
                return line.split()[1:]

    def command(self, line: str, answer: str, timeout: float = 5.0) -> list[str]:
        self.send(line)
        return self.expect(answer, timeout)

    def close(self, restore_hwnd: int) -> None:
        if self.proc.poll() is None:
            try:
                self.command(f"quit {restore_hwnd}", "bye", 3.0)
            except Exception:  # noqa: BLE001
                pass
            try:
                self.proc.wait(3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(3.0)


def user_idle_seconds() -> float:
    info = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
    if not GetLastInputInfo(ctypes.byref(info)):
        return 1e9
    return ((GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def wait_until_user_idle(quiet: float = 2.0, timeout: float = 20.0) -> bool:
    """Don't grab focus while someone is typing: their keys would land in the test windows."""
    deadline = time.monotonic() + timeout
    while user_idle_seconds() < quiet:
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def release_modifiers() -> None:
    """Belt and braces: make sure no modifier we may have injected stays logically down."""
    for vk in (VK_SHIFT, VK_LSHIFT, VK_RSHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN):
        if is_key_down(vk):
            send_input([key_input(vk, 0, KEYEVENTF_KEYUP)])


def _arg(name: str, default: float) -> float:
    """--quiet S (idle time required before starting), --wait S (how long to wait for it)."""
    if name in sys.argv[:-1]:
        return float(sys.argv[sys.argv.index(name) + 1])
    return default


def main() -> int:  # noqa: C901, PLR0915 - a linear script reads best here
    from npu_dictate.hotkey import HotkeyListener
    from npu_dictate.typer import MSG_TARGET_CLOSED, MSG_WAITING_MODIFIERS, Typer, TyperState

    if hasattr(sys.stdout, "reconfigure"):  # emoji in the report, even when piped
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    check = Check()
    print("Win32 basics")
    check("sizeof(INPUT) == 40", ctypes.sizeof(INPUT) == 40, str(ctypes.sizeof(INPUT)))
    rss = process_rss_bytes()
    check("process_rss_bytes()", rss > 5_000_000, f"{rss / 2**20:.1f} MiB")
    check("animations_enabled() is bool", isinstance(animations_enabled(), bool), str(animations_enabled()))
    me_elevated = current_process_elevated()
    check("current_process_elevated()", is_process_elevated(os.getpid()) == me_elevated, str(me_elevated))
    check("is_process_elevated(no such pid) is None", is_process_elevated(0) is None and is_process_elevated(0x7FFFFFF0) is None)
    set_app_user_model_id("Aurelia.Voice.TyperCheck")

    if any(is_key_down(vk) for vk in (VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN)):
        print("A modifier key is held right now; release it and run again.")
        return 2

    quiet = _arg("--quiet", 2.0)
    print(f"Waiting for {quiet:g} s without keyboard/mouse input before taking focus...", flush=True)
    if not wait_until_user_idle(quiet, _arg("--wait", 20.0)):
        print("Keyboard or mouse is in use; run again when you can leave it alone for ~5 s.")
        return 2

    @contextlib.contextmanager
    def section(title: str):  # noqa: ANN202
        print(title, flush=True)
        try:
            yield
        except Exception as exc:  # noqa: BLE001 - record and carry on with the next section
            check(f"{title}: ran to the end", False, repr(exc))

    states: list[tuple[TyperState, str | None]] = []
    typer = Typer(on_state=lambda state, message: states.append((state, message)))
    typer.start()

    hotkey_events: queue.SimpleQueue[tuple] = queue.SimpleQueue()
    listeners: list[HotkeyListener] = []

    original_fg = get_foreground_window()
    child = Child()
    try:
        ready = child.expect("ready", 10.0)
        win_a, edit_a, win_b, edit_b = (int(x) for x in ready[:4])
        if not check("child window A is in the foreground", ready[4] == "1" and get_foreground_window() == win_a):
            return 1

        def fresh() -> None:
            """Each section starts from empty edits, A in front, nothing queued."""
            typer.clear()
            typer.wait_idle(1.0)
            child.command("clear", "cleared")
            child.command("activate A", "activated")
            states.clear()

        def who_has_focus() -> str:
            fg = get_foreground_window()
            return f"foreground: {get_class_name(fg)!r} {get_window_text(fg)!r}"

        with section("Win32 helpers on the child's windows"):
            check("get_class_name()", get_class_name(win_a) == CLASS_NAME, get_class_name(win_a))
            check("get_window_text()", get_window_text(win_a) == f"{TITLE}: A", get_window_text(win_a))
            check("get_root_owner(edit) == its window", get_root_owner(edit_a) == win_a)
            child_pid = int(ready[5])
            check("get_window_thread_process_id()", get_window_thread_process_id(win_a)[1] == child_pid,
                  f"window pid {child_pid}, Popen pid {child.proc.pid}")
            check("is_window()", is_window(win_a) and not is_window(0))
            check("is_process_elevated(child) == ours", is_process_elevated(child_pid) == me_elevated)

        with section("Typer: exact text"):
            text = "Hello, world! Café — naïve 👋\nSecond line."
            typer.set_target(win_a)
            states.clear()
            started = time.monotonic()
            typer.type_text(text)
            drained = typer.wait_idle(10.0)
            arrived = wait_for(lambda: read_edit(edit_a) == text, 3.0)
            check("queue drained", drained, f"{time.monotonic() - started:.2f} s" + ("" if drained else f"; {who_has_focus()}"))
            check("exact text arrived (accents, em dash, emoji, newline)", arrived, repr(read_edit(edit_a)))
            wait_for(lambda: states and states[-1][0] is TyperState.IDLE, 1.0)
            check("states TYPING -> IDLE", [s for s, _ in states] == [TyperState.TYPING, TyperState.IDLE], str(states))

        with section("Typer: target lock"):
            fresh()
            child.command("arm B three", "armed")
            words = "one two three four five six seven eight nine ten eleven twelve"
            typer.type_delay_ms = 60
            typer.type_text(words)
            switched = child.expect("switched", 5.0)
            check("focus moved to B right after 'three'", switched == ["B", "1"] and get_foreground_window() == win_b)
            lost = wait_for(lambda: (TyperState.TARGET_LOST, None) in states, 1.0)
            check("TARGET_LOST reported", lost, str(states))
            time.sleep(0.4)
            check("typing paused while B is in front", read_edit(edit_a) == "one two three", repr(read_edit(edit_a)))
            check("nothing typed into B", read_edit(edit_b) == "", repr(read_edit(edit_b)))
            check("rest is still queued", typer.pending == " four five six seven eight nine ten eleven twelve", repr(typer.pending))
            child.command("activate A", "activated")
            drained = typer.wait_idle(5.0)
            arrived = wait_for(lambda: read_edit(edit_a) == words, 3.0)
            check("rest arrived after A came back", drained and arrived, repr(read_edit(edit_a)))
            check("still nothing in B", read_edit(edit_b) == "")
            wait_for(lambda: states and states[-1][0] is TyperState.IDLE, 1.0)
            kinds = [s for s, _ in states]
            check(
                "states TYPING -> TARGET_LOST -> TYPING -> IDLE",
                kinds == [TyperState.TYPING, TyperState.TARGET_LOST, TyperState.TYPING, TyperState.IDLE],
                str(kinds),
            )
            typer.type_delay_ms = 8

        with section("Typer: modifier wait (injected Shift)"):
            fresh()
            typer.MODIFIER_REPORT_AFTER_S = 0.15  # instance override; the app uses 2 s
            try:
                down = send_input([key_input(VK_SHIFT, SHIFT_SCAN, 0)])
                check("Shift is held (injected)", down == 1 and is_key_down(VK_SHIFT))
                typer.type_text("abc def")
                time.sleep(0.3)
                check("nothing typed while Shift is held", read_edit(edit_a) == "", repr(read_edit(edit_a)))
                check("text still queued", typer.pending == "abc def", repr(typer.pending))
                check(
                    "WAITING_MODIFIERS reported",
                    (TyperState.WAITING_MODIFIERS, MSG_WAITING_MODIFIERS) in states,
                    str(states),
                )
            finally:
                send_input([key_input(VK_SHIFT, SHIFT_SCAN, KEYEVENTF_KEYUP)])
                release_modifiers()
            check("Shift released", not is_key_down(VK_SHIFT))
            drained = typer.wait_idle(3.0)
            check("typing resumed after release", drained and wait_for(lambda: read_edit(edit_a) == "abc def", 2.0),
                  repr(read_edit(edit_a)))
            del typer.MODIFIER_REPORT_AFTER_S

        with section("Overlay window style"):
            # Created topmost like Qt.WindowStaysOnTopHint does: Windows may ignore a later
            # SetWindowPos(HWND_TOPMOST) from a background process (see win32.py).
            static = CreateWindowExW(
                WS_EX_TOPMOST, "STATIC", "overlay style probe", WS_POPUP, 60, 300, 220, 60,
                None, None, GetModuleHandleW(None), None,
            )
            try:
                # Same order as the overlay: shown without activation first, then restyled.
                ShowWindow(static, SW_SHOWNOACTIVATE)
                check("showing it doesn't take focus", get_foreground_window() == win_a)
                before = GetWindowLongPtrW(static, GWL_EXSTYLE)
                set_noactivate_toolwindow(static)
                style = GetWindowLongPtrW(static, GWL_EXSTYLE)
                wanted = WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
                check("set_noactivate_toolwindow() sets the ex-styles", style & wanted == wanted,
                      f"{hex(before)} -> {hex(style)}")
                check("restyling doesn't take focus", get_foreground_window() == win_a)
                build = sys.getwindowsversion().build
                corners = set_round_corners(static)
                check("set_round_corners()", corners == (build >= 22000), f"{corners} on build {build}")
                dark, backdrop = try_set_dark_mode(static), try_set_backdrop(static)
                check("try_set_backdrop() (acrylic)", backdrop == (build >= 22621), f"dark={dark} backdrop={backdrop}")
                check("DWM helpers return False on a dead window", not try_set_backdrop(0) and not set_round_corners(0))
            finally:
                DestroyWindow(static)

        with section("Hotkey listener"):
            combo = "ctrl+alt+shift+f24"

            def make_listener(tag: str) -> HotkeyListener:
                listener = HotkeyListener(
                    on_pressed=lambda: hotkey_events.put((tag, "pressed")),
                    on_result=lambda hk, ok, err: hotkey_events.put((tag, "result", hk, ok, err)),
                )
                listeners.append(listener)
                listener.start()
                return listener

            def next_event(timeout: float = 2.0) -> tuple:
                try:
                    return hotkey_events.get(timeout=timeout)
                except queue.Empty:
                    return ("timeout",)

            first, second = make_listener("first"), make_listener("second")
            first.register(combo)
            event = next_event()
            check("register() reports ok", event == ("first", "result", combo, True, None), str(event))
            check("current is set", first.current == combo, str(first.current))
            second.register(combo)
            event = next_event()
            check(
                "conflict reported as 'already used by another app'",
                event == ("second", "result", combo, False, "Ctrl + Alt + Shift + F24 is already used by another app"),
                str(event),
            )
            first.register("ctrl+banana")
            event = next_event()
            check("parse error reported, old hotkey kept", event[3] is False and "banana" in event[4] and first.current == combo,
                  str(event))

            presses = [key_input(VK_CONTROL), key_input(VK_MENU), key_input(VK_SHIFT), key_input(VK_F24)]
            releases = [key_input(vk, 0, KEYEVENTF_KEYUP) for vk in (VK_F24, VK_SHIFT, VK_MENU, VK_CONTROL)]
            try:
                sent = send_input(presses + releases)  # one call: user input can't interleave
            finally:
                if any(is_key_down(vk) for vk in (VK_CONTROL, VK_MENU, VK_SHIFT, VK_F24)):
                    send_input(releases)
                release_modifiers()
            event = next_event()
            check("injected Ctrl+Alt+Shift+F24 fires on_pressed", sent == 8 and event == ("first", "pressed"), str(event))

            first.suspend()
            time.sleep(0.2)  # suspend() is async and has no callback; let first's thread act on it
            second.register(combo)
            event = next_event()
            check("suspend() frees the combo", event == ("second", "result", combo, True, None), str(event))
            second.stop()
            first.resume()
            event = next_event()
            check("resume() re-registers and reports again", event == ("first", "result", combo, True, None), str(event))
            third = make_listener("third")
            third.register(combo)
            event = next_event()
            check("combo is really held again after resume", event[:4] == ("third", "result", combo, False), str(event))
            for listener in listeners:
                listener.stop()
            check("stop() ends the threads", all(not (lst._thread and lst._thread.is_alive()) for lst in listeners))
            check("stop() unregisters", first.current is None)
    finally:
        for listener in listeners:
            listener.stop()
        release_modifiers()
        child.close(original_fg)

    with section("Typer: closed target"):
        states.clear()
        typer.set_target(win_a)  # destroyed with the child
        typer.type_text("x")
        blocked = wait_for(lambda: (TyperState.BLOCKED, MSG_TARGET_CLOSED) in states, 2.0)
        check("BLOCKED('...was closed') reported", blocked, str(states))
        check("text kept queued", typer.pending == "x", repr(typer.pending))
        typer.clear()
        check("clear() empties the queue", typer.wait_idle(1.0) and typer.pending == "")
        check("IDLE reported after clear()", wait_for(lambda: states[-1][0] is TyperState.IDLE, 1.0), str(states))
        typer.stop()

    check("child process exited", child.proc.poll() is not None)
    check("no modifier left held", not any(is_key_down(vk) for vk in (VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN)))

    total, failed = len(check.results), check.failed
    print(f"\n{total - len(failed)}/{total} checks passed" + (f"; FAILED: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    if "--child" in sys.argv:
        sys.exit(child_main())
    sys.exit(main())
