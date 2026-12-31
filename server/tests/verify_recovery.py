"""Probe the worker boundary, real frame reuse, and the small-drift rules."""
import hashlib
from threading import Event
from time import monotonic
from unittest.mock import patch
from PIL import Image

from mouse_pad import MousePad, gui, wc, win_core
from uia_worker import UIAWorker
from window_session import _changed, _settle_ms, _stable_control
import window_capture
from pointer import Gesture


class BlockedPad(MousePad):
    def __init__(self):
        super().__init__()
        self.blocked = Event()
        self.release = Event()

    def _proc(self, hwnd, msg, wp, lp):
        if msg == wc.WM_APP + 20:
            self.blocked.set()
            self.release.wait(3)
            return 0
        return super()._proc(hwnd, msg, wp, lp)


def verify_timeout(pad):
    uia = UIAWorker()
    try:
        first = uia.snapshot_tree(pad.hwnd)
        old = uia._child
        uia.timeout = .18
        gui.PostMessage(pad.hwnd, wc.WM_APP + 20, 0, 0)
        assert pad.blocked.wait(1)
        t = monotonic()
        try:
            uia.snapshot_tree(pad.hwnd)
            raise AssertionError("A blocked window unexpectedly returned")
        except TimeoutError:
            assert old.poll() is not None and uia._child is None
        finally:
            pad.release.set()
        elapsed = round(1000 * (monotonic()-t))
        assert elapsed < 1200, elapsed
        uia.timeout = 12
        new = uia.snapshot_tree(pad.hwnd)
        assert uia._child.pid != old.pid and new["count"] > 0
        assert not {m["id"] for m in first["elements"]} & {m["id"] for m in new["elements"]}
        print("PASS forced UIA timeout and process exit ms", elapsed, "fresh tree and distinct IDs")
    finally:
        pad.release.set()
        child = uia._child
        uia.close()
        assert not child or child.poll() is not None


def verify_ocr(pad):
    win = win_core.resolve_window(hwnd=pad.hwnd)
    try:
        with patch.object(window_capture, "_ocr", wraps=window_capture._ocr) as ocr:
            img, _, first = window_capture.capture_window(win, True)
            assert "lines" in first, first
            key = img.size, hashlib.sha256(img.tobytes()).digest()
            _, _, same = window_capture.capture_window(win, True, key)
            assert same is None and ocr.await_count == 1
            _, _, new = window_capture.capture_window(win, True, (img.size, b"other"))
            assert "lines" in new and ocr.await_count == 2
            print("PASS real OCR calls over initial, identical and mismatched digests = 1, 0, 1")
    finally:
        window_capture.close_capture()


def verify_motion():
    delta = Image.new("L", (37,29))
    delta.paste(255, (12,0,14,29))
    assert not _changed(delta)
    delta.paste(255, (12,0,22,22))
    assert _changed(delta)
    frames = [Image.new("L", (37,29), shade) for shade in (30, 100, 185)]
    for frame in frames:
        frame.paste(245, (10,6,27,23))
        frame.paste(15, (17,8,20,20))
    assert _stable_control(*frames, (18,14))
    assert not _stable_control(*frames, (3,3))
    for frame in frames[1:]:
        frame.paste(245, (17,8,20,20))
    assert not _stable_control(*frames, (18,14))
    assert _settle_ms({"class_name":"Chrome_WidgetWin_1"},None) == 100
    g = Gesture.parse("drag","left",1,None,0,0,0,0,0)
    for miss in (1,6):
        pos = [(10,10)]
        checked = []

        def move(x,y,**kw):
            pos[0] = (x+miss, y)
            return pos[0]

        with patch.object(win_core, "move_mouse", side_effect=move), patch.object(
                win_core, "get_cursor_pos", side_effect=lambda: pos[0]):
            try:
                g._trace([(10,10),(32,25)], checked.append)
                assert miss == 1
            except RuntimeError as exc:
                assert miss == 6 and "missed" in str(exc)
            assert pos[0] in checked
    print("PASS caret, stable control over motion, changed control, web settle time and guarded 1px/6px drag misses")


if __name__ == "__main__":
    verify_motion()
    with BlockedPad() as pad:
        verify_timeout(pad)
        verify_ocr(pad)
