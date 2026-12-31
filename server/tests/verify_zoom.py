"""End-to-end WGC zoom, dense UI targets and negative desktop coordinates."""
import asyncio
from flow import tools
from fixture import Fixture, gui, wc
import win_core
from screen_engine import ScreenEngine


async def main():
    async with tools() as call:
        with Fixture() as f:
            await asyncio.sleep(.15)
            state = await call("get_window_state", hwnd=f.hwnd, grounding=True, include_screenshot=True,
                               max_dim=320, ocr=True)
            tf = state["screenshot"]
            assert state.get("targets") and tf["img_width"] == 320
            target = next(t for t in state["targets"] if t.get("role") == "CheckBox")
            assert any(t["source"] == "ocr" for t in state["targets"])
            left, top = target["x"] - 61, target["y"] - 19
            zoom = await call("zoom", state_id=state["state_id"], screenshot_id=tf["id"],
                              region=[left,top,126,38], grid=True)
            crop = zoom["screenshot"]
            assert crop["img_width"] == crop["src_width"] > 126 and crop["scale"] == 1
            assert all(0 <= t["x"] < crop["img_width"] and 0 <= t["y"] < crop["img_height"]
                       for t in zoom["targets"] + zoom["ocr"]["lines"])
            target = next(t for t in zoom["targets"] if t.get("role") == "CheckBox")
            x,y = ScreenEngine.project(crop, target["x"], target["y"])
            l,t,r,b = gui.GetWindowRect(f.check)
            assert abs(x - (l+r)//2) <= 1 and abs(y - (t+b)//2) <= 1
            await call("window_action",state_id=state["state_id"], action="move",error="stale")
            result = await call("window_action", state_id=zoom["state_id"], screenshot_id=crop["id"],
                                action="click", coord_space="normalized", x=target["x"]/(crop["img_width"]-1),
                                y=target["y"]/(crop["img_height"]-1))
            assert result["changes"]["pixels"] and gui.SendMessage(f.check,wc.BM_GETCHECK,0,0) == 1
            assert result["screenshot"]["src_width"] == crop["src_width"]
            print("PASS zoom, UIA and OCR grounding, normalized click, refreshed crop", crop["img_width"],crop["img_height"])
            d = await call("screenshot", view="scout",grid=True,show_cursor=False)
            assert max(d["screenshot"][a] for a in ("img_width","img_height")) <= 800
            old = d["screenshot"]["id"]
            await call("zoom",screenshot_id=old,region=[-1,0,12,12],error="outside")
            z = await call("zoom",screenshot_id=old,region=[10,20,100,60])
            assert z["screenshot"]["scale"] == 1 and z["screenshot"]["source"] == "desktop"
            await call("zoom",screenshot_id=old,region=[10,20,100,60],error="stale")
            for m in win_core.list_monitors():
                pic = await call("screenshot", monitor_index=m["index"], view="scout")
                assert pic["screenshot"]["origin_x"] == m["bounds"]["left"]
            print("PASS virtual desktop, grid, native zoom and live monitors",len(win_core.list_monitors()))
    tf = dict(origin_x=-1920,origin_y=-200,src_width=1920,src_height=1080,img_width=640,img_height=360)
    assert ScreenEngine.crop_box(tf,[10,10,30,20]) == (-1890,-170,90,60)
    assert ScreenEngine.project(tf,0,0) == (-1919,-199)
    print("PASS synthetic negative-origin secondary display")


if __name__ == "__main__":
    asyncio.run(main())
