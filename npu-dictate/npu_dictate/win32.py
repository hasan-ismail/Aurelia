# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Win32 declarations shared by the typer, the hotkey thread and the overlay.

Hand-written ctypes instead of pywin32 keeps the venv small and every call explicit.
Every function gets ``argtypes``/``restype`` because ctypes otherwise passes and returns
a C ``int``: on x64 that silently truncates HWND, WPARAM, LPARAM and LONG_PTR values,
which works until a handle happens to be large and then fails in confusing ways.
Each DLL is loaded through its own ``WinDLL`` instance so these prototypes can never
clash with prototypes that other code sets on the shared ``ctypes.windll`` objects.
"""

from __future__ import annotations

import ctypes
import functools
import logging
import sys
from collections.abc import Sequence
from ctypes import wintypes

if sys.platform != "win32":  # pragma: no cover - the whole app is Windows-only
    raise ImportError("npu_dictate.win32 only works on Windows")

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------- types

ULONG_PTR = ctypes.c_size_t
LONG_PTR = ctypes.c_ssize_t
LRESULT = LONG_PTR
# Not ctypes.HRESULT: that type raises OSError on failure codes, and the DWM/shell
# helpers below must report failure by return value instead.
HRESULT = ctypes.c_long

# ----------------------------------------------------------------------- constants

# SendInput
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

# Virtual keys
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_PACKET = 0xE7

# RegisterHotKey
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409

# Messages
WM_QUIT = 0x0012
WM_MOUSEACTIVATE = 0x0021
WM_HOTKEY = 0x0312
WM_USER = 0x0400
WM_APP = 0x8000
MA_ACTIVATE = 1
MA_NOACTIVATE = 3
MA_NOACTIVATEANDEAT = 4
PM_NOREMOVE = 0x0000
PM_REMOVE = 0x0001

# Window styles and placement
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
SWP_NOOWNERZORDER = 0x0200
HWND_TOP = 0
HWND_BOTTOM = 1
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
GA_PARENT = 1
GA_ROOT = 2
GA_ROOTOWNER = 3

# DWM (Windows 11)
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2
DWMWCP_ROUNDSMALL = 3
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMSBT_AUTO = 0
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2  # Mica
DWMSBT_TRANSIENTWINDOW = 3  # Acrylic
DWMSBT_TABBEDWINDOW = 4  # Mica Alt

# SystemParametersInfo
SPI_GETCLIENTAREAANIMATION = 0x1042

# Processes and tokens
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION_CLASS = 20  # TOKEN_INFORMATION_CLASS.TokenElevation

# ---------------------------------------------------------------------- structures


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    # MOUSEINPUT is the largest member; it has to be here even though we only send
    # keyboard input, otherwise sizeof(INPUT) is wrong and SendInput rejects the call.
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


# SendInput validates cbSize, so a wrong layout fails every call (returns 0).
assert ctypes.sizeof(INPUT) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28), ctypes.sizeof(INPUT)


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
        ("lPrivate", wintypes.DWORD),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


# ---------------------------------------------------------------------- prototypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
try:
    dwmapi: ctypes.WinDLL | None = ctypes.WinDLL("dwmapi", use_last_error=True)
except OSError:  # pragma: no cover - present on every supported Windows
    dwmapi = None


def _proto(dll: ctypes.WinDLL, name: str, restype: object, *argtypes: object):  # noqa: ANN202
    func = getattr(dll, name)
    func.restype = restype
    func.argtypes = argtypes
    return func


_LPMSG = ctypes.POINTER(MSG)

SendInput = _proto(user32, "SendInput", wintypes.UINT, wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
GetAsyncKeyState = _proto(user32, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int)
GetForegroundWindow = _proto(user32, "GetForegroundWindow", wintypes.HWND)
GetAncestor = _proto(user32, "GetAncestor", wintypes.HWND, wintypes.HWND, wintypes.UINT)
IsWindow = _proto(user32, "IsWindow", wintypes.BOOL, wintypes.HWND)
GetWindowThreadProcessId = _proto(
    user32, "GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
)
GetWindowTextLengthW = _proto(user32, "GetWindowTextLengthW", ctypes.c_int, wintypes.HWND)
GetWindowTextW = _proto(user32, "GetWindowTextW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
GetClassNameW = _proto(user32, "GetClassNameW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
# The *Ptr variants only exist as exports on 64-bit; on 32-bit they are macros.
GetWindowLongPtrW = _proto(
    user32, "GetWindowLongPtrW" if hasattr(user32, "GetWindowLongPtrW") else "GetWindowLongW",
    LONG_PTR, wintypes.HWND, ctypes.c_int,
)
SetWindowLongPtrW = _proto(
    user32, "SetWindowLongPtrW" if hasattr(user32, "SetWindowLongPtrW") else "SetWindowLongW",
    LONG_PTR, wintypes.HWND, ctypes.c_int, LONG_PTR,
)
SetWindowPos = _proto(
    user32, "SetWindowPos", wintypes.BOOL,
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
)
SystemParametersInfoW = _proto(
    user32, "SystemParametersInfoW", wintypes.BOOL, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT
)
RegisterHotKey = _proto(user32, "RegisterHotKey", wintypes.BOOL, wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
UnregisterHotKey = _proto(user32, "UnregisterHotKey", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
GetMessageW = _proto(user32, "GetMessageW", wintypes.BOOL, _LPMSG, wintypes.HWND, wintypes.UINT, wintypes.UINT)
PeekMessageW = _proto(
    user32, "PeekMessageW", wintypes.BOOL, _LPMSG, wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
)
PostThreadMessageW = _proto(
    user32, "PostThreadMessageW", wintypes.BOOL, wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)

GetCurrentThreadId = _proto(kernel32, "GetCurrentThreadId", wintypes.DWORD)
GetCurrentProcess = _proto(kernel32, "GetCurrentProcess", wintypes.HANDLE)
OpenProcess = _proto(kernel32, "OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
CloseHandle = _proto(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
# K32GetProcessMemoryInfo is the kernel32 export of psapi's GetProcessMemoryInfo
# (Windows 7+), so psapi.dll doesn't need to be loaded at all.
K32GetProcessMemoryInfo = _proto(
    kernel32, "K32GetProcessMemoryInfo", wintypes.BOOL,
    wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD,
)

OpenProcessToken = _proto(
    advapi32, "OpenProcessToken", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)
)
GetTokenInformation = _proto(
    advapi32, "GetTokenInformation", wintypes.BOOL,
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
)

SetCurrentProcessExplicitAppUserModelID = _proto(
    shell32, "SetCurrentProcessExplicitAppUserModelID", HRESULT, wintypes.LPCWSTR
)

DwmSetWindowAttribute = (
    _proto(dwmapi, "DwmSetWindowAttribute", HRESULT, wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    if dwmapi is not None
    else None
)

# ------------------------------------------------------------------------- helpers


def key_input(vk: int = 0, scan: int = 0, flags: int = 0, extra: int = 0) -> INPUT:
    """Build one keyboard INPUT record (the union's other members stay zeroed)."""
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=extra)
    return inp


def send_input(inputs: Sequence[INPUT] | ctypes.Array) -> int:
    """Inject input events; returns how many were inserted (fewer means blocked)."""
    if isinstance(inputs, ctypes.Array):
        array = inputs
    else:
        array = (INPUT * len(inputs))(*inputs)
    count = len(array)
    if count == 0:
        return 0
    return int(SendInput(count, array, ctypes.sizeof(INPUT)))


def get_async_key_state(vk: int) -> int:
    """GetAsyncKeyState as an unsigned 16-bit value, so ``& 0x8000`` means "held"."""
    return int(GetAsyncKeyState(vk)) & 0xFFFF


def is_key_down(vk: int) -> bool:
    return bool(get_async_key_state(vk) & 0x8000)


def get_foreground_window() -> int:
    return GetForegroundWindow() or 0


def get_root_owner(hwnd: int) -> int:
    """Top of the parent/owner chain, so a dialog or popup owned by the target counts as the target."""
    if not hwnd:
        return 0
    return GetAncestor(hwnd, GA_ROOTOWNER) or hwnd


def is_window(hwnd: int) -> bool:
    return bool(hwnd) and bool(IsWindow(hwnd))


def get_window_thread_process_id(hwnd: int) -> tuple[int, int]:
    """(thread id, process id) of the window; (0, 0) if the window doesn't exist."""
    pid = wintypes.DWORD(0)
    tid = GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(tid), int(pid.value)


def get_window_text(hwnd: int) -> str:
    length = GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def get_class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(257)
    n = GetClassNameW(hwnd, buf, len(buf))
    return buf.value if n > 0 else ""


def set_noactivate_toolwindow(hwnd: int) -> None:
    """Make a (Qt) window unable to take focus, even when it is clicked or dragged.

    Qt's WindowDoesNotAcceptFocus only covers Qt's own activation; WS_EX_NOACTIVATE is
    what stops Windows from activating the window on a mouse click, so the target app
    keeps keyboard focus and dictation keeps typing into it. SWP_FRAMECHANGED makes the
    new extended style take effect immediately.

    Create the window topmost in the first place (Qt.WindowStaysOnTopHint does): Windows
    can silently ignore SetWindowPos(HWND_TOPMOST) from a process that isn't in the
    foreground (seen on Windows 11 build 26300: it returns TRUE but the window stays
    non-topmost), while WS_EX_TOPMOST given at creation always sticks.
    """
    if not hwnd:
        return
    ctypes.set_last_error(0)
    style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    # WS_EX_TOPMOST can't be set this way (only SetWindowPos changes it); it's OR'ed in
    # anyway so this call never clears it.
    new_style = style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
    if new_style != style:
        ctypes.set_last_error(0)
        if not SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new_style) and ctypes.get_last_error():
            log.warning("SetWindowLongPtrW(GWL_EXSTYLE) failed: error %d", ctypes.get_last_error())
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED
    if not SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags):
        log.warning("SetWindowPos(HWND_TOPMOST) failed: error %d", ctypes.get_last_error())
    elif not GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST:
        log.warning("Windows ignored HWND_TOPMOST for 0x%X; create the window topmost instead", hwnd)


def _set_dwm_int(hwnd: int, attribute: int, value: int) -> bool:
    if DwmSetWindowAttribute is None or not hwnd:
        return False
    try:
        data = ctypes.c_int(value)
        return DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data)) == 0
    except Exception:  # noqa: BLE001 - purely cosmetic, must never break the overlay
        log.debug("DwmSetWindowAttribute(%d) raised", attribute, exc_info=True)
        return False


def try_set_backdrop(hwnd: int, kind: int = DWMSBT_TRANSIENTWINDOW) -> bool:
    """Ask DWM for a system backdrop (acrylic by default). False on Windows 10 or any failure."""
    return _set_dwm_int(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, kind)


def set_round_corners(hwnd: int) -> bool:
    """Ask DWM for Windows 11 rounded corners. False where unsupported."""
    return _set_dwm_int(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)


def try_set_dark_mode(hwnd: int, enabled: bool = True) -> bool:
    """Dark DWM frame/backdrop: without it an acrylic backdrop is tinted light."""
    return _set_dwm_int(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if enabled else 0)


def animations_enabled() -> bool:
    """Windows' "Animation effects" setting; fades are skipped when the user turned it off."""
    value = wintypes.BOOL(1)
    try:
        if SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(value), 0):
            return bool(value.value)
    except Exception:  # noqa: BLE001
        log.debug("SystemParametersInfoW failed", exc_info=True)
    return True


def process_rss_bytes() -> int:
    """Working set of this process (what Task Manager shows), 0 if it can't be read."""
    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(counters)
    if K32GetProcessMemoryInfo(GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return int(counters.WorkingSetSize)
    return 0


def _token_elevated(process: int) -> bool | None:
    token = wintypes.HANDLE()
    if not OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        elevation = TOKEN_ELEVATION()
        size = wintypes.DWORD(0)
        ok = GetTokenInformation(
            token, TOKEN_ELEVATION_CLASS, ctypes.byref(elevation), ctypes.sizeof(elevation), ctypes.byref(size)
        )
        return bool(elevation.TokenIsElevated) if ok else None
    finally:
        CloseHandle(token)


def is_process_elevated(pid: int) -> bool | None:
    """Whether a process runs as administrator; None if Windows won't tell us.

    SendInput into an elevated window from a non-elevated process is dropped by UIPI,
    often without an error, so the typer checks this up front.
    """
    if not pid:
        return None
    process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not process:
        return None
    try:
        return _token_elevated(process)
    finally:
        CloseHandle(process)


@functools.cache
def current_process_elevated() -> bool:
    """Whether this process is elevated (cached: it can't change while running)."""
    return bool(_token_elevated(GetCurrentProcess()))


def set_app_user_model_id(appid: str) -> None:
    """Give the process its own taskbar/toast identity instead of python.exe's."""
    try:
        SetCurrentProcessExplicitAppUserModelID(appid)
    except Exception:  # noqa: BLE001 - cosmetic
        log.debug("SetCurrentProcessExplicitAppUserModelID failed", exc_info=True)
