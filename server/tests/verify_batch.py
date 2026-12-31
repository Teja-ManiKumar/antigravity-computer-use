"""Real controls through MCP. Check ordering, postconditions and fail-closed batches."""
import asyncio
import re
from flow import tools
from fixture import Fixture, gui, wc
from mouse_pad import MousePad,win32api


class ChangedPad(MousePad):
    change = "move"

    def _proc(self, hwnd, msg, wp, lp):
        if msg == wc.WM_LBUTTONUP:
            if self.change == "move":
                gui.SetWindowPos(hwnd,0,250,192,0,0,wc.SWP_NOSIZE|wc.SWP_NOZORDER)
            else:
                self.popup = gui.CreateWindowEx(0,gui.GetClassName(hwnd),"AGY private popup",
                        wc.WS_OVERLAPPEDWINDOW|wc.WS_VISIBLE,302,222,255,136,
                        hwnd,0,win32api.GetModuleHandle(None),None)
                gui.SetForegroundWindow(self.popup)
        return super()._proc(hwnd,msg,wp,lp)


async def recovery(call):
    with Fixture(panels=True) as f:
        await asyncio.sleep(.14)
        first = await call("get_window_state",hwnd=f.hwnd,activate=True,view="focus",goal="model")
        tf = first["screenshot"]
        x,y = gui.ClientToScreen(f.hwnd,(270,108))
        region = [x-tf["origin_x"],y-tf["origin_y"],105,32]
        good = await call("verify_window",state_id=first["state_id"],expect={"region":region,"text":"Radius 10"})
        assert good["matched"]
        bad = await call("verify_window",state_id=good["state_id"],expect={"region":region,"text":"Radius 20"})
        assert not bad["matched"]
        edit = first["accessibility"]["focused_element"]
        exact = await call("verify_window",state_id=bad["state_id"],expect={"element_id":edit,"value_equals":"Sample"})
        assert exact["matched"]
        wrong = await call("verify_window",state_id=exact["state_id"],expect={"element_id":edit,"value_equals":"Sam"})
        assert not wrong["matched"]
        meta = await call("session_info")
        assert meta["main_hwnd"]==f.hwnd and meta["goal"]=="model" and "Sample" not in str(meta)
        assert meta["successful_state_ids"][:3] == [exact["state_id"],good["state_id"],first["state_id"]]
        assert len(meta["successful_state_ids"]) <= 4 and bad["state_id"] not in meta["successful_state_ids"]
        print("PASS duplicate panel labels, exact value and successful caller-visible state history")
        # Both ends are on the parent, but the interpolated path crosses the child edit.
        cx,cy = gui.ClientToScreen(f.hwnd,(0,0))
        ox,oy = cx-tf["origin_x"],cy-tf["origin_y"]
        await call("window_action",state_id=wrong["state_id"],screenshot_id=wrong["screenshot"]["id"],
                   action="drag",x=ox+10,y=oy+64,x2=ox+470,y2=oy+64,error="crossed")
        print("PASS crossing a child control blocks intermediate motion")
        focused = await call("get_window_state",hwnd=f.hwnd,activate=True)
        f.request_custom.set()
        assert f.custom_ready.wait(2)
        result = await call("window_batch",state_id=focused["state_id"],steps=[
            dict(action="verify",expect={"text":"Sample"}),dict(action="hotkey",keys=["a"])])
        assert not result["ok"] and result["reason"]=="focus_changed" and len(result["steps"])==1
        assert not f.custom_text and not (await call("session_info"))["state_id"]
        state = await call("get_window_state",hwnd=f.hwnd)
        f.switch.set()
        assert f.covered.wait(3)
        await asyncio.sleep(.12)
        lost = await call("verify_window",state_id=state["state_id"],expect={"text":"Sample"})
        assert not lost["matched"] and lost["reason"]=="foreground_changed" and "state_id" not in lost
        print("PASS focus drift stops queued key and foreground loss invalidates verification")
    for event,reason in [("move","moved_or_resized"),("owned","modal_or_disabled")]:
        with ChangedPad(restore_cursor=False) as pad:
            pad.change = event
            d = await call("get_window_state",hwnd=pad.hwnd,activate=True,include_text=False)
            r = await call("window_batch",state_id=d["state_id"],screenshot_id=d["screenshot"]["id"],
                           steps=[dict(action="click",x=135,y=165)])
            assert not r["ok"] and r["reason"]==reason and "state_id" not in r, r.get("reason")
            assert r["steps"][0]["dispatched"] and [e[1] for e in pad.events].count("left+") == 1
            if event=="owned":
                assert r["dialog_hwnd"] == pad.popup
        assert not gui.IsWindow(pad.hwnd) and (event!="owned" or not gui.IsWindow(pad.popup))
        print("PASS last-step recovery",reason,"with no second dispatch")



async def main():
    async with tools() as call:
        await recovery(call)
        with Fixture() as f:
            await asyncio.sleep(.16)
            state = await call("get_window_state", hwnd=f.hwnd, activate=True, goal="edit")
            eid = re.search(r"#(\w+) CheckBox", state["accessibility"]["tree"])[1]
            toggle = dict(action="toggle",element_id=eid)
            result = await call("window_batch",state_id=state["state_id"], steps=[
                dict(**toggle,expect={"element_id":eid,"value_contains":"toggle=1"}),
                dict(**toggle,expect={"element_id":eid,"value_contains":"toggle=0"}),toggle])
            assert result["ok"] and len(result["steps"])==3 and not result.get("_bytes"), (result.get("reason"), result["steps"])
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
            # Simulate an application updating the property after the first refresh.
            delayed = asyncio.get_running_loop().call_later(.34,gui.SendMessage,f.check,wc.BM_SETCHECK,1,0)
            try:
                waited = await call("window_batch",state_id=bad["state_id"],recheck_ms=1400,steps=[
                    dict(action="verify",expect={"element_id":eid,"value_equals":"toggle=1"})])
                assert waited["ok"] and waited["steps"][0]["rechecks"] >= 1
                assert "dispatched" not in waited["steps"][0]
            finally:
                delayed.cancel()
                gui.SendMessage(f.check,wc.BM_SETCHECK,0,0)
            print("PASS delayed property check with observation-only rechecks")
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
            assert not mem["successful_state_ids"] and not mem["main_hwnd"]
            print("PASS pause clears memory and stops input")


if __name__ == "__main__":
    asyncio.run(main())
