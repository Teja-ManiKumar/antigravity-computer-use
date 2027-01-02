"""Observe native input and rendered responses through the public MCP interface."""

import asyncio
from flow import tools
from mouse_pad import MousePad, gui, wc, win32api, win_core
from screen_engine import ScreenEngine


class Pad(MousePad):
    mode = "normal"
    frame = 0
    alt = False
    highlight = None

    def _proc(self, hwnd, msg, wp, lp):
        if msg == wc.WM_PAINT:
            dc, ps = gui.BeginPaint(hwnd)
            try:
                gui.FillRect(dc, gui.GetClientRect(hwnd), gui.GetStockObject(wc.WHITE_BRUSH))
                offset = 76 * (self.frame % 2)
                gui.FillRect(
                    dc, (60 + offset, 78, 241 + offset, 200), gui.GetStockObject(wc.BLACK_BRUSH)
                )
                if self.highlight:
                    x, y = self.highlight
                    gui.FillRect(
                        dc, (x - 14, y - 14, x + 14, y + 14), gui.GetStockObject(wc.BLACK_BRUSH)
                    )
            finally:
                gui.EndPaint(hwnd, ps)
            return 0
        if msg in (wc.WM_MBUTTONDOWN, wc.WM_RBUTTONDOWN, wc.WM_LBUTTONDOWN):
            self.alt = bool(win32api.GetKeyState(wc.VK_MENU) & 0x8000)
        if msg in (wc.WM_MBUTTONUP, wc.WM_RBUTTONUP, wc.WM_LBUTTONUP, wc.WM_MOUSEWHEEL):
            if self.mode == "hover":
                self.highlight = (lp & 65535, (lp >> 16) & 65535)
                gui.InvalidateRect(hwnd, None, True)
            if self.mode == "normal":
                self.frame += 1
                gui.InvalidateRect(hwnd, None, True)
        return super()._proc(hwnd, msg, wp, lp)


def geometry(state, pad):
    tf = state["screenshot"]

    def point(x, y):
        return ScreenEngine.image_point(tf, *gui.ClientToScreen(pad.hwnd, (x, y)))

    a, b = point(12, 48)
    r, d = point(545, 250)
    x, y = point(280, 145)
    return dict(
        state_id=state["state_id"], screenshot_id=tf["id"], region=[a, b, r - a, d - b], x=x, y=y
    )


async def check_bindings(call, pad):
    # Assert received Win32 flags and Alt state, not the server's binding string.
    pad.highlight = None
    pad.mode = "normal"
    gui.InvalidateRect(pad.hwnd, None, True)
    await asyncio.sleep(0.10)
    state = await call(
        "get_window_state",
        hwnd=pad.hwnd,
        pointer_mode="system",
        activate=True,
        include_text=False,
        max_dim=490,
    )
    for profile, orbit, pan in [
        ("blender", ("middle", 16), ("middle", 20)),
        ("unreal", ("left", 1), ("middle", 16)),
        ("onshape", ("right", 2), ("middle", 16)),
        ("solidworks", ("middle", 16), ("middle", 24)),
        ("fusion360", ("middle", 20), ("middle", 16)),
        ("siemens_nx", ("middle", 16), ("middle", 20)),
        ("solid_edge", ("middle", 16), ("middle", 20)),
    ]:
        for action, (button, mask) in [
            ("orbit", orbit),
            ("pan", pan),
            ("zoom", ("right", 2) if profile == "unreal" else ("wheel", 0)),
        ]:
            pad.events.clear()
            pad.alt = False
            p = geometry(state, pad)
            args = (
                dict(ticks=-2)
                if button == "wheel"
                else dict(
                    x2=p["x"] + 72, y2=p["y"] + 24, path=[[p["x"] + 25, p["y"] - 18]], duration_ms=96
                )
            )
            state = await call(
                "viewport_action",
                **p,
                **args,
                profile=profile,
                action=action,
                restore_cursor=True,
                include_image=False,
            )
            assert state["ok"] and not state.get("_bytes") and state["result"]["cursor_restored"], state
            events = [e for e in pad.events if e[1] != "move"]
            if button == "wheel":
                assert [(e[1], e[5]) for e in events] == [("wheel", -240)], events
            else:
                assert [e[1] for e in events] == [button + "+", button + "-"], events
                assert events[0][4] == mask and pad.alt == (profile == "unreal"), (
                    profile,
                    action,
                    events,
                    pad.alt,
                )
                assert any(e[1] == "move" and e[4] == mask for e in pad.events)
            assert not any(win_core.user32.GetAsyncKeyState(k) & 32768 for k in (1, 2, 4, 16, 17, 18))
    print("PASS all 21 keymap actions delivered correct buttons, modifiers or wheel, status only")


async def check_safety(call, pad):
    async def observe(mode="system"):
        return await call(
            "get_window_state",
            hwnd=pad.hwnd,
            activate=True,
            pointer_mode=mode,
            include_text=False,
            view="focus",
        )

    fixed = dict(profile="solidworks", action="pan", x2=384, y2=200)
    state = await observe("independent")
    pad.events.clear()
    await call("viewport_action", **geometry(state, pad), **fixed, error="system")
    state = await observe()
    p = geometry(state, pad)
    await call("viewport_action", **dict(p, screenshot_id="old"), **fixed, error="screenshot")
    await call("viewport_action", **p, **fixed, path=[[2, 2]], error="region")
    await call("viewport_action", **p, profile="unreal", action="zoom", ticks=2, error="drag")
    # A narrow sibling between the endpoints must block the entire gesture before down.
    container = gui.CreateWindowEx(
        0, "BUTTON", "", wc.WS_CHILD | wc.WS_VISIBLE, 328, 102, 22, 136, pad.hwnd, 0, 0, None
    )
    try:
        await asyncio.sleep(0.1)
        p = geometry(await observe(), pad)
        await call("viewport_action", **p, **fixed, error="crosses controls")
        assert not [e for e in pad.events if e[1] != "move"]
    finally:
        gui.DestroyWindow(container)
    await asyncio.sleep(0.1)
    p = geometry(await observe(), pad)
    pad.frame += 1
    gui.InvalidateRect(pad.hwnd, None, True)
    await asyncio.sleep(0.15)
    await call("viewport_action", **p, **fixed, error="changed before input")
    assert not [e for e in pad.events if e[1] != "move"], pad.events
    print("PASS independent mode, stale ID, off-panel path, wheel mismatch and stale viewport blocked")
    state = await observe()
    job = asyncio.create_task(
        call("viewport_action", **geometry(state, pad), **fixed, duration_ms=1450, restore_cursor=True)
    )
    try:
        deadline = asyncio.get_running_loop().time() + 4
        while not any(e[1] == "move" and e[4] & 16 for e in pad.events):
            assert not job.done() and asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.006)
        dest = gui.ClientToScreen(pad.hwnd, (88, 215))
        win32api.SetCursorPos(dest)
        stopped = await job
        assert stopped.get("reason") == "human_intervention" and stopped["paused"], stopped
        assert win32api.GetCursorPos() == dest
        assert not any(win_core.user32.GetAsyncKeyState(k) & 32768 for k in (4, 17))
        await call("control_state", action="resume")
        print("PASS takeover releases Ctrl+middle and suppresses cursor restoration")
    finally:
        if not job.done():
            await job


async def main():
    async with tools() as call:
        with Pad() as pad:
            state = await call(
                "get_window_state",
                hwnd=pad.hwnd,
                pointer_mode="system",
                activate=True,
                include_text=False,
                max_dim=490,
            )
            p = geometry(state, pad)
            motion = dict(profile="blender", action="orbit", x2=p["x"] + 65, y2=p["y"] + 22)
            result = await call("viewport_action", **p, **motion)
            assert result["ok"] and result["viewport"]["changed"] and result["viewport"]["stable"], (
                result
            )
            assert result["_bytes"] and result["image_region"] == p["region"]
            assert [e[1] for e in pad.events if e[1] != "move"] == ["middle+", "middle-"]
            print("PASS one scoped middle drag and a fresh stable crop")
            pad.mode = "none"
            result = await call("viewport_action", **geometry(result, pad), **motion, timeout_ms=500)
            assert not result["ok"] and result["reason"] == "no_viewport_change", result
            assert pad.frame == 1
            print("PASS ignored gesture not reported as success")
            pad.mode = "hover"
            result = await call("viewport_action", **geometry(result, pad), **motion, timeout_ms=400)
            assert result.get("reason") == "no_viewport_change", result
            print("PASS isolated hover badge ignored")
            state = await call(
                "get_window_state",
                hwnd=pad.hwnd,
                pointer_mode="system",
                include_text=False,
                view="focus",
            )
            pad.mode = "normal"
            pad.events.clear()
            r = await call(
                "viewport_action", **geometry(state, pad), profile="blender", action="select"
            )
            assert r["ok"] and [e[1] for e in pad.events if e[1] != "move"] == ["left+", "left-"]
            print("PASS one selection press without replay")
            await check_bindings(call, pad)
            await check_safety(call, pad)


if __name__ == "__main__":
    asyncio.run(main())
