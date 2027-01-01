"""Exercise shared-cursor takeover through a real stdio server and a private pad."""
import asyncio
import sys
from time import perf_counter

from flow import tools
from fixture import Fixture
from mouse_pad import MousePad, gui, win32api, win_core
from screen_engine import ScreenEngine


def down(vk):
    return bool(win_core.user32.GetAsyncKeyState(vk) & 0x8000)


async def main(manual):
    async with tools() as call:
        with MousePad(restore_cursor=not manual) as pad:
            async def observe(mode="system"):
                args = {} if mode is None else {"pointer_mode":mode}
                return await call("get_window_state", hwnd=pad.hwnd, activate=True,
                                  include_text=False, view="focus", **args)

            def point(d, x, y):
                return ScreenEngine.image_point(d["screenshot"], *gui.ClientToScreen(pad.hwnd,(x,y)))

            async def scenario(kind):
                independent = kind == "independent"
                d = await observe(None if independent else "system")
                assert d["pointer_mode"] == ("independent" if independent else "system")
                x,y = point(d,120,145)
                args = dict(state_id=d["state_id"],screenshot_id=d["screenshot"]["id"])
                step = dict(action="hold",x=x,y=y,duration_ms=5000 if manual else 260 if independent else 1600)
                if kind == "movement" and not manual:
                    step["modifiers"] = ["ctrl"]
                    step["restore_cursor"] = True
                if kind == "batch":
                    end = point(d,450,145)
                    step.update(action="drag",x2=end[0],y2=end[1])
                pad.events.clear()
                if kind == "batch":
                    job = asyncio.create_task(call("window_batch",**args,
                        steps=[step,dict(action="right_click",x=x,y=y)]))
                else:
                    job = asyncio.create_task(call("window_action",**args,**step))
                deadline = perf_counter()+5
                try:
                    while not any(e[1]=="left+" for e in pad.events):
                        if job.done():
                            raise AssertionError(("hold did not start", (await job).get("reason")))
                        assert perf_counter()<deadline
                        await asyncio.sleep(.004)
                    if kind == "batch":
                        await asyncio.sleep(.08)
                    assert gui.GetForegroundWindow() == pad.hwnd
                    destination = gui.ClientToScreen(pad.hwnd,(180,205))
                    t = perf_counter()
                    if manual:
                        print("Move the mouse now while the test pad holds the left button.",flush=True)
                    elif kind == "button":
                        assert not down(4)
                        win_core.check_target(pad.hwnd,win_core.describe_window(pad.hwnd)["pid"],
                                              win_core.get_cursor_pos())
                        win_core.mouse_button_event("middle","down")
                    else:
                        win32api.SetCursorPos(destination)
                    result = await job
                    if kind == "button":
                        assert down(4), "Server released a button owned by the test client"
                finally:
                    if kind == "button":
                        win_core.mouse_button_event("middle","up")
                    if not job.done():
                        await job
                await asyncio.sleep(.05)
                clicks = [e for e in pad.events if e[1] in ("left+","left-","right+","right-")]
                assert [e[1] for e in clicks]==["left+","left-"],clicks
                if independent:
                    assert result["result"]["delivery"]=="window_messages"
                    assert not (await call("control_state"))["safety"]["aborted"]
                    assert win32api.GetCursorPos()==destination
                    print("PASS independent hold ignores shared cursor movement")
                    return
                assert result["ok"] is False and result["reason"]=="human_intervention" and result["paused"]
                assert "state_id" not in result and "_bytes" not in result and "resume" in result["next"]
                if kind=="batch":
                    assert len(result["steps"])==1 and not result["steps"][0]["ok"]
                if not manual and kind in ("movement","batch"):
                    assert win32api.GetCursorPos()==destination, "Cursor was pulled back"
                assert not down(1) and not down(17)
                status = (await call("control_state"))["safety"]
                assert status["aborted"] and status["reason"]=="human_intervention"
                assert not (await call("session_info"))["state_id"]
                await call("window_action",**args,action="move",x=x,y=y,error="paused")
                if manual:
                    print("PASS human_intervention latched. Closing private test server without automatic resume.")
                    return
                latency = round(clicks[1][0]-t*1000,2)
                assert 0 <= latency < 500, latency
                resumed = await call("control_state",action="resume")
                assert not resumed["safety"]["aborted"] and resumed["safety"]["reason"] is None
                await call("window_action",**args,action="move",x=x,y=y,error="stale")
                print("PASS",kind,"human_intervention, release ms",latency,"paused, explicit resume, stale token rejected")

            await scenario("movement")
            if manual:
                return
            await scenario("batch")
            await scenario("button")
            await scenario("independent")
            d = await observe()
            x,y = point(d,350,110)
            moved = await call("window_action",state_id=d["state_id"],screenshot_id=d["screenshot"]["id"],
                               action="move",x=x,y=y,duration_ms=320)
            assert moved["result"]["cursor"]==list(gui.ClientToScreen(pad.hwnd,(350,110)))
            win32api.SetCursorPos(gui.ClientToScreen(pad.hwnd,(170,190)))
            await asyncio.sleep(.08)
            assert not (await call("control_state"))["safety"]["aborted"]
            print("PASS fresh timed system motion after resume and no watch while idle")

            # An absolute move has no button and may overwrite an external move
            # if the server only samples the final position.
            pad.events.clear()
            job = asyncio.create_task(call("window_action",state_id=moved["state_id"],
                screenshot_id=moved["screenshot"]["id"],action="move",x=x,y=y,duration_ms=1200))
            try:
                limit = perf_counter()+4
                while len([e for e in pad.events if e[1]=="move"])<4:
                    assert not job.done() and perf_counter()<limit
                    await asyncio.sleep(.004)
                assert gui.GetForegroundWindow()==pad.hwnd
                dest = gui.ClientToScreen(pad.hwnd,(70,110))
                win32api.SetCursorPos(dest)
                stopped = await job
                assert stopped["reason"]=="human_intervention" and win32api.GetCursorPos()==dest
                await call("control_state",action="resume")
            finally:
                if not job.done():
                    await job
            print("PASS external move stops interpolation before the next commanded point")

            # Old clients may split a press and release across two tool calls.
            win_core.check_target(pad.hwnd,win_core.describe_window(pad.hwnd)["pid"],dest)
            await call("mouse_action",action="down",x=dest[0],y=dest[1])
            assert down(1)
            win32api.SetCursorPos(gui.ClientToScreen(pad.hwnd,(100,140)))
            await asyncio.sleep(.10)
            assert not down(1)
            assert (await call("control_state"))["safety"]["reason"]=="human_intervention"
            await call("control_state",action="resume")
            print("PASS legacy down remains guarded until release or interruption")

        with Fixture() as f:
            await asyncio.sleep(.15)
            d = await call("get_window_state",hwnd=f.hwnd,activate=True,pointer_mode="system")
            assert d["accessibility"]["focused_element"] and not down(16)
            job = asyncio.create_task(call("window_action",state_id=d["state_id"],
                                           action="hold_key",keys=["shift"],duration_ms=1500))
            try:
                limit = perf_counter()+4
                while not down(16):
                    assert not job.done() and perf_counter()<limit
                    await asyncio.sleep(.004)
                assert gui.GetForegroundWindow()==f.hwnd
                f.restore_cursor = True
                dest = gui.ClientToScreen(f.hwnd,(120,85))
                if win32api.GetCursorPos() == dest:
                    dest = gui.ClientToScreen(f.hwnd,(170,85))
                win32api.SetCursorPos(dest)
                stopped = await job
                assert stopped["reason"]=="human_intervention" and not down(16)
                print("PASS mouse takeover releases a shared-mode keyboard hold")
            finally:
                if not job.done():
                    await job


if __name__ == "__main__":
    asyncio.run(main("--manual" in sys.argv))
