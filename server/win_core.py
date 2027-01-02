"""Core Win32 DPI-aware utilities: monitors, windows, input, clipboard, elevation."""

from __future__ import annotations

import ctypes
from contextlib import contextmanager
from ctypes import wintypes
import os
import subprocess
import sys
import time
import threading
from typing import Any

if sys.platform != "win32":
    raise RuntimeError("antigravity-computer-use requires Windows.")

# Set Per-Monitor DPI Awareness V2 before any screen/window query.
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
shcore = ctypes.WinDLL("shcore", use_last_error=True)


def _enable_dpi_awareness() -> str:
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return "per_monitor_v2"
    except Exception:
        pass
    try:
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        hr = shcore.SetProcessDpiAwareness(2)
        if hr in (0, -2147024891):  # S_OK or E_ACCESSDENIED (already set)
            return "per_monitor_aware"
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
        return "system_aware"
    except Exception:
        return "unaware"


DPI_MODE = _enable_dpi_awareness()

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t

# Virtual screen metrics
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

# Input types & flags
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

# Window constants
SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOWMINIMIZED = 2
SW_MAXIMIZE = 3
SW_SHOWNOACTIVATE = 4
SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9

HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
WM_CLOSE = 0x0010
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14

# Process / token constants
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20

# Clipboard constants
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

# Monitor constants
MDT_EFFECTIVE_DPI = 0
MONITORINFOF_PRIMARY = 1


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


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


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_u", _INPUT_UNION),
    ]


# Catch 64-bit struct alignment bugs deterministically at import time.
_EXPECTED_INPUT_SIZE = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
assert ctypes.sizeof(INPUT) == _EXPECTED_INPUT_SIZE, (
    f"Unexpected INPUT struct size: {ctypes.sizeof(INPUT)} != {_EXPECTED_INPUT_SIZE}"
)

# Explicit Win32 signatures to prevent 64-bit handle/pointer truncation.
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.WindowFromPoint.argtypes = [POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.IsWindowEnabled.argtypes = [wintypes.HWND]
user32.IsWindowEnabled.restype = wintypes.BOOL
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.IsZoomed.argtypes = [wintypes.HWND]
user32.IsZoomed.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = wintypes.SHORT
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.VkKeyScanW.restype = wintypes.SHORT

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
user32.SetClipboardData.restype = ctypes.c_void_p
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL

MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(RECT),
    wintypes.LPARAM,
)
user32.EnumDisplayMonitors.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(RECT),
    MONITORENUMPROC,
    wintypes.LPARAM,
]
user32.EnumDisplayMonitors.restype = wintypes.BOOL
user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFOEXW)]
user32.GetMonitorInfoW.restype = wintypes.BOOL

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = ctypes.c_void_p
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
kernel32.GlobalFree.restype = ctypes.c_void_p
kernel32.GetCurrentProcess.argtypes = []
kernel32.GetCurrentProcess.restype = ctypes.c_void_p

advapi32.OpenProcessToken.argtypes = [
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(ctypes.c_void_p),
]
advapi32.OpenProcessToken.restype = wintypes.BOOL
advapi32.GetTokenInformation.argtypes = [
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
advapi32.GetTokenInformation.restype = wintypes.BOOL

dwmapi.DwmGetWindowAttribute.argtypes = [
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

try:
    shcore.GetDpiForMonitor.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.POINTER(wintypes.UINT),
        ctypes.POINTER(wintypes.UINT),
    ]
    shcore.GetDpiForMonitor.restype = ctypes.c_long
    _HAS_GET_DPI_FOR_MONITOR = True
except AttributeError:
    _HAS_GET_DPI_FOR_MONITOR = False


# Virtual key map (lowercase canonical names + common aliases).
VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "bs": 0x08,
    "tab": 0x09,
    "clear": 0x0C,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "lshift": 0xA0,
    "rshift": 0xA1,
    "ctrl": 0x11,
    "control_l": 0xA2, "control_r": 0xA3, "alt_l": 0xA4, "alt_r": 0xA5,
    "shift_l": 0xA0, "shift_r": 0xA1, "prior": 0x21, "next": 0x22,
    "kp_add": 0x6B, "kp_subtract": 0x6D, "kp_multiply": 0x6A,
    "kp_divide": 0x6F, "kp_decimal": 0x6E,
    "control": 0x11,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "alt": 0x12,
    "menu": 0x12,
    "lalt": 0xA4,
    "ralt": 0xA5,
    "pause": 0x13,
    "capslock": 0x14,
    "caps": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "select": 0x29,
    "printscreen": 0x2C,
    "prtsc": 0x2C,
    "insert": 0x2D,
    "ins": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "super": 0x5B,
    "meta": 0x5B,
    "rwin": 0x5C,
    "apps": 0x5D,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "volumemute": 0xAD,
    "volumedown": 0xAE,
    "volumeup": 0xAF,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_stop": 0xB2,
    "media_play_pause": 0xB3,
    ";": 0xBA,
    "semicolon": 0xBA,
    "=": 0xBB,
    "equal": 0xBB,
    "equals": 0xBB,
    "plus": 0xBB,
    ",": 0xBC,
    "comma": 0xBC,
    "-": 0xBD,
    "minus": 0xBD,
    ".": 0xBE,
    "period": 0xBE,
    "/": 0xBF,
    "slash": 0xBF,
    "`": 0xC0,
    "grave": 0xC0,
    "[": 0xDB,
    "\\": 0xDC,
    "]": 0xDD,
    "'": 0xDE,
}
for _i in range(1, 25):
    VK_MAP[f"f{_i}"] = 0x6F + _i
for _c in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_c] = ord(_c.upper())
for _d in "0123456789":
    VK_MAP[_d] = ord(_d)
for _d in range(10):
    VK_MAP[f"numpad{_d}"] = VK_MAP[f"kp_{_d}"] = VK_MAP[f"numpad_{_d}"] = 0x60 + _d

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x6F, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5, 0x90,
}

VK_ESCAPE = 0x1B
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_F12 = 0x7B


def _check_elevation(handle: int | None) -> bool | None:
    if not handle:
        return None
    token = ctypes.c_void_p()
    if not advapi32.OpenProcessToken(ctypes.c_void_p(handle), TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        elev = wintypes.DWORD(0)
        ret_len = wintypes.DWORD(0)
        ok = advapi32.GetTokenInformation(
            token,
            TOKEN_ELEVATION,
            ctypes.byref(elev),
            ctypes.sizeof(elev),
            ctypes.byref(ret_len),
        )
        return bool(elev.value) if ok else None
    finally:
        kernel32.CloseHandle(token)


def is_self_elevated() -> bool:
    return bool(_check_elevation(kernel32.GetCurrentProcess()))


def get_process_info(pid: int) -> tuple[str | None, bool | None]:
    if not pid:
        return None, None
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None, None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        exe = None
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            exe = os.path.basename(buf.value)
        elevated = _check_elevation(handle)
        return exe, elevated
    finally:
        kernel32.CloseHandle(handle)


def check_integrity(info):
    if info["elevated"] is None:
        raise PermissionError("Cannot establish target elevation. Manual control required.")
    if info["elevated"] and not is_self_elevated():
        raise PermissionError("Cannot control an elevated target from this server.")


def get_virtual_screen() -> dict[str, int]:
    left = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    top = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    width = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    height = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return {"left": left, "top": top, "width": width, "height": height, "right": left + width, "bottom": top + height}


def list_monitors() -> list[dict[str, Any]]:
    monitors: list[dict[str, Any]] = []

    def _cb(hmon: int, _hdc: int, _rect_ptr: Any, _lparam: int) -> bool:
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            return True
        dpi_x = 96
        dpi_y = 96
        if _HAS_GET_DPI_FOR_MONITOR:
            dx = wintypes.UINT(96)
            dy = wintypes.UINT(96)
            if shcore.GetDpiForMonitor(hmon, MDT_EFFECTIVE_DPI, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                dpi_x, dpi_y = int(dx.value), int(dy.value)
        r = info.rcMonitor
        w = info.rcWork
        monitors.append(
            {
                "index": len(monitors) + 1,
                "device": info.szDevice,
                "primary": bool(info.dwFlags & MONITORINFOF_PRIMARY),
                "bounds": {"left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom, "width": r.right - r.left, "height": r.bottom - r.top},
                "work_area": {"left": w.left, "top": w.top, "right": w.right, "bottom": w.bottom},
                "dpi": dpi_x,
                "scale": round(dpi_x / 96.0, 2),
            }
        )
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_cb), 0)
    monitors.sort(key=lambda m: (not m["primary"], m["bounds"]["left"], m["bounds"]["top"]))
    for idx, m in enumerate(monitors, start=1):
        m["index"] = idx
    return monitors


def get_cursor_pos() -> tuple[int, int]:
    pt = POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        raise OSError(ctypes.get_last_error(), "GetCursorPos failed")
    return int(pt.x), int(pt.y)


def _send_inputs(items: list[INPUT], *, destination=None) -> int:
    if not items:
        return 0
    if _cursor_watch is None:
        return _inject(items)
    # Sample immediately before sends as well as on the watcher thread. A fast
    # path must not overwrite movement that happened between two timer ticks.
    with _input_lock:
        watch = _cursor_watch
        if watch is not None and not _input_paused.is_set():
            watch.poll()
        sent = _inject(items, guard_position=True)
        if watch is not None and destination is not None:
            watch.expected = destination
        return sent


def _inject(items: list[INPUT], *, guard_position=False) -> int:
    if _input_paused.is_set():
        for item in items:
            if item.type == INPUT_KEYBOARD and not (item.ki.dwFlags & KEYEVENTF_KEYUP):
                _check_latch()
            if item.type == INPUT_MOUSE and not (item.mi.dwFlags & (
                MOUSEEVENTF_LEFTUP | MOUSEEVENTF_RIGHTUP | MOUSEEVENTF_MIDDLEUP | MOUSEEVENTF_XUP)):
                _check_latch()
    arr = (INPUT * len(items))(*items)
    # A human can move during the button-state calls or array construction.
    # Recheck as late as possible under the writer lock. Never block a release.
    if guard_position and _cursor_watch is not None:
        _cursor_watch.check_position()
        _check_latch()
    sent = user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
    if sent != len(items):
        err = ctypes.get_last_error()
        raise PermissionError(
            f"SendInput sent {sent}/{len(items)} events (WinError {err}). "
            "The target window may be elevated (Admin / UIPI-protected) or on a secure desktop."
        )
    return int(sent)


def _abs_mouse_coords(x: int, y: int) -> tuple[int, int]:
    vs = get_virtual_screen()
    vw = max(1, vs["width"])
    vh = max(1, vs["height"])
    cx, cy = int(x), int(y)
    if not (vs["left"] <= cx < vs["right"] and vs["top"] <= cy < vs["bottom"]):
        raise ValueError("Point outside virtual desktop.")
    # Windows normalizes [0..65535] across the virtual desktop.
    nx = int(round((cx - vs["left"]) * 65535.0 / max(1, vw - 1)))
    ny = int(round((cy - vs["top"]) * 65535.0 / max(1, vh - 1)))
    return nx, ny


def _mouse_input(dx: int, dy: int, flags: int, data: int = 0) -> INPUT:
    return INPUT(
        type=INPUT_MOUSE,
        mi=MOUSEINPUT(dx=dx, dy=dy, mouseData=ctypes.c_uint32(data).value, dwFlags=flags, time=0, dwExtraInfo=0),
    )


def _key_input(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    return INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0),
    )


def resolve_vk(key: str) -> int:
    k = key.strip().lower()
    if k in VK_MAP:
        return VK_MAP[k]
    if len(k) == 1:
        scanned = user32.VkKeyScanW(k)
        if scanned != -1:
            return scanned & 0xFF
    raise ValueError(f"Unknown key name: {key!r}")


def _vk_flags(vk: int, key_up: bool = False) -> int:
    flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
    if key_up:
        flags |= KEYEVENTF_KEYUP
    return flags


def move_mouse(x: int, y: int, duration_ms: int = 0, steps: int = 12, abort_check: Any = None, *, precise=False) -> tuple[int, int]:
    if abort_check:
        abort_check()
    tx, ty = int(x), int(y)
    _abs_mouse_coords(tx, ty)
    if duration_ms <= 0:
        nx, ny = _abs_mouse_coords(tx, ty)
        flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        _send_inputs([_mouse_input(nx, ny, flags | (0x2000 if precise else 0))], destination=(tx, ty))  # MOVE_NOCOALESCE
        return get_cursor_pos()

    sx, sy = get_cursor_pos()
    n_steps = max(2, int(steps))
    n_steps = max(n_steps, min(300, int(duration_ms / 20)))
    sleep_s = (min(duration_ms, 6000) / 1000.0) / n_steps
    for i in range(1, n_steps + 1):
        if abort_check is not None:
            abort_check()
        t = i / n_steps
        ix = int(round(sx + (tx - sx) * t))
        iy = int(round(sy + (ty - sy) * t))
        nx, ny = _abs_mouse_coords(ix, iy)
        _send_inputs([_mouse_input(nx, ny, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)],
                     destination=(ix, iy))
        time.sleep(sleep_s)
    return get_cursor_pos()


_input_lock = threading.RLock()
_input_paused = threading.Event()


def set_input_paused(paused: bool) -> None:
    if paused:
        _input_paused.set()
    else:
        _input_paused.clear()


def _check_latch():
    if _input_paused.is_set():
        raise RuntimeError("Computer control paused. Wait for user confirmation.")



_held_buttons: set[str] = set()
_held_keys: set[int] = set()


_BUTTON_VKS = {"left": 1, "right": 2, "middle": 4, "x1": 5, "x2": 6}
_cursor_watch = None


class SharedCursor:
    """One short-lived expected position, synchronized with SendInput and owned buttons."""

    def __init__(self, abort):
        self.abort = abort
        self.expected: tuple[int, int] | None = None
        self.busy = False
        self.hold_deadline = None

    @contextmanager
    def watch(self):
        global _cursor_watch
        with _input_lock:
            _check_latch()
            if self.busy or (_cursor_watch is not None and _cursor_watch is not self):
                raise RuntimeError("Shared input already in progress.")
            if _cursor_watch is None:
                self.expected = get_cursor_pos()
                _cursor_watch = self
            self.busy = True
        try:
            self.poll()
            yield
        finally:
            with _input_lock:
                try:
                    self.poll()
                finally:
                    self.busy = False
                    # A legacy mouse_action(down) may span calls. Keep guarding
                    # the original point until its up or an abort releases it.
                    if not _held_buttons or _input_paused.is_set():
                        self.disarm_if_idle()
                    elif self.hold_deadline is None:
                        # Older mouse_action(down) clients also need a dead-man timer.
                        self.hold_deadline = time.perf_counter() + 30

    def disarm_if_idle(self):
        global _cursor_watch
        with _input_lock:
            if not self.busy and _cursor_watch is self:
                self.expected = None
                self.hold_deadline = None
                _cursor_watch = None

    def check_position(self):
        # Caller holds _input_lock. Only the current point is sampled.
        try:
            x, y = get_cursor_pos()
        except OSError:
            self.abort("cursor_unavailable")
            return
        dx, dy = x - self.expected[0], y - self.expected[1]
        if dx*dx + dy*dy > 3**2:
            self.abort("human_intervention")

    def poll(self):
        with _input_lock:
            if _cursor_watch is not self or _input_paused.is_set():
                return
            self.check_position()
            if _input_paused.is_set():
                return
            try:
                buttons_changed = any(
                    bool(user32.GetAsyncKeyState(vk) & 0x8000) != (button in _held_buttons)
                    for button, vk in _BUTTON_VKS.items()
                )
            except OSError:
                self.abort("cursor_unavailable")
                return
            if buttons_changed:
                self.abort("human_intervention")
            elif self.hold_deadline is not None and time.perf_counter() >= self.hold_deadline:
                self.abort("button_hold_timeout")


def pointer_status():
    with _input_lock:
        deadline = _cursor_watch.hold_deadline if _cursor_watch else None
        return dict(held_buttons=sorted(_held_buttons),
                    hold_remaining_ms=max(0, int((deadline-time.perf_counter())*1000)) if deadline else 0)


def bound_button_hold(milliseconds):
    with _input_lock:
        _check_latch()
        if not _cursor_watch or not _held_buttons or not 1 <= milliseconds <= 30000:
            raise ValueError("A bounded hold requires an active shared button.")
        _cursor_watch.hold_deadline = time.perf_counter() + milliseconds/1000



def mouse_button_event(button: str, state: str, abort_check: Any = None) -> None:
    btn = button.strip().lower()
    down_map = {
        "left": (MOUSEEVENTF_LEFTDOWN, 0),
        "right": (MOUSEEVENTF_RIGHTDOWN, 0),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, 0),
        "x1": (MOUSEEVENTF_XDOWN, 1),
        "x2": (MOUSEEVENTF_XDOWN, 2),
    }
    up_map = {
        "left": (MOUSEEVENTF_LEFTUP, 0),
        "right": (MOUSEEVENTF_RIGHTUP, 0),
        "middle": (MOUSEEVENTF_MIDDLEUP, 0),
        "x1": (MOUSEEVENTF_XUP, 1),
        "x2": (MOUSEEVENTF_XUP, 2),
    }
    table = down_map if state == "down" else up_map
    if btn not in table:
        raise ValueError(f"Unsupported mouse button: {button!r}")
    flag, data = table[btn]
    if state == "down" and abort_check:
        abort_check()
    with _input_lock:
        if _cursor_watch is not None:
            _cursor_watch.poll()
        if state == "down":
            _check_latch()
            physical_vk = _BUTTON_VKS[btn]
            if btn in _held_buttons or user32.GetAsyncKeyState(physical_vk) & 0x8000:
                raise ValueError("Mouse button already held. Release it before acting.")
        elif btn not in _held_buttons:
            return
        _inject([_mouse_input(0, 0, flag, data)], guard_position=state == "down")
        (_held_buttons.add if state == "down" else _held_buttons.discard)(btn)
        if not _held_buttons and _cursor_watch:
            _cursor_watch.hold_deadline = None


def _key_event(vk: int, down: bool, abort_check: Any = None) -> None:
    if down and abort_check:
        abort_check()
    with _input_lock:
        if down:
            _check_latch()
            if vk in _held_keys or user32.GetAsyncKeyState(vk) & 0x8000:
                raise ValueError("Key already held. Release it before retrying.")
        elif vk not in _held_keys:
            return
        send = _send_inputs if down else _inject
        send([_key_input(vk=vk, scan=user32.MapVirtualKeyW(vk, 0),
                         flags=_vk_flags(vk, key_up=not down))])
        (_held_keys.add if down else _held_keys.discard)(vk)


def release_all_modifiers_and_buttons() -> None:
    # Only release downs successfully sent by this instance. Never synthesize
    # key-up for a user's physical Ctrl/Alt when the emergency chord is held.
    with _input_lock:
        for button in tuple(_held_buttons):
            try:
                mouse_button_event(button, "up")
            except OSError:
                pass
        for vk in tuple(_held_keys):
            try:
                _key_event(vk, False)
            except OSError:
                pass


def _release_keys(pressed: list[int]) -> None:
    failure = None
    for vk in reversed(pressed):
        try:
            _key_event(vk, False)
        except OSError as exc:
            failure = exc
    if failure:
        release_all_modifiers_and_buttons()
        raise RuntimeError("Could not confirm key release. Verify keyboard state.") from failure


def press_hotkey(keys: list[str], on_self_esc: Any = None, abort_check: Any = None, hold_ms: int = 20) -> None:
    if not isinstance(keys, list) or not 1 <= len(keys) <= 10:
        raise ValueError("keys must be a list of 1 to 10 key names.")
    vks = [resolve_vk(k) for k in keys]
    pressed: list[int] = []
    try:
        for vk in vks:
            if pressed:
                time.sleep(.015)
            if vk == VK_ESCAPE and on_self_esc is not None:
                on_self_esc()
            # _key_event checks focus and the stop latch immediately before each down.
            _key_event(vk, True, abort_check)
            pressed.append(vk)
        end = time.perf_counter()+hold_ms/1000
        while (remaining := end-time.perf_counter()) > 0:
            if hold_ms > 20 and abort_check:
                abort_check()
            time.sleep(min(.016, remaining))
    finally:
        _release_keys(pressed)


def mouse_click(
    x: int | None = None,
    y: int | None = None,
    button: str = "left",
    clicks: int = 1,
    modifiers: list[str] | None = None,
    abort_check: Any = None,
) -> tuple[int, int]:
    if x is not None and y is not None:
        move_mouse(x, y, abort_check=abort_check)
        time.sleep(0.02)
    mod_vks = [resolve_vk(m) for m in (modifiers or [])]
    pressed_mods: list[int] = []
    try:
        for vk in mod_vks:
            _key_event(vk, True, abort_check)
            pressed_mods.append(vk)
            time.sleep(0.015)
        for i in range(max(1, min(10, clicks))):
            if abort_check is not None:
                abort_check()
            if x is not None and y is not None and get_cursor_pos() != (x, y):
                raise RuntimeError("Cursor moved before click. Observe again.")
            mouse_button_event(button, "down", abort_check)
            try:
                time.sleep(0.02)
            finally:
                mouse_button_event(button, "up")
            if i + 1 < clicks:
                time.sleep(0.055)
    finally:
        _release_keys(pressed_mods)
    return get_cursor_pos()


def scroll_units(horizontal: int, vertical: int, abort_check=None) -> None:
    items = []
    if vertical:
        items.append(_mouse_input(0, 0, MOUSEEVENTF_WHEEL, vertical))
    if horizontal:
        items.append(_mouse_input(0, 0, MOUSEEVENTF_HWHEEL, horizontal))
    if items:
        if abort_check:
            abort_check()
        _send_inputs(items)


def type_unicode_text(text: str, interval_ms: int = 0, abort_check: Any = None, chunk_size: int = 1) -> int:
    # Normalize CRLF to LF so we emit a single Return per line break.
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    count = 0
    i = 0
    while i < len(normalized):
        if abort_check is not None:
            abort_check()
        ch = normalized[i]
        if ch == "\n":
            vk = 0x0D
            scan = user32.MapVirtualKeyW(vk, 0)
            _send_inputs([_key_input(vk=vk, scan=scan, flags=0), _key_input(vk=vk, scan=scan, flags=KEYEVENTF_KEYUP)])
        elif ch == "\t":
            vk = 0x09
            scan = user32.MapVirtualKeyW(vk, 0)
            _send_inputs([_key_input(vk=vk, scan=scan, flags=0), _key_input(vk=vk, scan=scan, flags=KEYEVENTF_KEYUP)])
        else:
            chunk = normalized[i:i + (1 if interval_ms else chunk_size)].split("\n", 1)[0].split("\t", 1)[0]
            raw = chunk.encode("utf-16-le")
            events: list[INPUT] = []
            for j in range(0, len(raw), 2):
                unit = int.from_bytes(raw[j:j + 2], "little")
                events.append(_key_input(scan=unit, flags=KEYEVENTF_UNICODE))
                events.append(_key_input(scan=unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
            _send_inputs(events)
            i += len(chunk) - 1
            count += len(chunk) - 1
        count += 1
        i += 1
        if interval_ms > 0:
            time.sleep(min(interval_ms, 100) / 1000.0)
    return count


def clipboard_get() -> str:
    last_err = 0
    for _ in range(10):
        if user32.OpenClipboard(None):
            try:
                if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                    return ""
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return ""
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()
        last_err = ctypes.get_last_error()
        time.sleep(0.02)
    raise OSError(last_err, "OpenClipboard failed")


def clipboard_set(text: str) -> None:
    encoded = (text + "\x00").encode("utf-16-le")
    last_err = 0
    for _ in range(10):
        if user32.OpenClipboard(None):
            try:
                if not user32.EmptyClipboard():
                    raise OSError(ctypes.get_last_error(), "EmptyClipboard failed")
                hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
                if not hmem:
                    raise MemoryError("GlobalAlloc failed for clipboard text")
                ptr = kernel32.GlobalLock(hmem)
                if not ptr:
                    kernel32.GlobalFree(hmem)
                    raise MemoryError("GlobalLock failed for clipboard text")
                try:
                    ctypes.memmove(ptr, encoded, len(encoded))
                finally:
                    kernel32.GlobalUnlock(hmem)
                if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
                    kernel32.GlobalFree(hmem)
                    raise OSError(ctypes.get_last_error(), "SetClipboardData failed")
                return
            finally:
                user32.CloseClipboard()
        last_err = ctypes.get_last_error()
        time.sleep(0.02)
    raise OSError(last_err, "OpenClipboard failed")


def paste_plain_text(text: str, abort_check: Any) -> None:
    """Preserve plain text/empty clipboard. Never discard files or rich formats."""
    import win32clipboard as cb
    if "\0" in text:
        raise ValueError("Embedded NUL is not valid clipboard text.")
    abort_check()
    cb.OpenClipboard()
    try:
        fmt = cb.EnumClipboardFormats(0)
        original = None
        while fmt:
            if fmt not in (1, 7, 13, 16):  # CF_TEXT, OEMTEXT, UNICODETEXT, LOCALE
                raise ValueError("Clipboard has non-text formats. Use Unicode typing.")
            fmt = cb.EnumClipboardFormats(fmt)
        if cb.IsClipboardFormatAvailable(CF_UNICODETEXT):
            original = cb.GetClipboardData(CF_UNICODETEXT)
        elif cb.CountClipboardFormats():
            raise ValueError("Cannot preserve clipboard. Use Unicode typing.")
        abort_check()
        cb.EmptyClipboard()
        try:
            cb.SetClipboardText(text, CF_UNICODETEXT)
        except Exception:
            if original is not None:
                cb.SetClipboardText(original, CF_UNICODETEXT)
            raise
        seq = user32.GetClipboardSequenceNumber()
    finally:
        cb.CloseClipboard()
    try:
        def checked():
            abort_check()
            if user32.GetClipboardSequenceNumber() != seq:
                raise RuntimeError("Clipboard changed before paste. Verify the result.")
        time.sleep(.03)
        press_hotkey(["ctrl", "v"], abort_check=checked)
        time.sleep(.1)
    finally:
        for attempt in range(10):
            try:
                cb.OpenClipboard()
                break
            except Exception:
                if attempt == 9:
                    raise RuntimeError("Clipboard busy after paste. Could not restore it.")
                time.sleep(.02)
        try:
            if user32.GetClipboardSequenceNumber() == seq:
                cb.EmptyClipboard()
                if original is not None:
                    cb.SetClipboardText(original, CF_UNICODETEXT)
        finally:
            cb.CloseClipboard()


def get_window_bounds(hwnd: int) -> dict[str, int]:
    r = RECT()
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r))
    if hr != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return {
        "left": int(r.left),
        "top": int(r.top),
        "right": int(r.right),
        "bottom": int(r.bottom),
        "width": int(max(0, r.right - r.left)),
        "height": int(max(0, r.bottom - r.top)),
    }


def _is_window_cloaked(hwnd: int) -> bool:
    cloaked = wintypes.DWORD(0)
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return hr == 0 and bool(cloaked.value)


def describe_window(hwnd: int) -> dict[str, Any]:
    length = user32.GetWindowTextLengthW(hwnd)
    title_buf = ctypes.create_unicode_buffer(max(1, length + 1))
    user32.GetWindowTextW(hwnd, title_buf, len(title_buf))
    cls_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls_buf, len(cls_buf))
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc_name, elevated = get_process_info(int(pid.value))
    bounds = get_window_bounds(hwnd)
    fg = user32.GetForegroundWindow()
    return {
        "hwnd": int(hwnd),
        "owner_hwnd": int(user32.GetWindow(hwnd, GW_OWNER) or 0) or None,
        "enabled": bool(user32.IsWindowEnabled(hwnd)),
        "title": title_buf.value,
        "class_name": cls_buf.value,
        "pid": int(pid.value),
        "process": proc_name,
        "elevated": elevated,
        "bounds": bounds,
        "is_foreground": int(fg or 0) == int(hwnd),
        "is_minimized": bool(user32.IsIconic(hwnd)),
        "is_maximized": bool(user32.IsZoomed(hwnd)),
        "is_visible": bool(user32.IsWindowVisible(hwnd)),
        "is_cloaked": _is_window_cloaked(hwnd),
    }


def list_windows(include_minimized: bool = False, include_untitled: bool = False, include_cloaked: bool = False, *, include_tools=False) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        if not include_cloaked and _is_window_cloaked(hwnd):
            return True
        ex_style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        owner = user32.GetWindow(hwnd, GW_OWNER)
        if not include_tools and (ex_style & WS_EX_TOOLWINDOW) and not owner:
            return True
        info = describe_window(hwnd)
        if not include_untitled and not info["title"].strip():
            return True
        if not include_minimized and info["is_minimized"]:
            return True
        if info["bounds"]["width"] == 0 and info["bounds"]["height"] == 0 and not info["is_minimized"]:
            return True
        windows.append(info)
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return windows


def shell_windows():
    """Return only visible shell surfaces. Tray coordinates belong to the taskbar root."""
    import win32gui as gui
    result = []
    for win in list_windows(include_untitled=True,include_tools=True):
        cls = win["class_name"]
        process = (win["process"] or "").lower()
        role = None
        if process == "explorer.exe":
            if cls in ("Shell_TrayWnd","Shell_SecondaryTrayWnd"):
                role = "taskbar"
            elif cls in ("Progman","WorkerW") and gui.FindWindowEx(win["hwnd"],0,"SHELLDLL_DefView",None):
                role = "desktop"
        elif process == "startmenuexperiencehost.exe":
            role = "start"
        if role:
            result.append(dict(win, shell_role=role))
            if role == "taskbar":
                tray = gui.FindWindowEx(win["hwnd"],0,"TrayNotifyWnd",None)
                if tray and gui.IsWindowVisible(tray):
                    result.append(dict(win, shell_role="tray", region=get_window_bounds(tray)))
    return result


def resolve_window(hwnd: int | None = None, title_contains: str | None = None, process_contains: str | None = None) -> dict[str, Any]:
    if hwnd is not None:
        h = int(hwnd)
        if not user32.IsWindow(h):
            raise ValueError(f"Window handle {h} is not valid or has closed.")
        return describe_window(h)
    if title_contains or process_contains:
        t_q = (title_contains or "").lower()
        p_q = (process_contains or "").lower()
        candidates = list_windows(include_minimized=True, include_untitled=bool(process_contains))
        matches = [
            w for w in candidates
            if (not t_q or t_q in w["title"].lower())
            and (not p_q or p_q in (w["process"] or "").lower())
        ]
        if not matches:
            raise ValueError(f"No window matched title_contains={title_contains!r}, process_contains={process_contains!r}")
        if len(matches) != 1:
            ids = [w["hwnd"] for w in matches[:10]]
            raise ValueError(f"Ambiguous target ({len(matches)} matches). Choose one hwnd from {ids}.")
        return matches[0]
    fg = user32.GetForegroundWindow()
    if not fg:
        raise ValueError("No foreground window is active.")
    return describe_window(int(fg))


def check_target(hwnd: int, pid: int, point: tuple[int, int] | None = None) -> None:
    actual = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(actual))
    if not pid or actual.value != pid:
        raise RuntimeError("Window closed or changed process. Select the target again.")
    if (user32.GetForegroundWindow() != hwnd or not user32.IsWindowEnabled(hwnd)
            or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd)):
        raise RuntimeError("Target is no longer active or a dialog is blocking it. Observe again.")
    if point is not None:
        hit = user32.WindowFromPoint(POINT(*point))
        if not hit or user32.GetAncestor(hit, 2) != hwnd:  # GA_ROOT
            raise RuntimeError("Point is covered by another window or outside the target. Observe again.")


def _verified_focus(hwnd: int) -> dict[str, Any]:
    info = describe_window(hwnd)
    check_target(hwnd, info["pid"])
    return info


def focus_window(hwnd: int) -> dict[str, Any]:
    if not user32.IsWindow(hwnd):
        raise ValueError(f"Window handle {hwnd} is not valid.")
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.08)
    if user32.SetForegroundWindow(hwnd):
        time.sleep(0.05)
        return _verified_focus(hwnd)

    # Fallback: attach thread input briefly so Windows grants foreground activation.
    fg = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    target_tid = user32.GetWindowThreadProcessId(hwnd, None)
    attached_fg = False
    attached_tgt = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid != cur_tid:
            attached_tgt = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached_tgt:
            user32.AttachThreadInput(cur_tid, target_tid, False)
        if attached_fg:
            user32.AttachThreadInput(cur_tid, fg_tid, False)
    time.sleep(0.08)
    return _verified_focus(hwnd)


def request_close(win, wait_exit_ms=100, check=lambda: None):
    """Keep the original process handle through WM_CLOSE. Never terminate an application."""
    import win32api
    import win32con
    import win32event
    import win32process
    import dialogs
    if not 0 <= wait_exit_ms <= 10000:
        raise ValueError("wait_exit_ms must be 0–10000.")
    hwnd = win["hwnd"]
    check_integrity(win)
    dialogs.guard(hwnd)
    child = dialogs.child_modal(win)
    if child or not win["enabled"]:
        return dict(closed_requested=False, **dialogs.handoff(win,child))
    process = win32api.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | win32con.SYNCHRONIZE, False, win["pid"])
    try:
        check()
        now = resolve_window(hwnd=hwnd)
        if any(now[k] != win[k] for k in ("pid","title","class_name","enabled")):
            raise ValueError("Window changed before close. Observe again.")
        if not user32.PostMessageW(hwnd, WM_CLOSE, 0, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        deadline = time.perf_counter()+wait_exit_ms/1000
        while True:
            check()
            exited = win32event.WaitForSingleObject(process,0)==win32event.WAIT_OBJECT_0
            closed = exited or not user32.IsWindow(hwnd)
            if not closed:
                child = dialogs.child_modal(win)
                if child:
                    return dict(closed_requested=True,closed=False,**dialogs.handoff(win,child))
            remaining = deadline-time.perf_counter()
            if exited or remaining <= 0:
                break
            time.sleep(min(.025,remaining))
        result = dict(hwnd=hwnd, closed_requested=True, closed=closed, still_exists=not closed, exited=exited)
        if exited:
            result["exit_code"] = win32process.GetExitCodeProcess(process)
        return result
    finally:
        process.Close()


def manage_window(
    hwnd: int,
    action: str,
    x: int | None = None,
    y: int | None = None,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any]:
    act = action.strip().lower()
    if not user32.IsWindow(hwnd):
        raise ValueError(f"Window handle {hwnd} is not valid.")
    if act == "maximize":
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
    elif act == "minimize":
        user32.ShowWindow(hwnd, SW_MINIMIZE)
    elif act == "restore":
        user32.ShowWindow(hwnd, SW_RESTORE)
    elif act == "close":
        return request_close(describe_window(hwnd))
    elif act == "topmost":
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    elif act == "untopmost":
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    elif act == "move_resize":
        cur = get_window_bounds(hwnd)
        nx = cur["left"] if x is None else int(x)
        ny = cur["top"] if y is None else int(y)
        nw = cur["width"] if width is None else max(50, int(width))
        nh = cur["height"] if height is None else max(50, int(height))
        if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetWindowPos(hwnd, None, nx, ny, nw, nh, SWP_NOACTIVATE | SWP_SHOWWINDOW)
    else:
        raise ValueError(f"Unsupported window action: {action!r}")
    time.sleep(0.06)
    return describe_window(hwnd)


def launch_app(command: str, args: list[str] | None = None, cwd: str | None = None, env=None, detach=False) -> dict[str, Any]:
    cmd = command.strip()
    if not cmd:
        raise ValueError("command must be non-empty")
    if (env is not None or detach) and (not cmd.lower().endswith((".exe",".com")) or "://" in cmd):
        raise ValueError("env and detach require an executable command.")
    if ("://" in cmd or cmd.startswith("ms-")) and not args:
        os.startfile(cmd)  # noqa: S606 - intentional URI/protocol launch requested by user
        return {"launched": cmd, "mode": "uri", "pid": None}
    if os.path.isfile(cmd) and not args and os.path.splitext(cmd)[1].lower() not in (".exe", ".com", ".bat", ".cmd"):
        os.startfile(cmd)  # noqa: S606 - open document with default app
        return {"launched": cmd, "mode": "file", "pid": None}
    child_env = None
    if env is not None:
        if any(not key or "=" in key or "\0" in key+value for key,value in env.items()):
            raise ValueError("Invalid environment key or value.")
        child_env = os.environ.copy()
        child_env.update({key.upper():value for key,value in env.items()})
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB) if detach else 0
    full_cmd = [cmd, *(args or [])]
    proc = subprocess.Popen(
        full_cmd,
        cwd=cwd or None, env=child_env, creationflags=flags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    return {"launched": full_cmd, "mode": "process", "pid": proc.pid, "detached":detach}
