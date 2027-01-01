"""Validate root-space targeting and observation delivery independently of the image encoder."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from flow import tools
from fixture import Fixture, gui, wc
from mouse_pad import MousePad


async def main():
    with TemporaryDirectory(prefix="cu-output-") as temp:
        folder = Path(temp)
        async with tools() as call:
            with Fixture() as f:
                await asyncio.sleep(.12)
                meta = await call("get_window_state",hwnd=f.hwnd,include_image=False,ocr=True,max_dim=320)
                assert "_bytes" not in meta and meta["screenshot"]["img_width"]==320 and meta.get("ocr")
                full = folder/"full.png"
                d = await call("get_window_state", hwnd=f.hwnd, activate=True, grounding=True, max_dim=320,
                               include_image=False,save_to=str(full),grid=True,grid_space="image")
                assert full.exists() and "_bytes" not in d
                with Image.open(full) as im:
                    assert im.size[0] == 320 and im.format == "PNG"
                assert d["screenshot"]["grid_space"] == "image"
                target = next(t for t in d["targets"] if t.get("role")=="CheckBox")
                x,y=target["x"],target["y"]
                region = [x-42,y-16,84,32]
                crop = folder/"crop.png"
                z = await call("zoom",state_id=d["state_id"],screenshot_id=d["screenshot"]["id"],
                               region=region, include_image=False,save_to=str(crop))
                tf = z["screenshot"]
                assert crop.exists() and "_bytes" not in z and tf["parent_bbox_in_root"]==region
                args=dict(state_id=z["state_id"],screenshot_id=tf["id"],action="click",coord_space="root")
                await call("window_action",**args,x=0,y=0,error="crop")
                await call("window_action",**args,x=x,y=y,save_to=str(full),error="exists")
                assert gui.SendMessage(f.check,wc.BM_GETCHECK,0,0)==0
                r = await call("window_action",**args,x=x,y=y,save_to=str(folder/"action.png"),include_image=False)
                assert "_bytes" not in r and (folder/"action.png").exists()
                assert gui.SendMessage(f.check,wc.BM_GETCHECK,0,0)==1
                assert r["pointer_image"] and r["result"]["pointer_image"]==r["pointer_image"]
                print("PASS no-overwrite PNG export, root coordinates, guarded crop bounds, image grid and pointer")
                d = await call("get_window_state",hwnd=f.hwnd,view="focus",grounding=True)
                eid = next(t["element_id"] for t in d["targets"] if t.get("role")=="CheckBox")
                panel = [10,20,176,60]
                r = await call("window_action",state_id=d["state_id"],element_id=eid,action="toggle",
                               observe_region=panel,save_to=str(folder/"panel.png"))
                assert r["image_region"]==panel and r["changes"]["changed_bbox"] and r["_bytes"]
                with Image.open(folder/"panel.png") as im:
                    assert im.size==(176,60)
                b = await call("window_batch",state_id=r["state_id"],steps=[dict(action="toggle",element_id=eid)],
                               changed_region_crop=True)
                assert b["ok"] and b["image_region"][2]<d["screenshot"]["img_width"]
                assert b["changes"]["changed_bbox"] and b["_bytes"]
                m = await call("window_action",state_id=b["state_id"], action="move",element_id=eid,include_image=False)
                assert m["image_omitted"] and "_bytes" not in m
                again = await call("window_action",state_id=m["state_id"],action="move",element_id=eid)
                assert again["_bytes"] and "unchanged_from" not in again["screenshot"]
                print("PASS hidden and partial PNGs are never assumed visible on a subsequent full response")
                shot = await call("screenshot", hwnd=f.hwnd, save_to=str(folder/"shot.png"),include_image=False)
                assert "_bytes" not in shot and (folder/"shot.png").exists()
                print("PASS separate observed panel, changed bounds, automatic crop and metadata-only screenshot")
            with MousePad() as pad:
                r = await call("capture_burst", hwnd=pad.hwnd, count=4, interval_ms=100, layout="grid", max_dim=320)
                assert r["count"]==4 and r["screenshot"]["img_width"]==640 and r["_bytes"]
                assert r["sample_ms"][-1] >= 295
                print("PASS four frames in one grid", r["sample_ms"])


if __name__ == "__main__":
    asyncio.run(main())
