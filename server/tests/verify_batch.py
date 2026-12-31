"""Real controls through MCP. Check ordering, postconditions and fail-closed batches."""
import asyncio
import re
from flow import tools
from fixture import Fixture, gui, wc
from mouse_pad import MousePad


async def main():
    async with tools() as call:
        with Fixture() as f:
            await asyncio.sleep(.16)
            state = await call("get_window_state", hwnd=f.hwnd, activate=True, goal="edit")
            eid = re.search(r"#(\w+) CheckBox", state["accessibility"]["tree"])[1]
            toggle = dict(action="toggle",element_id=eid)
            result = await call("window_batch",state_id=state["state_id"], steps=[
                dict(**toggle,expect={"element_id":eid,"value_contains":"toggle=1"}),
                dict(**toggle,expect={"element_id":eid,"value_contains":"toggle=0"}),toggle])
            assert result["ok"] and len(result["steps"])==3 and not result.get("_bytes")
            assert "toggle=1" in str(result["accessibility"])
            await call("window_action", state_id=state["state_id"],action="toggle",element_id=eid,error="stale")
            verified = await call("verify_window", state_id=result["state_id"],
                                  expect={"element_id":eid,"value_contains":"toggle=1"})
            assert verified["matched"]
            bad = await call("window_batch",state_id=verified["state_id"],steps=[
                dict(**toggle,expect={"text":"never here"}),toggle])
            assert not bad["ok"] and len(bad["steps"]) == 1 and bad["steps"][0]["dispatched"]
            assert not gui.SendMessage(f.check,wc.BM_GETCHECK,0,0)
            meta = await call("session_info")
            assert meta["goal"]=="edit" and meta["state_id"] == bad["state_id"] and f.title not in str(meta)
            await call("window_batch",state_id=bad["state_id"],steps=[toggle,dict(action="bad")],error="unsupported")
            assert not gui.SendMessage(f.check,wc.BM_GETCHECK,0,0)
            print("PASS order, final diff, verification, stop-on-failure, memory and preflight")
            snap = await call("get_window_state", hwnd=f.hwnd,include_screenshot=True)
            change = dict(action="toggle",element_id=re.search(r"#(\w+) CheckBox",snap["accessibility"]["tree"])[1])
            await call("window_batch",state_id=snap["state_id"],screenshot_id=snap["screenshot"]["id"],
                       steps=[change,dict(action="click",x=9000,y=100)],error="outside")
            assert not gui.SendMessage(f.check,wc.BM_GETCHECK,0,0)
            a = await call("window_batch",state_id=snap["state_id"],steps=[
                dict(action="toggle",element_id=re.search(r"#(\w+) CheckBox",snap["accessibility"]["tree"])[1]),
                dict(action="verify",expect={"text":"toggle=1"})])
            assert a["ok"] and a.get("_bytes") and "unchanged_from" not in a["screenshot"]
            print("PASS final image delivered even when last refresh was compact")
            fail = await call("window_batch",state_id=a["state_id"],screenshot_id=a["screenshot"]["id"],
                              steps=[change,dict(action="click",x=50,y=160)])
            assert not fail["ok"] and "Image changed" in fail["steps"][1]["reason"]
            assert not gui.SendMessage(f.check,wc.BM_GETCHECK,0,0)
            print("PASS changed image stops stale coordinate input")
        with MousePad(restore_cursor=False) as pad:
            d = await call("get_window_state", hwnd=pad.hwnd,include_text=False)
            pad.system_points.clear()
            pad.events.clear()
            r = await call("window_batch",state_id=d["state_id"],screenshot_id=d["screenshot"]["id"],
                           steps=[dict(action="click",x=80,y=142),dict(action="right_click",x=250,y=176),
                                  dict(action="draw",strokes=[[[115,120],[175,130]]])])
            assert r["ok"] and [e[1] for e in pad.events if e[1]!="move"] == [
                "left+","left-","right+","right-","left+","left-"], r.get("steps")
            assert not r.get("_bytes")
            points = [gui.ClientToScreen(pad.hwnd,e[2:4]) for e in pad.events]
            assert all(a != b for a,b in zip(points,pad.system_points))
            print("PASS independent batch with ink, zero repeated image bytes, events distinct from system pointer")
            await call("control_state",action="pause")
            await call("window_batch",state_id=r["state_id"],steps=[dict(action="click",x=1,y=2)],error="paused")
            mem = await call("session_info")
            assert not mem["state_id"] and not mem["recent"] and not mem["goal"]
            print("PASS pause clears memory and stops input")


if __name__ == "__main__":
    asyncio.run(main())
