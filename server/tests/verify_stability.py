"""MCP preflight, timing, restoration, hover and fast shortcut checks."""
import asyncio
from time import perf_counter
from flow import tools
from fixture import Fixture
from mouse_pad import MousePad, gui, wc, win32api
from screen_engine import ScreenEngine


class HighlightPad(MousePad):
    shade = 255
    label = "Stable menu"
    def _proc(self, hwnd, msg, wp, lp):
        if msg == wc.WM_PAINT:
            dc, ps = gui.BeginPaint(hwnd)
            try:
                brush = gui.CreateSolidBrush(self.shade * 0x010101)
                gui.FillRect(dc, (0,0,600,300), brush)
                gui.DeleteObject(brush)
                gui.SetBkMode(dc, wc.TRANSPARENT)
                gui.DrawText(dc, self.label, -1, (100,100,300,160), wc.DT_LEFT)
            finally:
                gui.EndPaint(hwnd, ps)
            return 0
        return super()._proc(hwnd,msg,wp,lp)


async def main():
    async with tools() as call:
        with Fixture() as f:
            await asyncio.sleep(.15)
            d = await call("get_window_state", hwnd=f.hwnd, activate=True, ttl_s=300)
            edit = d["accessibility"]["focused_element"]
            assert edit and d["expires_in_s"] == 300
            args = dict(state_id=d["state_id"], action="set_value", element_id=edit)
            await call("window_action", **args, error="text")
            await call("window_action", **args, value="A", text="B", error="value")
            d = await call("window_action", **args, value="verified")
            assert gui.GetWindowText(f.edit) == "verified"
            await call("window_action", **args, value="stale", error="stale")
            print("PASS invalid arguments preserve the 300s state, value alias consumes it once")
            d = await call("get_window_state", hwnd=f.hwnd, include_text=False)
            args = dict(state_id=d["state_id"], action="hotkey", input_kind="shortcut")
            await call("window_action", **args, keys=["a"], error="shortcut")
            r = await call("window_action", **args, keys=["f2"])
            assert r["result"]["via"] == "shortcut" and "accessibility" not in r
            print("PASS shortcut without a tree, rejected plain character")
        with HighlightPad() as pad:
            d = await call("get_window_state", hwnd=pad.hwnd, activate=True, include_text=False, view="focus")
            tf = d["screenshot"]
            x,y = ScreenEngine.image_point(tf, *gui.ClientToScreen(pad.hwnd,(128,108)))
            args = dict(state_id=d["state_id"], action="click", screenshot_id=tf["id"], x=x, y=y)
            await call("window_action", **args, restore_cursor=True, error="system")
            pad.shade = 229
            gui.InvalidateRect(pad.hwnd, None, True)
            await asyncio.sleep(.12)
            start = perf_counter()
            r = await call("window_action", **args, settle_ms=1100, wait_stable_ms=600, ignore_hover_change=True)
            elapsed = (perf_counter()-start)*1000
            up = next(e[0] for e in pad.events if e[1]=="left-")
            assert r["settle_elapsed_ms"]>=1100 and elapsed>=1100 and perf_counter()*1000-up>=1100
            assert r["stable"] and r["stability_samples"]>=2
            print("PASS measured post-dispatch settle",r["settle_elapsed_ms"],"ms, stable highlighted label")
            pad.label = "Delete item"
            gui.InvalidateRect(pad.hwnd,None,True)
            await asyncio.sleep(.14)
            await call("window_action", state_id=r["state_id"], screenshot_id=r["screenshot"]["id"],
                       x=x,y=y,action="click",ignore_hover_change=True,error="changed")
            assert len([e for e in pad.events if e[1]=="left+"])==1
            d = await call("get_window_state",hwnd=pad.hwnd,activate=True,include_text=False,pointer_mode="system")
            original = win32api.GetCursorPos()
            r = await call("window_action", state_id=d["state_id"],screenshot_id=d["screenshot"]["id"],
                           action="click",x=x,y=y,restore_cursor=True)
            assert r["result"]["cursor_restored"] and win32api.GetCursorPos()==original
            print("PASS changed label blocked and opt-in system restoration")
            d = await call("get_window_state",hwnd=pad.hwnd,include_text=False)
            args = dict(state_id=d["state_id"],screenshot_id=d["screenshot"]["id"])
            async def animate():
                for i in range(48):
                    pad.shade = 80+i*3
                    gui.InvalidateRect(pad.hwnd,None,True)
                    await asyncio.sleep(.021)
            animation = asyncio.create_task(animate())
            try:
                b = await call("window_batch",**args,steps=[
                    dict(action="move",x=x,y=y,wait_stable_ms=260), dict(action="click",x=x,y=y)])
                assert not b["ok"] and b["reason"]=="stability_timeout" and len(b["steps"])==1
                print("PASS animation timeout stopped the batch before the next click")
            finally:
                await animation


if __name__ == "__main__":
    asyncio.run(main())
