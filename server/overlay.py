"""Pure Win32 click-through topmost highlight/annotation overlay."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import queue
import math
import win32gui as gui
from functools import lru_cache
import threading
import time
from typing import Any

from win_core import LRESULT, SW_HIDE, SW_SHOWNOACTIVATE, gdi32, kernel32, user32

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
LWA_COLORKEY = 0x00000001
LWA_ALPHA = 0x00000002

WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_TIMER = 0x0113
WM_APP_SHOW = 0x8001
WM_APP_HIDE = 0x8002
WM_APP_QUIT = 0x8003

PS_SOLID = 0
NULL_BRUSH = 5
TRANSPARENT_BK = 1
DT_LEFT = 0x00000000
DT_SINGLELINE = 0x00000020
DT_NOPREFIX = 0x00000800
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = ctypes.c_void_p(-1)

# Magenta color key for transparent interior.
COLORKEY_RGB = 0x00FF00FF
TIMER_HIDE = 1
TIMER_PULSE = 2
PULSE_SIZE = 88

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", ctypes.c_void_p),
    ]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", ctypes.c_void_p),
        ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", ctypes.c_byte * 32),
    ]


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


kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = ctypes.c_void_p
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.BeginPaint.restype = ctypes.c_void_p
user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.EndPaint.restype = wintypes.BOOL
user32.FillRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT), ctypes.c_void_p]
user32.FillRect.restype = ctypes.c_int
user32.DrawTextW.argtypes = [
    ctypes.c_void_p,
    wintypes.LPCWSTR,
    ctypes.c_int,
    ctypes.POINTER(wintypes.RECT),
    wintypes.UINT,
]
user32.DrawTextW.restype = ctypes.c_int
user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.BOOL]
user32.InvalidateRect.restype = wintypes.BOOL
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostQuitMessage.restype = None

gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
gdi32.CreateBitmap.restype = ctypes.c_void_p
gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
gdi32.CreateSolidBrush.restype = ctypes.c_void_p
gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.COLORREF]
gdi32.CreatePen.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi32.SelectObject.restype = ctypes.c_void_p
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.GetStockObject.argtypes = [ctypes.c_int]
gdi32.GetStockObject.restype = ctypes.c_void_p
gdi32.Rectangle.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
gdi32.Rectangle.restype = wintypes.BOOL
gdi32.SetBkMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdi32.SetBkMode.restype = ctypes.c_int
gdi32.SetTextColor.argtypes = [ctypes.c_void_p, wintypes.COLORREF]
gdi32.SetTextColor.restype = wintypes.COLORREF
gdi32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.LPCWSTR,
]
gdi32.CreateFontW.restype = ctypes.c_void_p


def _hex_to_colorref(color: str) -> int:
    s = (color or "").strip().lstrip("#")
    if len(s) != 6:
        return 0x0045D6FF  # fallback amber-orange (BGR)
    r = int(s[0:2], 16)
    g = int(s[2:4], 16)
    b = int(s[4:6], 16)
    # Avoid exact colorkey match
    colorref = r | (g << 8) | (b << 16)
    return 0x00FE00FF if colorref == COLORKEY_RGB else colorref


@lru_cache(maxsize=8)
def _pulse_pixels(accent, cursor=False):
    """Small premultiplied BGRA bitmap for a translucent, click-through pointer."""
    out = bytearray()
    for y in range(PULSE_SIZE):
        for x in range(PULSE_SIZE):
            radius = math.hypot(x - 43.5, y - 43.5)
            halo = 96 * math.exp(-((radius / 23) ** 2)) * min(1, radius / 10)
            ring = 185 * max(0, min(1, 1.6 - abs(radius - 13)))
            edge = 200 * max(0, min(1, 1.1 - abs(radius - 15)))
            alpha = round(min(255, max(halo, ring, edge)))
            color = (255, 255, 255) if edge > max(halo, ring) else accent
            out.extend([channel * alpha // 255 for channel in reversed(color)])
            out.append(alpha)
    if cursor:
        from PIL import Image, ImageDraw
        # Layered bitmap uses premultiplied BGRA. Anchor the tip at the exact point.
        layer = Image.frombytes("RGBa", (PULSE_SIZE, PULSE_SIZE), bytes(out), "raw", "BGRa").convert("RGBA")
        arrow = Image.new("RGBA", (PULSE_SIZE * 3, PULSE_SIZE * 3))
        draw = ImageDraw.Draw(arrow)
        points = [(44,44),(69,55),(58,59),(65,72),(59,75),(52,62),(45,70),(44,44)]
        path = [(3*x,3*y) for x,y in points]
        draw.line(path, fill=(20,28,48,190), width=15, joint="curve")
        draw.line(path, fill="white", width=10, joint="curve")
        draw.polygon(path, fill=accent)
        layer.alpha_composite(arrow.resize(layer.size, Image.Resampling.LANCZOS))
        return layer.convert("RGBa").tobytes("raw","BGRa")
    return bytes(out)


class HighlightOverlay:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._hwnd: int | None = None
        self._pulse = None
        self._pulse_dc = None
        self._ready = threading.Event()
        self._wndproc_ref: Any = None
        self._current: dict[str, Any] = {"w": 100, "box_w": 100, "h": 100, "color": 0x00FF8000, "label": "", "border": 3}
        self._class_name = f"AntigravityCUOverlay_{int(time.time() * 1000)}"
        self._thread = threading.Thread(target=self._run_loop, name="cu-overlay", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=1.5)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        if not self.enabled:
            self.hide()

    def flash_rect(
        self,
        left: int,
        top: int,
        width: int,
        height: int,
        duration_ms: int = 450,
        color: str = "#00A8FF",
        label: str = "",
        border: int = 3,
    ) -> None:
        if not self.enabled or not self._hwnd:
            return
        self._queue.put(
            {
                "left": int(left),
                "top": int(top),
                "width": max(16, int(width)),
                "height": max(16, int(height)),
                "duration_ms": max(80, min(10000, int(duration_ms))),
                "color": _hex_to_colorref(color),
                "label": (label or "")[:80],
                "border": max(2, min(8, int(border))),
            }
        )
        user32.PostMessageW(self._hwnd, WM_APP_SHOW, 0, 0)

    def flash_point(self, x: int, y: int, label: str = "", duration_ms: int = 320, color: str | None = None, *, cursor=False) -> None:
        if not self.enabled or not self._hwnd:
            return
        accent = ((112, 82, 255) if label in ("drag", "hold", "draw") else
                  (0, 167, 150) if label == "scroll" else (17, 139, 255))
        if color is not None:
            accent = tuple(bytes.fromhex(color.strip().lstrip("#")))
            if len(accent) != 3:
                raise ValueError("Use a six-digit RGB color.")
        self._queue.put({"point": (int(x), int(y)), "accent": accent, "cursor": cursor,
                         "duration_ms": max(120, min(int(duration_ms), 800))})
        user32.PostMessageW(self._hwnd, WM_APP_SHOW, 0, 0)

    def _end_pulse(self, hwnd):
        user32.KillTimer(hwnd, TIMER_PULSE)
        if self._pulse:
            user32.ShowWindow(self._pulse, SW_HIDE)
        if self._pulse_dc:
            dc, bitmap, old = self._pulse_dc
            gui.SelectObject(dc, old)
            gui.DeleteObject(bitmap)
            gui.DeleteDC(dc)
            self._pulse_dc = None

    def _draw_pulse(self, hwnd):
        if not self._pulse_dc:
            return
        progress = (time.monotonic() - self._start) / self._duration
        if progress >= 1:
            self._end_pulse(hwnd)
            return
        opacity = round(255 * (1 - progress ** 2))
        gui.UpdateLayeredWindow(self._pulse, 0, self._pos, (PULSE_SIZE, PULSE_SIZE),
                                self._pulse_dc[0], (0, 0), 0, (0, 0, opacity, 1), 2)

    def _begin_pulse(self, hwnd, item):
        if not self._pulse:
            return
        dc = gui.CreateCompatibleDC(0)
        bitmap = gdi32.CreateBitmap(PULSE_SIZE, PULSE_SIZE, 1, 32, _pulse_pixels(item["accent"], item["cursor"]))
        if not bitmap:
            gui.DeleteDC(dc)
            return
        old = gui.SelectObject(dc, bitmap)
        self._pulse_dc = dc, bitmap, old
        self._pos = tuple(v - PULSE_SIZE // 2 for v in item["point"])
        self._start = time.monotonic()
        self._duration = item["duration_ms"] / 1000
        self._draw_pulse(hwnd)
        user32.ShowWindow(self._pulse, SW_SHOWNOACTIVATE)
        user32.SetTimer(hwnd, TIMER_PULSE, 22, None)

    def hide(self) -> None:
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_APP_HIDE, 0, 0)

    def close(self) -> None:
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_APP_QUIT, 0, 0)
        if self._thread.is_alive():
            self._thread.join(timeout=0.5)

    def _paint(self, hwnd: int) -> None:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        if not hdc:
            return
        try:
            st = self._current
            w = st["w"]
            h = st["h"]
            box_w = st["box_w"]
            border = st["border"]
            color = st["color"]
            label = st["label"]
            label_bar_h = 24 if label else 0

            bg_brush = gdi32.CreateSolidBrush(COLORKEY_RGB)
            full_rc = wintypes.RECT(0, 0, w, h)
            user32.FillRect(hdc, ctypes.byref(full_rc), bg_brush)
            gdi32.DeleteObject(bg_brush)

            pen = gdi32.CreatePen(PS_SOLID, border, color)
            old_pen = gdi32.SelectObject(hdc, pen)
            old_brush = gdi32.SelectObject(hdc, gdi32.GetStockObject(NULL_BRUSH))
            pad = max(1, border // 2)
            box_top = label_bar_h + pad
            gdi32.Rectangle(hdc, pad, box_top, box_w - pad, h - pad)
            gdi32.SelectObject(hdc, old_brush)
            gdi32.SelectObject(hdc, old_pen)
            gdi32.DeleteObject(pen)

            if label:
                tag_w = min(w, max(64, len(label) * 8 + 16))
                tag_rc = wintypes.RECT(0, 0, tag_w, label_bar_h)
                tag_brush = gdi32.CreateSolidBrush(color)
                user32.FillRect(hdc, ctypes.byref(tag_rc), tag_brush)
                gdi32.DeleteObject(tag_brush)
                font = gdi32.CreateFontW(-13, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 0, 0, "Segoe UI")
                old_font = gdi32.SelectObject(hdc, font)
                gdi32.SetBkMode(hdc, TRANSPARENT_BK)
                gdi32.SetTextColor(hdc, 0x00FFFFFF)
                text_rc = wintypes.RECT(6, 2, tag_w - 4, label_bar_h - 2)
                user32.DrawTextW(hdc, label, -1, ctypes.byref(text_rc), DT_LEFT | DT_SINGLELINE | DT_NOPREFIX)
                gdi32.SelectObject(hdc, old_font)
                gdi32.DeleteObject(font)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))

    def _run_loop(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)

        def _wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_PAINT:
                self._paint(hwnd)
                return 0
            if msg == WM_TIMER and wparam == TIMER_PULSE:
                self._draw_pulse(hwnd)
                return 0
            if msg == WM_TIMER and wparam == TIMER_HIDE:
                user32.KillTimer(hwnd, TIMER_HIDE)
                user32.ShowWindow(hwnd, SW_HIDE)
                return 0
            if msg == WM_APP_SHOW:
                item = None
                while not self._queue.empty():
                    try:
                        item = self._queue.get_nowait()
                    except queue.Empty:
                        break
                if item:
                    self._end_pulse(hwnd)
                    if "point" in item:
                        user32.ShowWindow(hwnd, SW_HIDE)
                        self._begin_pulse(hwnd, item)
                        return 0
                    label_bar_h = 24 if item["label"] else 0
                    label_w = max(64, len(item["label"]) * 8 + 16) if item["label"] else 0
                    box_w = item["width"]
                    total_w = max(box_w, label_w)
                    total_h = item["height"] + label_bar_h
                    top_y = item["top"] - label_bar_h
                    self._current = {
                        "w": total_w,
                        "box_w": box_w,
                        "h": total_h,
                        "color": item["color"],
                        "label": item["label"],
                        "border": item["border"],
                    }
                    user32.SetWindowPos(
                        hwnd, HWND_TOPMOST, item["left"], top_y, total_w, total_h, SWP_NOACTIVATE
                    )
                    user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                    user32.InvalidateRect(hwnd, None, True)
                    user32.KillTimer(hwnd, TIMER_HIDE)
                    user32.SetTimer(hwnd, TIMER_HIDE, item["duration_ms"], None)
                return 0
            if msg == WM_APP_HIDE:
                self._end_pulse(hwnd)
                user32.KillTimer(hwnd, TIMER_HIDE)
                user32.ShowWindow(hwnd, SW_HIDE)
                return 0
            if msg == WM_APP_QUIT:
                self._end_pulse(hwnd)
                if self._pulse:
                    user32.DestroyWindow(self._pulse)
                    self._pulse = None
                user32.KillTimer(hwnd, TIMER_HIDE)
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._ready.set()
            return

        ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        hwnd = user32.CreateWindowExW(
            ex_style, self._class_name, "CUOverlay", WS_POPUP, 0, 0, 100, 100, None, None, hinst, None
        )
        if not hwnd:
            self._ready.set()
            return
        user32.SetLayeredWindowAttributes(hwnd, COLORKEY_RGB, 235, LWA_COLORKEY | LWA_ALPHA)
        self._pulse = user32.CreateWindowExW(
            ex_style, "STATIC", "", WS_POPUP, 0, 0, PULSE_SIZE, PULSE_SIZE, None, None, hinst, None)
        self._hwnd = int(hwnd)
        self._ready.set()

        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
