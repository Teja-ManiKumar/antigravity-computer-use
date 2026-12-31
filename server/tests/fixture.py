"""Disposable native controls. No editor sessions, files, or system clipboard."""
import os
import threading
import uuid

import win32api
import win32con as wc
import win32gui as gui
import win32event


class Fixture:
    def __init__(self, panels=False):
        self.panels = panels
        self.title = "AGY test " + uuid.uuid4().hex[:8]
        self.ready = threading.Event()
        self.stop = threading.Event()
        self.switch = threading.Event()
        self.request_custom = threading.Event()
        self.custom_ready = threading.Event()
        self.custom_text = ""
        self.covered = threading.Event()
        self.thread = threading.Thread(target=self._window, daemon=True)

    def __enter__(self):
        self.previous = gui.GetForegroundWindow()
        self.cursor = win32api.GetCursorPos()
        self.thread.start()
        if not self.ready.wait(4):
            self.__exit__()
            raise RuntimeError("Failed to create fixture")
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join(3)
        assert not self.thread.is_alive()
        if gui.IsWindow(self.previous):
            try:
                gui.SetForegroundWindow(self.previous)
            except Exception:
                pass
        if getattr(self, "restore_cursor", False):
            win32api.SetCursorPos(self.cursor)

    def _window(self):
        style = wc.WS_OVERLAPPEDWINDOW | wc.WS_VISIBLE
        child = wc.WS_CHILD | wc.WS_VISIBLE | wc.WS_TABSTOP
        module = win32api.GetModuleHandle(None)
        def create(cls, name, flags, x, y, width, height, parent=0, ctrl=0):
            return gui.CreateWindowEx(0, cls, name, flags, x, y, width, height,
                                      parent, ctrl, module, None)
        cls = gui.WNDCLASS()
        cls.lpszClassName = "AGYFixture" + str(os.getpid()) + self.title[-8:]
        cls.hInstance = module
        cls.hbrBackground = wc.COLOR_WINDOW + 1
        cls.lpfnWndProc = gui.DefWindowProc
        gui.RegisterClass(cls)
        self.hwnd = create(cls.lpszClassName, self.title, style, 170, 145, 540, 290)
        cover = None
        try:
            label = create("STATIC", "Window capture test", child | wc.SS_NOTIFY, 26, 14, 400, 28, self.hwnd, 100)
            def custom_proc(hwnd, msg, wp, lp):
                if msg == wc.WM_CHAR:
                    self.custom_text += chr(wp)
                    return 0
                return gui.CallWindowProc(original, hwnd, msg, wp, lp)
            original = gui.SetWindowLong(label, wc.GWL_WNDPROC, custom_proc)
            self.edit = create("EDIT", "Sample", child | wc.WS_BORDER | wc.ES_AUTOHSCROLL,
                               26, 50, 400, 34, self.hwnd, 101)
            self.check = create("BUTTON", "Test checkbox", child | wc.BS_AUTOCHECKBOX,
                                26, 108, 220, 36, self.hwnd, 102)
            create("EDIT", "PRIVATE_FIXTURE", child | wc.WS_BORDER | wc.ES_PASSWORD,
                   26, 165, 230, 30, self.hwnd, 103)
            if self.panels:
                create("STATIC","Radius 10",child,270,108,100,32,self.hwnd,104)
                create("STATIC","Radius 20",child,385,108,100,32,self.hwnd,105)
            gui.ShowWindow(self.hwnd, wc.SW_SHOW)
            gui.UpdateWindow(self.hwnd)
            gui.SetFocus(self.edit)
            self.ready.set()
            while not self.stop.is_set():
                win32event.MsgWaitForMultipleObjects((), False, 15, win32event.QS_ALLINPUT)
                if self.request_custom.is_set():
                    self.request_custom.clear()
                    gui.SetFocus(label)
                    self.custom_ready.set()
                if self.switch.is_set() and not cover:
                    cover = create(cls.lpszClassName, self.title + " cover", style,
                                   160, 135, 570, 330)
                    gui.UpdateWindow(cover)
                    self.covered.set()
                gui.PumpWaitingMessages()
        finally:
            if cover:
                gui.DestroyWindow(cover)
            gui.DestroyWindow(self.hwnd)
            gui.UnregisterClass(cls.lpszClassName, module)
