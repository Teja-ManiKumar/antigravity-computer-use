"""End-to-end WGC zoom, dense UI targets and negative desktop coordinates."""
import asyncio
from unittest.mock import patch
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
            eid = target["element_id"]
            left, top = target["x"] - 61, target["y"] - 19
            zoom = await call("zoom", state_id=state["state_id"], screenshot_id=tf["id"],
                              region=[left,top,126,38], grid=True)
            crop = zoom["screenshot"]
            assert crop["img_width"] == crop["src_width"] > 126 and crop["scale"] == 1
            assert all(0 <= t["x"] < crop["img_width"] and 0 <= t["y"] < crop["img_height"]
                       for t in zoom["targets"] + zoom["ocr"]["lines"])
            target = next(t for t in zoom["targets"] if t.get("role") == "CheckBox")
            assert target["element_id"] == eid
            assert crop["root"]["state_id"] == state["state_id"]
            assert crop["client_origin_screen"] == list(gui.ClientToScreen(f.hwnd,(0,0)))
            assert not any("Sample" in row["text"] for row in zoom["ocr"]["lines"])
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
            fresh = await call("zoom", state_id=result["state_id"], screenshot_id=result["screenshot"]["id"],
                               space="root", region=[left,top,126,38])
            back = fresh["screenshot"]
            assert back["root"]["id"] == tf["id"] and back["root"]["state_id"] == state["state_id"]
            assert back["origin_x"] == crop["origin_x"] and fresh["_bytes"]
            nested = await call("zoom",state_id=fresh["state_id"],screenshot_id=back["id"],region=[3,4,33,21])
            assert nested["screenshot"]["origin_y"] == crop["origin_y"]+4
            assert nested["screenshot"]["root"] == crop["root"]
            outside = await call("verify_window",state_id=nested["state_id"],
                                 expect={"text":"Sample"})
            assert not outside["matched"]
            scout = await call("get_window_state",hwnd=f.hwnd,view="scout",include_text=False,ocr=True)
            assert any("capture test" in l["text"].lower() for l in scout["ocr"]["lines"])
            panel = await call("zoom",state_id=scout["state_id"],screenshot_id=scout["screenshot"]["id"],
                               region=[0,120,300,90])
            outside = await call("verify_window",state_id=panel["state_id"],expect={"text":"capture test"})
            assert not outside["matched"]
            print("PASS preserved IDs, root recrop, nested offsets and out-of-crop UIA/OCR rejection")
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
    tf.update(src_width=2561,src_height=1439,img_width=799,img_height=449)
    for x in range(799):
        for y in (0,1,217,448):
            p = ScreenEngine.project(tf,x,y)
            assert ScreenEngine.image_point(tf,*p)==(x,y)
            l,t,w,h = ScreenEngine.crop_box(tf,[x,y,1,1])
            assert l <= p[0] < l+w and t <= p[1] < t+h
    monitors = [dict(device="left",dpi=144,bounds=dict(left=-2560,top=-200,width=2560,height=1440)),
                dict(device="main",dpi=96,bounds=dict(left=0,top=0,width=1920,height=1080))]
    with patch("screen_engine.list_monitors",return_value=monitors):
        key = ScreenEngine.layout_key()
        monitors[0]["dpi"] = 120
        assert ScreenEngine.layout_key()!=key
        try:
            ScreenEngine.check_layout({"layout":key})
            raise AssertionError("Accepted a DPI-only change")
        except ValueError as exc:
            assert "layout" in str(exc)
    print("PASS 3196 mixed-scale round trips across screen zero and simulated DPI-only change")


if __name__ == "__main__":
    asyncio.run(main())
