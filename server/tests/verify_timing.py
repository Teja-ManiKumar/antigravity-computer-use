"""Check grouped button lifetimes, wheel sums and timed keyboard delivery."""
import asyncio
from time import monotonic
from flow import tools
from fixture import Fixture
from mouse_pad import MousePad, win_core


async def main():
    async with tools() as call:
        with MousePad(restore_cursor=False) as pad:
            d = await call("get_window_state",hwnd=pad.hwnd,include_text=False)
            args = dict(state_id=d["state_id"], screenshot_id=d["screenshot"]["id"])
            await call("window_batch", **args, steps=[dict(action="down",x=100,y=90)],error="paired")
            r = await call("window_batch", **args, steps=[
                dict(action="down",x=100,y=90,button="middle",duration_ms=105),
                dict(action="move",x=180,y=190),dict(action="up",x=255,y=90),
                dict(action="scroll",x=270,y=140,duration_ms=96,scroll_x=-63,scroll_y=245)])
            assert r["ok"],r["steps"]
            events = pad.events
            middle = [e for e in events if e[1].startswith("middle")]
            assert len(middle)==2 and middle[-1][0]-middle[0][0] >= 96
            assert any(e[1]=="move" and e[3] >= 145 and e[4]&16 for e in events)
            for name,total in (("wheel",-245),("horizontal",-63)):
                values = [e[5] for e in events if e[1]==name]
                assert len(values)>1 and sum(values)==total, values
            print("PASS down, move, up grouped with release, precise smooth wheel totals")
        with Fixture() as f:
            await asyncio.sleep(.15)
            d = await call("get_window_state",hwnd=f.hwnd,activate=True)
            start = monotonic()
            r = await call("window_batch",state_id=d["state_id"],steps=[
                dict(action="hold_key",keys=["shift"],duration_ms=90),
                dict(action="key_sequence",sequence=[["ctrl","a"],["backspace"],["a"],["b"]],interval_ms=35,
                     expect={"element_id":d["accessibility"]["focused_element"],"value_contains":"ab"})])
            assert r["ok"] and monotonic()-start > .18, r["steps"]
            assert not any(win_core.user32.GetAsyncKeyState(i)&0x8000 for i in (16,17))
            print("PASS held Shift released, four timed chords verified in focused edit")
            await call("window_batch",state_id=r["state_id"],steps=[
                dict(action="hotkey",keys=["c"]),
                dict(action="key_sequence",sequence=[["x"],["ctrl","control"]])],error="unique")
            r = await call("window_action",state_id=r["state_id"],action="key_sequence",
                           sequence=[["a"],["b"]]*16,interval_ms=5)
            assert r["result"]["chords"] == 32 and "ab"*17 in str(r["accessibility"])
            print("PASS 32 consecutive chords and duplicate-key rejection before any batch input")
        shell = await call("list_windows",shell=True)
        if win_core.user32.FindWindowW("Shell_TrayWnd",None):
            assert any(w["shell_role"] == "taskbar" for w in shell["windows"])
        assert all(w["shell_role"] in ("taskbar","tray","start","desktop") for w in shell["windows"])
        print("PASS read-only shell discovery", sorted({w["shell_role"] for w in shell["windows"]}))


if __name__ == "__main__":
    asyncio.run(main())
