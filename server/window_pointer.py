"""Window-local mouse delivery. This backend never injects desktop input or requests focus."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
import time

import win32con as wc
import win32gui as gui
from win32process import GetWindowThreadProcessId

from pointer import _wait
import win_core as win

# down, button-state mask, XBUTTON number. Up and double-click follow down.
BUTTON = {"left": (wc.WM_LBUTTONDOWN, 1, 0), "right": (wc.WM_RBUTTONDOWN, 2, 0),
          "middle": (wc.WM_MBUTTONDOWN, 16, 0), "x1": (0x20B, 32, 1), "x2": (0x20B, 64, 2)}
_send = ctypes.WinDLL("user32", use_last_error=True).SendMessageTimeoutW
_send.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                  ctypes.POINTER(ctypes.c_size_t)]
_send.restype = wt.LPARAM


def _packed(point):
    x, y = point
    if not (-32768 <= x <= 32767 and -32768 <= y <= 32767):
        raise ValueError("Point exceeds the window message coordinate range.")
    return (x & 65535) | ((y & 65535) << 16)


def _client(hwnd, point):
    xy = gui.ScreenToClient(hwnd, point)
    _, _, w, h = gui.GetClientRect(hwnd)
    if not (0 <= xy[0] < w and 0 <= xy[1] < h):
        raise ValueError("Independent pointer requires a point inside the target client area.")
    return _packed(xy)


def check_window(window):
    hwnd = window["hwnd"]
    if (GetWindowThreadProcessId(hwnd)[1] != window["pid"]
            or not gui.IsWindowVisible(hwnd) or gui.IsIconic(hwnd)
            or not gui.IsWindowEnabled(hwnd) or win._is_window_cloaked(hwnd)
            or gui.GetClassName(hwnd) != window["class_name"]):
        raise RuntimeError("Window changed, hidden or blocked. Observe again.")


class WindowPointer:
    def __init__(self, window, check, overlay):
        self.window = window
        self.root = window["hwnd"]
        self.check = check
        self.overlay = overlay
        self.next_frame = 0

    def _owned(self, hwnd):
        return (gui.IsWindow(hwnd) and win.user32.GetAncestor(hwnd, 2) == self.root
                and GetWindowThreadProcessId(hwnd)[1] == self.window["pid"])

    def target(self, point):
        hwnd = self.root
        for _ in range(32):
            if not self._owned(hwnd) or not gui.IsWindowEnabled(hwnd) or not gui.IsWindowVisible(hwnd):
                raise ValueError("Blocked or foreign child window. Observe again.")
            _client(hwnd, point)
            # Skip invisible and transparent children. Never click through a disabled control.
            child = gui.ChildWindowFromPointEx(hwnd, gui.ScreenToClient(hwnd, point), 1 | 4)
            if child == hwnd:
                return hwnd
            if not child:
                raise ValueError("Independent pointer requires the window client area.")
            hwnd = child
        raise ValueError("Window nesting limit reached.")

    def _show(self, point, action, end=False):
        now = time.monotonic()
        if now < self.next_frame and not end:
            return
        self.next_frame = now + .024
        hit = win.user32.WindowFromPoint(win.POINT(*point))
        if hit and win.user32.GetAncestor(hit, 2) == self.root:
            self.overlay.flash_point(*point, label=action, duration_ms=640 if end else 250, cursor=True)
        else:
            self.overlay.hide()

    def perform(self, gesture, points, hwnd, start=None):
        if 18 in gesture.modifiers:
            raise ValueError("Alt requires system mode. Independent mode supports Ctrl and Shift flags.")
        mask = (8 if 17 in gesture.modifiers else 0) | (4 if 16 in gesture.modifiers else 0)
        down, bit, side = BUTTON[gesture.button]
        side <<= 16
        last = points[0]
        last_client = _client(hwnd, last)
        kind = gesture.kind
        origin = gui.ClientToScreen(hwnd,(0,0))
        bounds = gui.GetClientRect(hwnd)

        def check():
            self.check()
            if not self._owned(hwnd) or not gui.IsWindowEnabled(hwnd) or not gui.IsWindowVisible(hwnd):
                raise RuntimeError("Target control changed. Inspect the window before retrying.")

            if gui.ClientToScreen(hwnd,(0,0)) != origin or gui.GetClientRect(hwnd) != bounds:
                raise RuntimeError("Target client moved or resized. Observe again.")

        def held():
            check()
            if self.target(last) != hwnd:
                raise ValueError("Control changed during hold. Observe again.")
            self._show(last, kind)

        def send(msg, wp, lp):
            if not self._owned(hwnd):
                raise RuntimeError("Target disappeared during input.")
            # SMTO_BLOCK | SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT
            if not _send(hwnd, msg, wp, lp, 0x23, 220, None):
                raise RuntimeError("Window did not acknowledge input. Inspect the app before retrying.")

        check()
        if self.target(last) != hwnd:
            raise ValueError("Control beneath pointer changed. Observe again.")
        if kind == "move" and start and gesture.duration_ms:
            for p in gesture.samples([start, last], independent=True):
                check()
                if self.target(p) != hwnd:
                    raise ValueError("Animated move crossed a different control. Use a direct move.")
                send(wc.WM_MOUSEMOVE, mask, _client(hwnd, p))
                self._show(p, kind)
            self._show(last, kind, end=True)
            return
        send(wc.WM_MOUSEMOVE, mask, last_client)
        self._show(last, kind)
        if kind == "scroll":
            for pair in gesture.wheel_frames(check):
                for msg, delta in zip((0x20E, wc.WM_MOUSEWHEEL), pair):
                    if delta:
                        check()
                        send(msg, mask | ((delta & 65535) << 16), _packed(last))
        elif kind == "move":
            _wait(gesture.duration_ms / 1000, check)
        else:
            for i in range(gesture.count):
                if i:
                    _wait(.034, check)
                check()
                if self.target(last) != hwnd:
                    raise ValueError("Control changed before press. Observe again.")
                double = i == 1 and gui.GetClassLong(hwnd, -26) & wc.CS_DBLCLKS
                try:
                    send(down + (2 if double else 0), mask | bit | side, last_client)
                    if kind in ("drag", "draw"):
                        if gesture.hold_before_ms:
                            _wait(gesture.hold_before_ms / 1000, held)
                        for p in gesture.samples(points, independent=True):
                            check()
                            if self.target(p) != hwnd:
                                raise ValueError("Drag crossed another control. Observe again.")
                            last_client = _client(hwnd, p)
                            last = p
                            send(wc.WM_MOUSEMOVE, mask | bit, last_client)
                            self._show(p, kind)
                    elif kind == "hold":
                        _wait(gesture.duration_ms / 1000, held)
                finally:
                    # Always release the original recipient even on pause. Never retarget an up.
                    send(down + 1, mask | side, last_client)
        self._show(last, kind, end=True)
