"""Probe real mouse steering, timed curves and image feedback via public stdio tools."""
import asyncio

from flow import tools
from mouse_pad import MousePad, gui, wc, win32api, win_core
from screen_engine import ScreenEngine
from verify_freeform import point, pressed, sequence
from verify_ink import Canvas


async def steer(call, pad):
    a = point(pad, 80, 125)
    r = await call("desktop_mouse", steps=[dict(action="down", **a, target_hwnd=pad.hwnd)],
                   keep_down_ms=5000)
    try:
        assert r["held_buttons"] == ["left"] and pressed(1)
        moved = await call("desktop_mouse", steps=[
            dict(action="move", coord_space="relative", path=[[30, -30], [95, 0]], duration_ms=120)
        ], around_cursor=220)
        assert moved["ok"] and moved["held_buttons"] == ["left"] and pressed(1), moved
        assert 0 < moved["hold_remaining_ms"] < r["hold_remaining_ms"]
        assert moved["cursor_image"] == [110, 110] and moved["screenshot"]["src_width"] == 220
        assert moved["_bytes"]
        released = await call("desktop_mouse", screenshot_id=moved["screenshot"]["id"], steps=[
            dict(action="up", path=[[140, 165], [181, 73]], x=206, y=110,
                 duration_ms=200, target_hwnd=pad.hwnd, modifiers=["shift"])
        ])
        assert released["ok"] and not released["held_buttons"] and not pressed(1) and not pressed(16)
        assert released["cursor"] == [a["x"] + 191, a["y"]]
    finally:
        if pressed(1):
            await call("desktop_mouse", steps=[dict(action="release")])
    await asyncio.sleep(.045)
    assert sequence(pad.events) == ["left+", "left-"]
    moves = [e for e in pad.events if e[1] == "move" and e[4] & 5 == 5]
    assert len(moves) >= 30 and {(205, 180), (246, 88), (271, 125)} <= {e[2:4] for e in moves}
    assert next(e for e in pad.events if e[1] == "left-")[4] & 4
    assert moves[-1][0] - moves[0][0] >= 165
    print("PASS continuous hold across calls, 220px cursor crop, Shift held through timed release",
          len(moves), "moves")
    # Ending an old hold cannot authorize an unrelated new down.
    await call("desktop_mouse", steps=[dict(action="down", **a)], keep_down_ms=2500)
    await call("desktop_mouse", steps=[dict(action="up"), dict(action="down", **a)], error="unpaired")
    assert not pressed(1)


async def curves(call, pad):
    x, y = gui.ClientToScreen(pad.hwnd, (0, 0))
    region = [x, y, 560, 280]
    old = await call("desktop_mouse", region=region)
    curve = [[50, 240], [50, 40], [250, 40], [250, 240]]
    before = win32api.GetCursorPos()
    await call("desktop_mouse", screenshot_id=old["screenshot"]["id"],
               steps=[dict(action="click", x=122, y=80),
                      dict(action="draw", curve="cubic", strokes=[curve[:-1]])], error="cubic")
    assert win32api.GetCursorPos() == before and not pad.strokes
    reply = await call("desktop_mouse", screenshot_id=old["screenshot"]["id"], region=region,
                       steps=[dict(action="draw", strokes=[curve, [[300, 70], [300, 270],
                                  [500, 270], [500, 70]]], curve="cubic", target_hwnd=pad.hwnd,
                                  duration_ms=230)], wait_for="change_and_stable", timeout_ms=1500)
    assert reply["ok"] and reply["_bytes"] and len(pad.strokes) == 2, reply
    effect = reply["effect"]
    assert effect["changed"] and effect["stable"] and effect["samples"] >= 3
    pixels = ScreenEngine.grab(*region)
    for p in [(150, 90), (400, 220)]:
        red, _, blue = pixels.getpixel(p)
        assert blue > red + 60, (p, pixels.getpixel(p))
    assert pixels.getpixel((50, 40)) == pixels.getpixel((400, 70)) == (255, 255, 255)
    print("PASS two cubic strokes through verified canvas pixels, stable change in", effect["samples"],
          "samples and", effect["elapsed_ms"], "ms")
    pad.events.clear()
    unchanged = await call("desktop_mouse", steps=[dict(action="middle_click", **point(pad, 125, 188))],
                           region=region, wait_for="change_and_stable", timeout_ms=320,
                           include_screenshot=False)
    assert not unchanged["ok"] and unchanged["completed"] == 1 and "_bytes" not in unchanged
    assert unchanged["reason"] == "no_desktop_change" and not unchanged["effect"]["changed"]
    assert sequence(pad.events) == ["middle+", "middle-"]
    print("PASS no effect timed out with no replay and no image")


class HandTool(MousePad):
    def __init__(self):
        super().__init__()
        self.keys = []

    def _proc(self, hwnd, msg, wp, lp):
        if msg == wc.WM_SETCURSOR and lp & 65535 == wc.HTCLIENT:
            gui.SetCursor(gui.LoadCursor(0, wc.IDC_CROSS))
            return 1
        if msg in (wc.WM_KEYDOWN, wc.WM_KEYUP) and wp == wc.VK_SPACE:
            self.keys.append("space+" if msg == wc.WM_KEYDOWN else "space-")
        if msg in (wc.WM_LBUTTONDOWN, wc.WM_LBUTTONUP):
            self.keys.append("mouse+" if msg == wc.WM_LBUTTONDOWN else "mouse-")
        return super()._proc(hwnd, msg, wp, lp)


async def pan_and_interrupt(call, pad):
    if gui.GetForegroundWindow() != pad.hwnd:
        win_core.focus_window(pad.hwnd)
    a = point(pad, 120, 115)
    b = point(pad, 400, 125)
    await call("desktop_mouse", steps=[dict(action="hover", **a), dict(action="wait", duration_ms=70)])
    status = await call("desktop_mouse", include_screenshot=False)
    assert status["cursor_shape"] == "crosshair" and status["under_cursor_hwnd"] == pad.hwnd, status
    drag = dict(action="drag", **a, modifiers=["space"], duration_ms=160, x2=b["x"], y2=b["y"])
    await call("desktop_mouse", steps=[drag], error="target_hwnd")
    assert not pad.keys
    result = await call("desktop_mouse", steps=[dict(drag, target_hwnd=pad.hwnd)])
    await asyncio.sleep(.05)
    assert result["ok"] and not pressed(wc.VK_SPACE) and not pressed(1), result
    assert pad.keys == ["space+", "mouse+", "mouse-", "space-"], pad.keys
    print("PASS native crosshair detected, Space held through a foreground drag, unpinned Space blocked")
    region = [a["x"] - 20, a["y"] - 40, 360, 155]
    pad.events.clear()
    task = asyncio.create_task(call("desktop_mouse", steps=[dict(action="down", **a)], region=region,
                                    keep_down_ms=4000, wait_for="change", timeout_ms=2200))
    try:
        for _ in range(100):
            if pressed(1) or task.done():
                break
            await asyncio.sleep(.01)
        assert pressed(1)
        await asyncio.sleep(.16)
        dest = gui.ClientToScreen(pad.hwnd, (200, 175))
        win32api.SetCursorPos(dest)
    finally:
        result = await task
    assert result["paused"] and result["reason"] == "human_intervention" and not pressed(1), result
    assert win32api.GetCursorPos() == dest and "_bytes" not in result
    print("PASS takeover during a visual wait released the mouse and left control paused")


async def main():
    async with tools() as call:
        with Canvas() as pad:
            await steer(call, pad)
        with Canvas() as pad:
            await curves(call, pad)
        with HandTool() as pad:
            await pan_and_interrupt(call, pad)


if __name__ == "__main__":
    asyncio.run(main())
