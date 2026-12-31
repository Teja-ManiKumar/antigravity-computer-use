"""Observe real events in a private, owner-drawn ribbon and viewport."""
import asyncio
import math

from flow import tools
from mouse_pad import gui, wc, win32api
from verify_ink import Canvas
from screen_engine import ScreenEngine


class Viewport(Canvas):
    def __init__(self):
        super().__init__()
        self.restore_cursor = False

    def _proc(self, hwnd, msg, wp, lp):
        if msg != wc.WM_PAINT:
            return super()._proc(hwnd,msg,wp,lp)
        dc,ps = gui.BeginPaint(hwnd)
        try:
            gui.FillRect(dc, gui.GetClientRect(hwnd), gui.GetStockObject(wc.WHITE_BRUSH))
            for index in range(24):
                x = 8 + 24*index
                gui.Rectangle(dc,x,8,x+22,33)
                gui.DrawText(dc,str(index),-1,(x,8,x+22,33),wc.DT_CENTER|wc.DT_VCENTER|wc.DT_SINGLELINE)
            for line in self.strokes:
                if len(line)>1:
                    gui.Polyline(dc,line)
        finally:
            gui.EndPaint(hwnd,ps)
        return 0


def ids(d):
    return dict(state_id=d["state_id"],screenshot_id=d["screenshot"]["id"])


async def main():
    async with tools() as call:
        with Viewport() as pad:
            pad.cursors.clear()
            original = win32api.GetCursorPos()
            d = await call("get_window_state",hwnd=pad.hwnd,include_text=False,
                           grounding=True,view="scout",max_dim=320)
            tf = d["screenshot"]
            hints = [p for p in d["targets"] if p["source"]=="visual"]
            assert 1 <= len(hints) <= 6
            for hint in hints:
                ScreenEngine.crop_box(tf,hint["region"])
            def image_point(tf,x,y):
                return ScreenEngine.image_point(tf,*gui.ClientToScreen(pad.hwnd,(x,y)))
            x,y = image_point(tf,19+17*24,20)
            z = await call("zoom",**ids(d),region=[x-25,y-14,50,28])
            a,b = image_point(z["screenshot"],19+17*24,20)
            pad.events.clear()
            click = await call("window_action",**ids(z),action="click",x=a,y=b)
            assert click["result"]["delivery"]=="window_messages"
            assert [e[2:4] for e in pad.events if e[1]=="left+"] == [(427,20)]
            print("PASS 24-cell owner-drawn ribbon, visual hints",len(hints),"native client click at (427,20)")
            d = await call("get_window_state",hwnd=pad.hwnd,include_text=False,view="focus")
            tf = d["screenshot"]
            pad.events.clear()
            start,via,end = [(42,108),(280,237),(530,116)]
            x,y = image_point(tf,*start)
            u,v = image_point(tf,*end)
            d = await call("window_action",**ids(d),action="drag",button="middle",modifiers=["shift"],
                           x=x,y=y,path=[image_point(tf,*via)],x2=u,y2=v,hold_before_ms=90,duration_ms=170)
            drag = [e for e in pad.events if e[1].startswith("middle") or e[4]&16]
            assert drag[0][1:4] == ("middle+",*start) and drag[-1][1:4] == ("middle-",*end)
            dwell,elapsed = drag[1][0]-drag[0][0],drag[-1][0]-drag[0][0]
            assert dwell >= 85 and elapsed >= 250, (dwell,elapsed)
            assert all(e[4]&20 == 20 for e in drag[:-1]) and not drag[-1][4]&16
            points = [e[2:4] for e in drag]
            assert via in points and max(math.dist(a,b) for a,b in zip(points,points[1:])) <= 5.5
            assert not d.get("_bytes")
            print("PASS Shift+middle pan with pre-hold, vertex, release and",len(points)-2,"held moves")
            lines = [[(61,119),(117,75),(179,108)],[(207,193),(262,227),(333,116)]]
            paths = [[image_point(tf,*p) for p in line] for line in lines]
            x,y = image_point(tf,45,59)
            region = [x,y,152,94]
            r = await call("window_batch",**ids(d),steps=[
                dict(action="draw",strokes=paths,duration_ms=70,expect={"region":region,"pixels":"changed"}),
                dict(action="verify",expect={"region":region,"pixels":"stable"})],recheck_ms=800)
            assert r["ok"] and r["_bytes"] and r["steps"][1]["rechecks"] >= 1, r.get("steps")
            unchanged = await call("verify_window",state_id=r["state_id"],expect={"region":region,"pixels":"unchanged"})
            assert unchanged["matched"] and not unchanged.get("_bytes")
            assert r["changes"]["pixels"] and not pad.down
            for expected,received in zip(lines,pad.strokes[-2:],strict=True):
                assert all(p in received for p in expected)
            assert win32api.GetCursorPos() == original and pad.cursors == {original}, (len(pad.cursors),win32api.GetCursorPos()==original)
            print("PASS exact multi-stroke vertices, balanced buttons, stationary system cursor")


if __name__ == "__main__":
    asyncio.run(main())
