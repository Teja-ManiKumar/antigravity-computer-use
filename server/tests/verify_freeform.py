"""Real Windows mouse input restricted to disposable test windows."""

import asyncio
from time import perf_counter
from flow import tools
from mouse_pad import MousePad, gui, win32api, win_core, wc
from screen_engine import ScreenEngine
from verify_ink import Canvas


class DriftPad(MousePad):
    changed = False

    def _proc(self, hwnd, msg, wp, lp):
        if msg == wc.WM_PAINT and self.changed:
            dc, ps = gui.BeginPaint(hwnd)
            try:
                gui.FillRect(dc, (50, 65, 200, 190), gui.GetStockObject(wc.BLACK_BRUSH))
            finally:
                gui.EndPaint(hwnd, ps)
            return 0
        return super()._proc(hwnd, msg, wp, lp)


def pressed(vk):
    return bool(win_core.user32.GetAsyncKeyState(vk) & 0x8000)


def point(pad, x, y):
    x, y = gui.ClientToScreen(pad.hwnd, (x, y))
    assert gui.GetAncestor(gui.WindowFromPoint((x, y)), 2) == pad.hwnd
    return {"x": x, "y": y}


def sequence(events):
    return [e[1] for e in events if e[1] != "move"]


def paper_plane():
    """Design in image pixels. Only Windows mouse events create the ink."""
    nose = [477, 39]
    paths = [
        [[207, 101], nose, [373, 196], [315, 157], [263, 198], [269, 131], [207, 101]],
        [[269, 131], nose, [293, 143], [263, 198]],
        [[293, 143], [315, 157]],
        [[214, 132], [242, 147]], [[196, 144], [230, 161]], [[222, 172], [235, 178]],
    ]

    def curve(a, b, c, d, n):
        return [[round((1-t)**3*p + 3*t*(1-t)**2*q + 3*t*t*(1-t)*r + t**3*s)
                 for p,q,r,s in zip(a,b,c,d)] for t in (i/n for i in range(n+1))]

    # Trace a looping dashed flight path behind the glider.
    trail = curve([45, 246], [107, 248], [166, 158], [126, 154], 40)
    trail += curve([126, 154], [69, 148], [121, 307], [244, 204], 60)[1:]
    paths.extend(trail[i:i+7] for i in range(0, 100, 10))
    for x,y,scale in [(62,100,0.86), (403,249,0.90)]:
        cloud = curve([0,0], [-17,-1], [-13,-32], [8,-28], 12)
        cloud += curve([8,-28], [15,-67], [65,-65], [68,-29], 20)[1:]
        cloud += curve([68,-29], [99,-43], [107,0], [83,0], 15)[1:] + [[0,0]]
        paths.append([[x+round(u*scale), y+round(v*scale)] for u,v in cloud])
    for x,y,size in [(176,53,7), (478,155,9), (328,238,6)]:
        paths.extend([[[x-size,y],[x+size,y]], [[x,y-size],[x,y+size]]])
    return paths


async def check_canvas(call):
    with Canvas() as canvas:
        x, y = gui.ClientToScreen(canvas.hwnd, (10, 6))
        area = [x, y, 560, 290]
        observation = await call("desktop_mouse", region=area)
        paths = paper_plane()
        result = await call(
            "desktop_mouse", screenshot_id=observation["screenshot"]["id"],
            steps=[dict(action="draw", strokes=paths, target_hwnd=canvas.hwnd)],
            region=area, settle_ms=100, restore_cursor=True,
        )
        assert result["ok"] and result["_bytes"] and result["cursor_restored"], result
        assert len(canvas.strokes)==len(paths) and not canvas.down
        picture = ScreenEngine.grab(*area)
        for line in paths:
            for point in line:
                red, _, blue = picture.getpixel(tuple(point))
                assert blue > red+80, point
        assert picture.getpixel((180, 120))==(255,255,255)
        print("PASS shared desktop canvas",len(paths),"strokes,",sum(map(len,paths)),
              "vertices verified from actual pixels,",result["elapsed_ms"],"ms dispatch")
        return picture


async def main():
    async with tools() as call:
        await check_canvas(call)
        with DriftPad() as pad:
            if gui.GetForegroundWindow() != pad.hwnd:
                win_core.focus_window(pad.hwnd)
            a = point(pad, 120, 142)
            b = point(pad, 452, 148)
            initial = win32api.GetCursorPos()
            await call(
                "desktop_mouse",
                steps=[dict(action="click", **a), dict(action="down", **b)],
                error="unpaired",
            )
            await call(
                "desktop_mouse",
                steps=[dict(action="click", **a), dict(action="move", x=10**7, y=10)],
                error="outside",
            )
            await call(
                "desktop_mouse",
                steps=[dict(action="click", **a, target_hwnd=pad.hwnd + 1)],
                error="target",
            )
            assert initial == win32api.GetCursorPos() and not sequence(pad.events)
            print(
                "PASS full preflight blocked bad tail, out-of-desktop point and wrong HWND before input"
            )
            pad.events.clear()
            line = [list(gui.ClientToScreen(pad.hwnd, p)) for p in [(184, 100), (242, 220), (322, 116)]]
            result = await call(
                "desktop_mouse",
                steps=[
                    dict(action="move", **a),
                    dict(action="key_down", key="shift"),
                    dict(action="down", button="middle"),
                    dict(action="wait", duration_ms=75),
                    dict(action="move", path=line, **b, duration_ms=220),
                    dict(action="scroll", scroll_y=80, scroll_x=-42),
                    dict(action="up", button="middle"),
                    dict(action="key_up", key="shift"),
                ],
                restore_cursor=True,
            )
            await asyncio.sleep(0.04)
            assert result["ok"] and result["completed"] == 8 and result["cursor_restored"], result
            assert not result["held_buttons"] and not pressed(16) and not pressed(4)
            assert win32api.GetCursorPos() == initial
            assert sequence(pad.events) == ["middle+", "wheel", "horizontal", "middle-"], sequence(
                pad.events
            )
            moves = [e for e in pad.events if e[1] == "move" and e[4] & 16 and e[4] & 4]
            assert {(184, 100), (242, 220), (322, 116), (452, 148)} <= {e[2:4] for e in moves}, len(
                moves
            )
            assert [e[5] for e in pad.events if e[1] in ("wheel", "horizontal")] == [-80, -42]
            assert (
                next(e[0] for e in pad.events if e[1] == "middle-")
                - next(e[0] for e in pad.events if e[1] == "middle+")
                >= 290
            )
            print(
                "PASS one call, held Shift+middle over all vertices, timed wait, two wheel axes, restored cursor",
                len(moves),
            )
            await image_and_ink(call, pad)
            await chords(call, pad)
            await holds(call, pad)
            await takeover(call, pad)


async def image_and_ink(call, pad):
    x, y = gui.ClientToScreen(pad.hwnd, (0, 0))
    region = [x, y, 560, 260]
    d = await call("desktop_mouse", region=region, max_dim=320)
    tf = d["screenshot"]
    assert d["_bytes"] and tf["img_width"] == 320
    sx, sy = ScreenEngine.image_point(tf, x + 120, y + 148)
    tx, ty = ScreenEngine.image_point(tf, x + 452, y + 148)
    pad.events.clear()
    r = await call(
        "desktop_mouse",
        screenshot_id=tf["id"],
        steps=[
            dict(action="drag", x=sx, y=sy, x2=tx, y2=ty, path=[[130, 32], [180, 97]], duration_ms=175)
        ],
        include_screenshot=True,
        region=region,
        max_dim=320,
    )
    assert r["ok"] and r["_bytes"] and r["screenshot"]["id"] != tf["id"], r
    assert abs(r["cursor"][0] - (x + 452)) <= 1 and abs(r["cursor"][1] - (y + 148)) <= 1
    await call(
        "desktop_mouse", screenshot_id=tf["id"], steps=[dict(action="click", x=sx, y=sy)], error="stale"
    )
    print("PASS scaled desktop image path, refreshed region and rejected stale ID")
    pad.events.clear()
    pad.changed = True
    gui.InvalidateRect(pad.hwnd, None, True)
    await asyncio.sleep(0.14)
    await call(
        "desktop_mouse",
        screenshot_id=r["screenshot"]["id"],
        steps=[dict(action="click", x=sx, y=sy)],
        error="pixels changed",
    )
    assert not sequence(pad.events)
    pad.changed = False
    gui.InvalidateRect(pad.hwnd, None, True)
    await asyncio.sleep(0.14)
    info = await call("desktop_mouse", region=region)
    r = await call(
        "desktop_mouse",
        coord_space="normalized",
        screenshot_id=info["screenshot"]["id"],
        steps=[dict(action="move", x=0.25, y=0.5), dict(action="click", button="x1")],
    )
    assert r["ok"] and r["cursor"] == [x + 140, y + 130], r
    await asyncio.sleep(0.04)
    assert sequence(pad.events) == ["side+", "side-"]
    print("PASS blocked changed target pixels and verified normalized side click on fresh image")
    pad.events.clear()
    strokes = [
        [[x + 70, y + 106], [x + 114, y + 184], [x + 191, y + 115]],
        [[x + 234, y + 180], [x + 292, y + 90], [x + 334, y + 208]],
    ]
    r = await call(
        "desktop_mouse",
        steps=[
            dict(action="draw", strokes=strokes, duration_ms=130),
            dict(action="move", coord_space="relative", x=20, y=-5),
            dict(action="double_click", button="right"),
        ],
    )
    await asyncio.sleep(0.06)
    assert r["ok"] and r["cursor"] == [x + 354, y + 203], r
    assert sequence(pad.events) == ["left+", "left-"] * 2 + ["right+", "right-"] * 2, sequence(
        pad.events
    )
    assert {(114, 184), (292, 90)} <= {e[2:4] for e in pad.events if e[1] == "move" and e[4] & 1}
    print("PASS multi-stroke freehand drawing, relative motion and double right click")
    pad.events.clear()
    r = await call(
        "mouse_action",
        action="drag",
        x=x + 70,
        y=y + 106,
        path=strokes[0][1:],
        button="middle",
        modifiers=["ctrl"],
        hold_before_ms=35,
        duration_ms=140,
    )
    assert r["ok"] and not pressed(17) and not pressed(4), r
    r = await call("mouse_action", action="draw", strokes=strokes, restore_cursor=True)
    await asyncio.sleep(0.05)
    assert (
        r["cursor_restored"] and sequence(pad.events) == ["middle+", "middle-"] + ["left+", "left-"] * 2
    )
    assert any(e[2:4] == (114, 184) and e[4] & 8 and e[4] & 16 for e in pad.events)
    print("PASS existing mouse_action accepted Ctrl+middle path and multi-stroke draw")


async def chords(call, pad):
    a = point(pad, 105, 128)
    pad.events.clear()
    r = await call(
        "desktop_mouse",
        steps=[
            dict(action="down", **a),
            dict(action="down", button="right"),
            dict(action="move", path=[[40, 10], [115, 22]], coord_space="relative", duration_ms=100),
            dict(action="up", button="right"),
            dict(action="up"),
        ],
    )
    await asyncio.sleep(0.03)
    assert r["ok"] and r["cursor"] == [a["x"] + 115, a["y"] + 22] and not r["held_buttons"], r
    assert sequence(pad.events) == ["left+", "right+", "right-", "left-"]
    assert any(e[1] == "move" and e[4] & 3 == 3 for e in pad.events)
    print("PASS simultaneous left and right drag with separate releases")
    pad.events.clear()
    await call("mouse_action", action="down", **a)
    try:
        move = await call("mouse_action", action="move", coord_space="relative",
                          path=[[23, 18], [72, 6]], duration_ms=80)
        assert move["held_buttons"] == ["left"] and pressed(1)
        assert move["cursor"] == [a["x"] + 72, a["y"] + 6]
    finally:
        await call("mouse_action", action="up")
    assert not pressed(1)
    print("PASS legacy split down, relative path and up")


async def holds(call, pad):
    a = point(pad, 125, 128)
    pad.events.clear()
    r = await call("desktop_mouse", steps=[dict(action="down", **a)], keep_down_ms=3500)
    assert r["held_buttons"] == ["left"] and pressed(1)
    info = await call("desktop_mouse", include_screenshot=False)
    assert 0 < info["hold_remaining_ms"] <= 3500
    r = await call(
        "desktop_mouse",
        steps=[
            dict(action="move", coord_space="relative", x=60, y=32, duration_ms=90),
            dict(action="up"),
        ],
    )
    assert r["ok"] and not pressed(1)
    assert r["cursor"] == [a["x"] + 60, a["y"] + 32]
    print("PASS split down, inspect, move and release across calls")
    await call("desktop_mouse", steps=[dict(action="down", **a)], keep_down_ms=3500)
    await call("desktop_mouse", steps=[dict(action="up", button="right")], error="unpaired")
    assert not pressed(1)
    await call("desktop_mouse", steps=[dict(action="down", **a)], keep_down_ms=3500)
    r = await call("desktop_mouse", steps=[dict(action="release")])
    assert r["ok"] and not r["held_buttons"] and not pressed(1)
    print("PASS released inherited button on invalid continuation and explicit release")
    r = await call("desktop_mouse", steps=[dict(action="down", **a)], keep_down_ms=350)
    assert pressed(1)
    await asyncio.sleep(0.52)
    assert not pressed(1)
    status = (await call("control_state"))["safety"]
    assert status["aborted"] and status["reason"] == "button_hold_timeout"
    await call("control_state", action="resume")
    print("PASS abandoned hold released and paused automatically")


async def takeover(call, pad):
    a = point(pad, 125, 128)
    b = point(pad, 400, 125)
    pad.events.clear()
    job = asyncio.create_task(
        call(
            "desktop_mouse",
            steps=[
                dict(action="down", **a),
                dict(action="move", **b, duration_ms=1350),
                dict(action="up"),
                dict(action="right_click", **b),
            ],
            restore_cursor=True,
        )
    )
    limit = perf_counter() + 3
    try:
        while sum(e[1] == "move" and bool(e[4] & 1) for e in pad.events) < 3:
            assert not job.done() and perf_counter() < limit
            await asyncio.sleep(0.004)
        dest = gui.ClientToScreen(pad.hwnd, (105, 240))
        win32api.SetCursorPos(dest)
        r = await job
        assert r.get("reason") == "human_intervention" and r["paused"] and not pressed(1), (
            r, sequence(pad.events), len(pad.events), win32api.GetCursorPos(), dest
        )
        assert win32api.GetCursorPos() == dest
        assert sequence(pad.events) == ["left+", "left-"]
        await call("desktop_mouse", steps=[dict(action="click", **a)], error="paused")
        await call("control_state", action="resume")
        print("PASS mouse takeover stopped later clicks, released the hold and cancelled restoration")
    finally:
        if not job.done():
            await job


if __name__ == "__main__":
    asyncio.run(main())
