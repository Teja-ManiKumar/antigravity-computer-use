"""Explicit system touch on one foreground window. Never emulate a failed tap with a click."""
from __future__ import annotations
import ctypes as c
from ctypes import wintypes as wt
import math
from threading import Lock
import time

import win_core as win
from pointer import _wait

U = c.c_uint32
PT_TOUCH = 2
INRANGE, CONTACT, CANCEL, DOWN, UPDATE, UP = 2, 4, 0x8000, 0x10000, 0x20000, 0x40000
_lock = Lock()
_initialized = False


class Pointer(c.Structure):
    _fields_ = [("kind",U),("id",U),("frame",U),("flags",U),("device",wt.HANDLE),("target",wt.HWND),
                ("pos",win.POINT),("himetric",win.POINT),("raw",win.POINT),("raw_metric",win.POINT),
                ("time",U),("history",U),("input",c.c_int32),("key_state",U),
                ("counter",c.c_uint64),("button_change",U)]


class Contact(c.Structure):
    _fields_ = [("pointer",Pointer),("flags",U),("mask",U),("area",win.RECT),("raw",win.RECT),
                ("orientation",U),("pressure",U)]


def _initialize():
    global _initialized
    if _initialized:
        return
    init = win.user32.InitializeTouchInjection
    init.argtypes = [U,U]
    init.restype = wt.BOOL
    send = win.user32.InjectTouchInput
    send.argtypes = [U,c.POINTER(Contact)]
    send.restype = wt.BOOL
    if not init(2,1):
        raise c.WinError(c.get_last_error())
    _initialized = True


def _frame(points, flag, pressure, guard=None):
    contacts = (Contact*len(points))()
    for index,(x,y) in enumerate(points):
        item = contacts[index]
        item.pointer.kind = PT_TOUCH
        item.pointer.id = index
        item.pointer.flags = flag
        item.pointer.pos = win.POINT(x,y)
        item.mask = 1|4  # CONTACTAREA | PRESSURE
        item.area = win.RECT(x-2,y-2,x+2,y+2)
        item.pressure = pressure
    for attempt in range(3):
        if guard:
            for point in points:
                guard(point)
            win._check_latch()
        if win.user32.InjectTouchInput(len(points),contacts):
            return
        code = c.get_last_error()
        # ERROR_NOT_READY means Windows did not accept this exact frame.
        if code != 21 or attempt == 2:
            raise RuntimeError(f"Windows rejected touch frame {flag:#x} ({len(points)} contacts, error {code}).")
        time.sleep(.001)


def perform(paths, duration_ms, pressure, guard):
    if not 1 <= pressure <= 1024 or not 1 <= duration_ms <= 5000:
        raise ValueError("Use pressure 1–1024 and duration_ms 1–5000.")
    count = len(paths[0])
    if any(len(p)!=count for p in paths):
        raise ValueError("Touch paths must have equal sample counts.")
    frames = max(count-1,math.ceil(duration_ms/12))
    schedule = []
    for i in range(frames+1):
        step = i*(count-1)/frames
        a,b = int(step),min(count-1,int(step)+1)
        points = [tuple(round(x+(y-x)*(step-a)) for x,y in zip(path[a],path[b])) for path in paths]
        if len(set(points)) != len(points):
            raise ValueError("Touch contacts must remain distinct.")
        for point in points:
            guard(point)
        schedule.append(points)
    if not _lock.acquire(blocking=False):
        raise RuntimeError("Touch gesture in progress.")
    try:
        _initialize()
        last = schedule[0]
        _frame(last,DOWN|INRANGE|CONTACT,pressure,guard)
        try:
            start = time.monotonic()
            for i,points in enumerate(schedule[1:],1):
                _wait(start+duration_ms*i/(1000*frames)-time.monotonic(),win._check_latch)
                _frame(points,UPDATE|INRANGE|CONTACT,pressure,guard)
                last = points
            # Windows requires UP at the precise location of the preceding UPDATE.
            _frame(last,UP,pressure,guard)
        except BaseException:
            _frame(last,UP|CANCEL,pressure)
            raise
    finally:
        _lock.release()
    return {"action":"touch","contacts":len(paths),"frames":len(schedule)+1}
