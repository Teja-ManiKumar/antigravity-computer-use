"""A native test surface. Observe only messages delivered to this test HWND."""
from __future__ import annotations
import sys
from pathlib import Path
import threading
import time
import uuid

import win32api
import win32con as wc
import win32event
import win32gui as gui

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import win_core

EVENTS = {wc.WM_MOUSEMOVE: "move", wc.WM_LBUTTONDOWN: "left+", wc.WM_LBUTTONUP: "left-",
          wc.WM_RBUTTONDOWN: "right+", wc.WM_RBUTTONUP: "right-",
          wc.WM_MBUTTONDOWN: "middle+", wc.WM_MBUTTONUP: "middle-",
          wc.WM_MOUSEWHEEL: "wheel", 0x020E: "horizontal",
          0x020B: "side+", 0x020C: "side-"}


class MousePad:
    def __init__(self, verbose=False, restore_cursor=True):
        self.restore_cursor = restore_cursor
        self.title = "AGY probe " + uuid.uuid4().hex[:8]
        self.verbose = verbose
        self.events = []
        self.system_points = []
        self.ready = threading.Event()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self.original = gui.GetForegroundWindow()
        self.cursor = win32api.GetCursorPos()
        self.thread.start()
        if not self.ready.wait(4):
            self.__exit__()
            raise RuntimeError("Probe setup failed")
        time.sleep(.14)
        return self

    def __exit__(self, *args):
        active = getattr(self, "hwnd", None) == gui.GetForegroundWindow()
        self.stop.set()
        self.thread.join(2)
        if active:
            if self.restore_cursor:
                win32api.SetCursorPos(self.cursor)
            if self.original and gui.IsWindow(self.original):
                try:
                    gui.SetForegroundWindow(self.original)
                except Exception:
                    pass
        assert not self.thread.is_alive()

    def _proc(self, hwnd, msg, wp, lp):
        if msg in EVENTS:
            pos = tuple(((lp >> k) & 65535) - (65536 if (lp >> k) & 32768 else 0) for k in (0, 16))
            if msg in (wc.WM_MOUSEWHEEL, 0x020E):
                pos = gui.ScreenToClient(hwnd, pos)
            t = round(time.perf_counter() * 1000, 2)
            entry = (t, EVENTS[msg], *pos, wp & 65535, ((wp >> 16) + 32768) % 65536 - 32768)
            self.events.append(entry)
            self.system_points.append(win32api.GetCursorPos())
            if self.verbose:
                print(*entry, "system_cursor", win32api.GetCursorPos(), flush=True)
            return 0
        if msg == wc.WM_PAINT:
            dc, ps = gui.BeginPaint(hwnd)
            try:
                gui.SetTextColor(dc, 0x473111)
                gui.DrawText(dc, "AGY Mouse Pad", -1, (32, 20, 500, 56), wc.DT_LEFT)
                for x, name in [(70, "Left"), (398, "Right")]:
                    gui.Rectangle(dc, x, 105, x+120, 192)
                    gui.DrawText(dc, name, -1, (x, 105, x+120, 192),
                                 wc.DT_CENTER | wc.DT_VCENTER | wc.DT_SINGLELINE)
            finally:
                gui.EndPaint(hwnd, ps)
            return 0
        if msg == wc.WM_CLOSE:
            self.stop.set()
            return 0
        return gui.DefWindowProc(hwnd, msg, wp, lp)

    def _run(self):
        cls = gui.WNDCLASS()
        cls.lpszClassName = self.title.replace(" ", "")
        cls.hInstance = win32api.GetModuleHandle(None)
        cls.hbrBackground = wc.COLOR_WINDOW + 1
        cls.hCursor = gui.LoadCursor(0, wc.IDC_ARROW)
        cls.lpfnWndProc = self._proc
        gui.RegisterClass(cls)
        self.hwnd = gui.CreateWindowEx(0, cls.lpszClassName, self.title,
                                       wc.WS_OVERLAPPEDWINDOW | wc.WS_VISIBLE, 230, 180,
                                       616, 365, 0, 0, cls.hInstance, None)
        try:
            gui.UpdateWindow(self.hwnd)
            gui.SetFocus(self.hwnd)
            self.ready.set()
            while not self.stop.is_set():
                win32event.MsgWaitForMultipleObjects((), False, 25, win32event.QS_ALLINPUT)
                gui.PumpWaitingMessages()
        finally:
            gui.DestroyWindow(self.hwnd)
            gui.UnregisterClass(cls.lpszClassName, cls.hInstance)


if __name__ == "__main__":
    with MousePad(verbose=True) as pad:
        print(pad.title, "system_cursor", win32api.GetCursorPos(), win_core.get_window_bounds(pad.hwnd), gui.ClientToScreen(pad.hwnd, (0,0)), flush=True)
        pad.stop.wait(120)
