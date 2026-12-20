# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""End-to-end check of the real app, driven the way Aurelia drives it (managed mode, JSON lines).

    python tools\\e2e_check.py [--skip-cold] [--quiet 6]

A spoken WAV stands in for the microphone (NPU_DICTATE_TEST_AUDIO), and text is typed into a
throwaway Win32 window, so nothing reaches your real apps. The run uses its own config folder and
a hotkey nobody else uses (Ctrl+Alt+Shift+F23), so it can run beside a copy you are using.

It takes the keyboard focus for a minute or two: it waits until you've been idle for --quiet
seconds before starting, and you shouldn't type until it finishes.

Checks (SPEC M3 / M3b / M6): hello and load; hotkey → Listening in under 150 ms; words typed into
the window that had focus; the overlay never takes focus, even when clicked; target lost pauses
and resumes typing; idle unload → cold start keeps the words said while loading; a forced load
failure leaves the app running; quit and stdin end-of-file both exit with code 0.
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from npu_dictate import win32  # noqa: E402
from npu_dictate.hotkey import parse_hotkey  # noqa: E402
from npu_dictate.stabilizer import loose_key  # noqa: E402
from typer_check import Check, Child, read_edit, release_modifiers, wait_for, wait_until_user_idle  # noqa: E402

TEST_HOTKEY = "ctrl+alt+shift+f23"
AUDIO = Path(r"C:\npu\testaudio")
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.FindWindowW.restype = wintypes.HWND
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]


def words(text: str) -> list[str]:
    return [k for k in (loose_key(w) for w in text.split()) if k]


def wer(ref: list[str], hyp: list[str]) -> float:
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
    return d[len(hyp)] / max(1, len(ref))


class Sidecar:
    """Spawns `python -m npu_dictate --managed` exactly as Aurelia does, and records its events."""

    def __init__(self, home: Path, wav: Path) -> None:
        env = dict(os.environ, NPU_DICTATE_HOME=str(home), NPU_DICTATE_TEST_AUDIO=str(wav),
                   PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        self.proc = subprocess.Popen([sys.executable, "-m", "npu_dictate", "--managed"], cwd=str(ROOT), env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     creationflags=0x08000000)  # CREATE_NO_WINDOW
        self.events: list[dict] = []
        self.q: queue.SimpleQueue[dict] = queue.SimpleQueue()
        self.lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=lambda: self.proc.stderr.read(), daemon=True).start()

    def _read(self) -> None:
        for raw in self.proc.stdout:
            try:
                ev = json.loads(raw.decode("utf-8"))
            except ValueError:
                print("   ! non-JSON line from the sidecar:", raw[:120])
                continue
            ev["_t"] = time.perf_counter()
            with self.lock:
                self.events.append(ev)
            self.q.put(ev)

    def send(self, obj: dict) -> None:
        self.proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def last(self, name: str) -> dict | None:
        with self.lock:
            for ev in reversed(self.events):
                if ev.get("event") == name:
                    return ev
        return None

    def wait(self, pred, timeout: float, history: bool = False) -> dict | None:
        """Wait for a matching event that arrives after the last drain() (or anywhere in the
        history, for once-only events like hello). Old events must never satisfy a new wait."""
        deadline = time.monotonic() + timeout
        if history:
            with self.lock:
                for ev in self.events:
                    if pred(ev):
                        return ev
        while time.monotonic() < deadline:
            try:
                ev = self.q.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                return None
            if pred(ev):
                return ev
        return None

    def wait_status(self, timeout: float, **want) -> dict | None:
        return self.wait(lambda e: e.get("event") == "status" and all(e.get(k) == v for k, v in want.items()), timeout)

    def drain(self) -> None:
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                return


OVERLAY_PID = [0]   # the test sidecar's real interpreter (from its hello), so we never pick up
                    # the overlay of another copy that may be running beside the test


def overlay_hwnd() -> int:
    """The test sidecar's top-level window titled "Aurelia Voice" (the overlay)."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if hwnd and win32.get_window_text(hwnd) == "Aurelia Voice":
            _, pid = win32.get_window_thread_process_id(hwnd)
            if pid == OVERLAY_PID[0]:
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(visit, 0)
    return int(found[0]) if found else 0


def session_locked() -> bool:
    """True while the lock screen is up: then no app gets focus, hotkeys or keystrokes."""
    fg = win32.get_foreground_window()
    if not fg or win32.get_window_text(fg) == "Windows Default Lock Screen":
        return True   # Windows reports no foreground window while the secure desktop is up
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    desk = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
    if not desk:
        return True
    try:
        return not user32.SwitchDesktop(desk)
    finally:
        user32.CloseDesktop(desk)


def kill_tree(proc: subprocess.Popen) -> None:
    """The venv's python.exe is a launcher with the real interpreter as its child: kill both."""
    if proc.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def click(x: int, y: int) -> None:
    """A real left click at screen (x, y) through SendInput."""
    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    user32.SetCursorPos(x, y)
    time.sleep(0.05)
    seq = (INPUT * 2)()
    for i, flag in enumerate((0x0002, 0x0004)):  # LEFTDOWN, LEFTUP
        seq[i].type = 0
        seq[i].mi = MOUSEINPUT(0, 0, 0, flag, 0, 0)
    user32.SendInput(2, seq, ctypes.sizeof(INPUT))


def press_hotkey(hotkey: str) -> None:
    mods, vk = parse_hotkey(hotkey)
    order = [(win32.MOD_CONTROL, win32.VK_CONTROL), (win32.MOD_ALT, win32.VK_MENU), (win32.MOD_SHIFT, win32.VK_SHIFT)]
    held = [v for m, v in order if mods & m]
    try:
        win32.send_input([win32.key_input(v) for v in held] + [win32.key_input(vk)])
        time.sleep(0.03)
        win32.send_input([win32.key_input(vk, 0, win32.KEYEVENTF_KEYUP)])
    finally:
        win32.send_input([win32.key_input(v, 0, win32.KEYEVENTF_KEYUP) for v in reversed(held)])
        release_modifiers()


class FocusWatch:
    """Samples the foreground window every 15 ms and records anything that isn't the target."""

    def __init__(self, target: int, allow: set[int] = frozenset()) -> None:
        self.target, self.allow, self.bad = target, set(allow), []
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            fg = win32.get_root_owner(win32.get_foreground_window())
            if fg and fg != self.target and fg not in self.allow:
                self.bad.append((round(time.perf_counter(), 3), fg, win32.get_window_text(fg)))
            time.sleep(0.015)

    def stop(self) -> list:
        self._stop.set()
        self._t.join(1)
        return self.bad


def grab(hwnd: int, path: Path) -> None:
    """Screenshot of a window's rectangle (the overlay), for eyeballing the real thing."""
    try:
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance() or QGuiApplication([])
        l, t, r, b = window_rect(hwnd)
        screen = QGuiApplication.screenAt(__import__("PySide6.QtCore", fromlist=["QPoint"]).QPoint((l + r) // 2, (t + b) // 2)) or app.primaryScreen()
        geo = screen.geometry()
        ratio = screen.devicePixelRatio()
        pix = screen.grabWindow(0, int((l - geo.x()) / ratio), int((t - geo.y()) / ratio), int((r - l) / ratio), int((b - t) / ratio))
        pix.save(str(path))
    except Exception as exc:  # noqa: BLE001
        print("   (screenshot failed:", exc, ")")


def main() -> int:  # noqa: C901, PLR0915
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    skip_cold = "--skip-cold" in sys.argv
    quiet = float(sys.argv[sys.argv.index("--quiet") + 1]) if "--quiet" in sys.argv else 6.0
    shots = Path(tempfile.gettempdir()) / "aurelia-voice-e2e"
    shots.mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="aurelia-voice-e2e-"))
    (home / "config.json").write_text(json.dumps({"hotkey": TEST_HOTKEY, "theme": "jellyfish", "show_splash_on_launch": True,
                                                  "idle_unload_minutes": 1}), encoding="utf-8")
    wav = AUDIO / "test.wav"
    expected = (AUDIO / "test.txt").read_text(encoding="utf-8-sig")
    check = Check()
    previous_fg = win32.get_foreground_window()

    print(f"config: {home}\nscreenshots: {shots}\n")
    print("1. Launch")
    side = Sidecar(home, wav)
    hello = side.wait(lambda e: e.get("event") == "hello", 20, history=True)
    check("hello received with config, models and microphones", bool(hello and hello.get("config") and "models" in hello and "microphones" in hello))
    if not hello:
        return 1
    OVERLAY_PID[0] = int(hello["pid"])
    hk = side.wait(lambda e: e.get("event") == "hotkey", 10, history=True)
    check("hotkey registered", bool(hk and hk.get("ok")), str(hk and hk.get("display")))
    loading = side.wait(lambda e: e.get("event") == "status" and e.get("model") == "LOADING", 10, history=True)
    check("status LOADING at launch", loading is not None)
    time.sleep(0.6)
    ov = overlay_hwnd()
    check("launch splash visible", bool(ov and user32.IsWindowVisible(ov)))
    if ov:
        grab(ov, shots / "1-launch-splash.png")
    ready = side.wait_status(60, model="READY")
    check("status READY", ready is not None, f"after {ready['_t'] - loading['_t']:.1f}s" if ready and loading else "")
    time.sleep(1.8)
    check("splash fades out after Ready", not (ov and user32.IsWindowVisible(ov)))

    child = None
    try:
        if session_locked():
            print("The screen is locked, so no window can take the focus or receive keystrokes. "
                  "Unlock it and run this again.")
            return 2
        if not wait_until_user_idle(quiet, 120):
            print("You're using the computer; stopping before taking the focus.")
            return 2
        child = Child()
        ready_line = child.expect("ready", 10)
        a, edit_a, b, edit_b = (int(x) for x in ready_line[:4])
        check("test window A has focus", win32.get_root_owner(win32.get_foreground_window()) == a)

        print("\n2. Hot dictation through the real hotkey")
        side.drain()
        watch = FocusWatch(a)
        t0 = time.perf_counter()
        press_hotkey(TEST_HOTKEY)
        shown = wait_for(lambda: user32.IsWindowVisible(overlay_hwnd()), 2.0, 0.002)
        appear_ms = (time.perf_counter() - t0) * 1000
        check("overlay shows Listening within 150 ms", shown and appear_ms < 150, f"{appear_ms:.0f} ms")
        st = side.wait_status(2, dictating=True)
        check("status dictating", st is not None)
        time.sleep(3.0)
        ov = overlay_hwnd()
        grab(ov, shots / "2-transcribing.png")
        l, t, r, b2 = window_rect(ov)
        click((l + r) // 2 - 60, (t + b2) // 2 + 10)   # click the pill's body (not the ✕)
        time.sleep(0.3)
        check("clicking the overlay leaves the focus in window A", win32.get_root_owner(win32.get_foreground_window()) == a)
        typed_before_click = read_edit(edit_a)
        # let the clip play out (7 s + 1.5 s tail) and the final pass type the rest
        wait_for(lambda: words(read_edit(edit_a)) and len(words(read_edit(edit_a))) >= len(words(expected)) - 2, 20, 0.2)
        time.sleep(1.0)
        press_hotkey(TEST_HOTKEY)
        stopped = side.wait_status(10, dictating=False)
        bad = watch.stop()
        time.sleep(0.4)
        text = read_edit(edit_a)
        score = wer(words(expected), words(text))
        check("dictation stopped", stopped is not None)
        check("typing continued after the click", len(text) > len(typed_before_click))
        check("words typed into window A", score <= 0.15, f"WER {score * 100:.0f}%: {text.strip()!r}")
        check("text starts with the leading space", text.startswith(" "))
        check("overlay never took the focus", not bad, str(bad[:3]))
        time.sleep(0.6)
        check("overlay hidden after finishing", not user32.IsWindowVisible(overlay_hwnd()))

        print("\n3. Target lost, then found")
        child.command("clear", "cleared")
        child.command("arm B quick", "armed")
        side.drain()
        side.send({"cmd": "toggle"})
        switched = child.expect("switched", 20)
        check("focus moved to window B mid-dictation", switched == ["B", "1"])
        time.sleep(2.5)
        in_b = read_edit(edit_b)
        check("nothing typed into window B", in_b == "", repr(in_b))
        frozen = read_edit(edit_a)
        time.sleep(1.5)
        check("typing paused while A is not in front", read_edit(edit_a) == frozen)
        child.command("activate A", "activated")
        wait_for(lambda: len(words(read_edit(edit_a))) >= len(words(expected)) - 2, 20, 0.2)
        side.drain()
        side.send({"cmd": "stop"})
        check("finished cleanly", side.wait_status(10, dictating=False) is not None)
        time.sleep(0.4)   # SendInput is asynchronous: let the last keystrokes land
        text = read_edit(edit_a)
        check("the held text arrived after coming back", wer(words(expected), words(text)) <= 0.15, repr(text.strip()))
        check("window B still empty", read_edit(edit_b) == "")
        child.close(previous_fg)
        child = None

        if not skip_cold:
            print("\n4. Idle unload, then a cold start keeps the words said while loading")
            side.drain()
            unloaded = side.wait_status(80, model="UNLOADED")
            check("model unloaded after 1 idle minute", unloaded is not None)
            if not wait_until_user_idle(quiet, 120):
                print("You're using the computer; skipping the cold-start typing check.")
            else:
                child = Child()
                a, edit_a, *_ = (int(x) for x in child.expect("ready", 10)[:2])
                side.drain()
                side.send({"cmd": "toggle"})
                cold = side.wait_status(3, model="LOADING")
                check("cold hotkey: loading while recording", cold is not None)
                time.sleep(0.4)
                grab(overlay_hwnd(), shots / "4-cold-loading.png")
                check("model READY again", side.wait_status(30, model="READY") is not None)
                wait_for(lambda: len(words(read_edit(edit_a))) >= len(words(expected)) - 2, 25, 0.2)
                side.drain()
                side.send({"cmd": "stop"})
                check("finished cleanly", side.wait_status(10, dictating=False) is not None)
                time.sleep(0.4)
                text = read_edit(edit_a)
                first = words(expected)[:3]
                check("first words (said during the load) were typed", words(text)[:3] == first, repr(text.strip()))
                check("whole clip typed", wer(words(expected), words(text)) <= 0.15)
                child.close(previous_fg)
                child = None

        print("\n5. Forced load failure")
        empty = home / "empty-model"
        empty.mkdir()
        good = hello["config"]["model_dir"]
        side.drain()
        side.send({"cmd": "set", "values": {"model_dir": str(empty)}})
        failed = side.wait(lambda e: e.get("event") == "status" and e.get("error"), 30)
        check("load failure reported", failed is not None, str(failed and failed.get("error")))
        time.sleep(0.5)
        ov = overlay_hwnd()
        if ov and user32.IsWindowVisible(ov):
            grab(ov, shots / "5-error.png")
        check("error overlay shown", bool(ov and user32.IsWindowVisible(ov)))
        check("app still running", side.proc.poll() is None)
        side.send({"cmd": "set", "values": {"model_dir": good}})
        check("recovers when the model is fixed", side.wait_status(60, model="READY") is not None)

        print("\n6. Quit")
        side.send({"cmd": "quit"})
        try:
            code = side.proc.wait(5)
        except subprocess.TimeoutExpired:
            code = None
        check("quit exits with code 0", code == 0, str(code))
        side2 = Sidecar(home, wav)
        side2.wait(lambda e: e.get("event") == "hello", 20, history=True)
        side2.proc.stdin.close()   # Aurelia vanished
        try:
            code = side2.proc.wait(8)
        except subprocess.TimeoutExpired:
            code = None
            side2.proc.kill()
        check("stdin end-of-file exits with code 0", code == 0, str(code))
    finally:
        if child is not None:
            child.close(previous_fg)
        release_modifiers()
        kill_tree(side.proc)

    failed = check.failed
    print(f"\n{len(check.results) - len(failed)}/{len(check.results)} passed" + (f"; FAILED: {failed}" if failed else ""))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
