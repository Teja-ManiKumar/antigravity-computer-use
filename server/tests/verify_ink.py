"""Draw on a disposable Win32 canvas through the installed MCP server. No saved images."""
import asyncio
import base64
from io import BytesIO
import json
import math
import sys
import uuid
from pathlib import Path
import win32event
from tempfile import TemporaryDirectory
from time import perf_counter

from mouse_pad import MousePad, ROOT, EVENTS, wc, gui, win32api
from fixture import Fixture
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image


class Canvas(MousePad):
    def __init__(self):
        super().__init__()
        self.strokes = []
        self.cursors = set()
        self.down = False

    def _proc(self, hwnd, msg, wp, lp):
        if msg in EVENTS:
            self.cursors.add(win32api.GetCursorPos())
            super()._proc(hwnd, msg, wp, lp)
            point = self.events[-1][2:4]
            if msg == wc.WM_LBUTTONDOWN:
                self.down = True
                self.strokes.append([point])
            if self.down and msg in (wc.WM_MOUSEMOVE, wc.WM_LBUTTONUP):
                self.strokes[-1].append(point)
                if msg == wc.WM_LBUTTONUP:
                    self.down = False
                    gui.InvalidateRect(hwnd, None, False)
                    gui.UpdateWindow(hwnd)
            return 0
        if msg == wc.WM_PAINT:
            dc, ps = gui.BeginPaint(hwnd)
            pen = gui.CreatePen(wc.PS_SOLID, 4, 0xBB6415)
            old = gui.SelectObject(dc, pen)
            try:
                gui.FillRect(dc, gui.GetClientRect(hwnd), gui.GetStockObject(wc.WHITE_BRUSH))
                for line in self.strokes:
                    if len(line) > 1:
                        gui.Polyline(dc, line)
            finally:
                gui.SelectObject(dc, old)
                gui.DeleteObject(pen)
                gui.EndPaint(hwnd, ps)
            return 0
        return super()._proc(hwnd, msg, wp, lp)


def sailboat():
    paths = [
        [[127,203],[439,203],[391,246],[181,246],[127,203]],
        [[280,201],[280,48],[303,61],[280,70]],
        [[265,76],[160,187],[265,187],[265,76]],
        [[296,86],[404,187],[296,187],[296,86]],
        [[452+round(28*math.cos(t*math.pi/20)),73+round(28*math.sin(t*math.pi/20))] for t in range(41)],
    ]
    for i in range(8):
        a = i*math.pi/4
        paths.append([[452+round(r*math.cos(a)), 73+round(r*math.sin(a))] for r in [40,53]])
    for i in range(3):
        paths.append([[60+i*166+t, 270+round(6*math.sin(t*math.pi/35))] for t in range(0,141,5)])
    return paths


async def run(client):
    async def call(name, error=None, **args):
        r = await client.call_tool(name, args)
        if error:
            assert r.isError and error in r.content[0].text, str(r.content[0])[:500]
            return
        assert not r.isError, str(r.content[0])[:500]
        d = json.loads(r.content[0].text)
        assert "refresh_error" not in d and "capture_error" not in d, d
        return d, r.content[1].data if len(r.content) > 1 else None

    async def state(canvas, **kw):
        d, _ = await call("get_window_state", hwnd=canvas.hwnd, include_text=False,
                          pointer_mode="independent", **kw)
        assert d["pointer_mode"] == "independent"
        return d

    async def act(d, action, **kw):
        return await call("window_action", action=action, state_id=d["state_id"],
                          screenshot_id=d["screenshot"]["id"], **kw)

    # Start a separate, time-limited app through the actual MCP launcher.
    title = "AGY Ink Test " + uuid.uuid4().hex
    reply, _ = await call("launch_app", command=str(Path(sys.executable).with_name("pythonw.exe")),
                          args=["-B", str(Path(__file__).resolve()), "--canvas", title],
                          wait_for_title=title, timeout_s=8)
    child = win32api.OpenProcess(wc.SYNCHRONIZE, False, reply["pid"])
    window = reply["window"]
    try:
        assert window and window["title"] == title
        handle = window["hwnd"]
        d, _ = await call("get_window_state", hwnd=handle, include_text=False, activate=True,
                          pointer_mode="system")
        d, img = await act(d, "draw", strokes=[[[70,110],[180,210],[240,120]],[[260,210],[350,90]]],
                           duration_ms=100)
        assert img and d["changes"]["pixels"] and d["result"]["strokes"] == 2
        pic = Image.open(BytesIO(base64.b64decode(img))).convert("RGB")
        for cx,cy in [(70,110),(180,210),(240,120),(260,210),(350,90)]:
            r,g,b = pic.getpixel((cx,cy))
            assert b > r + 80, (cx,cy,r,g,b)
        print("PASS launch and system draw, five vertices across two strokes")
    finally:
        if window and gui.IsWindow(window["hwnd"]) and gui.GetWindowText(window["hwnd"]) == title:
            await call("manage_window", action="close", hwnd=window["hwnd"])
        assert win32event.WaitForSingleObject(child, 4000) == win32event.WAIT_OBJECT_0
        child.Close()
    with Canvas() as pad:
        d, _ = await call("get_window_state", hwnd=pad.hwnd, include_text=False, ocr=True)
        assert d["pointer_mode"] == "independent"
        original = win32api.GetCursorPos()
        pad.cursors.clear()
        d, img = await act(d, "move", x=150, y=141, compact_images=False)
        assert img and d.get("ocr_reused") and "ocr" in d
        assert d["pointer_screen"] == d["result"]["cursor"] != list(original)
        d, _ = await act(d,"move",x=330,y=130,duration_ms=90)
        assert d["pointer_screen"] == d["result"]["cursor"] and len(pad.events) > 5
        d, img = await act(d, "scroll", x=160, y=140, scroll_y=240, scroll_x=-120, compact_images=True)
        assert not img and d["ocr_reused"] and "ocr" not in d
        assert [(e[1], e[5]) for e in pad.events if e[1] in ("wheel","horizontal")] == [
            ("horizontal",-120), ("wheel",-240)]
        print("PASS full and compact OCR reuse, wheel axes")
        await act(d, "draw", strokes=[[[80,80],[90,90]], [[100,105],[100,5]]], error="client")
        assert not pad.strokes
        d = await state(pad)
        shot = d["screenshot"]
        x, y = gui.ClientToScreen(pad.hwnd,(0,0))
        x -= shot["origin_x"]
        y -= shot["origin_y"]
        paths = [[[a+x,b+y] for a,b in path] for path in sailboat()]
        pad.events.clear()
        t = perf_counter()
        d, img = await act(d, "draw", strokes=paths)
        elapsed = round(1000*(perf_counter()-t))
        assert d["changes"]["pixels"] and img
        assert pad.cursors == {original} and original == win32api.GetCursorPos(), pad.cursors
        assert not pad.down and len(pad.strokes) == len(paths)
        for expected, line in zip(sailboat(), pad.strokes):
            assert line[0] == tuple(expected[0]) and line[-1] == tuple(expected[-1])
            assert max(math.dist(a,b) for a,b in zip(line,line[1:])) <= 6
        pic = Image.open(BytesIO(base64.b64decode(img))).convert("RGB")
        rgb = pic.tobytes()
        ink = sum(1 for r,b in zip(rgb[::3],rgb[2::3]) if b > r + 80)
        assert ink > 5500, ink
        print("PASS", len(paths), "strokes", len(pad.events), "events, blue pixels", ink,
              "one draw roundtrip_ms", elapsed, "system cursor stayed fixed")
        if "--show" in sys.argv:
            print("IMAGE",img)
        with Fixture() as cover:
            assert gui.GetForegroundWindow() != pad.hwnd
            fg = gui.GetForegroundWindow()
            d = await state(pad)
            d, _ = await act(d, "drag", x=60, y=140, x2=90, y2=110, path=[[80,144]], duration_ms=100)
            assert len(pad.strokes)==len(paths)+1 and not pad.down
            assert gui.GetForegroundWindow()==fg and pad.cursors == {original}
            d, _ = await act(d, "double_click", x=150, y=90, button="right", modifiers=["ctrl"])
            assert [e[1] for e in pad.events[-4:]] == ["right+","right-"]*2
            assert all(e[4]&8 for e in pad.events[-4:])
            print("PASS covered drag, double right-click, Ctrl, foreground unchanged")
            d, _ = await call("get_window_state", hwnd=cover.hwnd, pointer_mode="independent")
            row = next(r for r in d["accessibility"]["tree"].splitlines() if "Test checkbox" in r)
            eid = row.split("#")[1].split()[0]
            assert not gui.SendMessage(cover.check, wc.BM_GETCHECK,0,0)
            d, _ = await call("window_action", action="click", element_id=eid, state_id=d["state_id"])
            assert gui.SendMessage(cover.check, wc.BM_GETCHECK,0,0)==1 and original==win32api.GetCursorPos()
            print("PASS native child checkbox by accessibility ID")


async def main():
    config = json.loads((ROOT.parent / "mcp_config.json").read_text("utf8"))["mcpServers"]["computer-use-win"]
    with TemporaryDirectory(prefix="cu-ink-") as temp:
        spec = StdioServerParameters(**{**config, "env":{**config["env"], "LOCALAPPDATA":temp}})
        async with stdio_client(spec) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                await run(client)


if __name__ == "__main__":
    if "--canvas" in sys.argv:
        surface = Canvas()
        surface.title = sys.argv[-1]
        with surface:
            surface.stop.wait(15)
    else:
        asyncio.run(main())
