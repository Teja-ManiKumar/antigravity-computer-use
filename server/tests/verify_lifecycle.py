"""Track one uniquely named, self-expiring process and its window."""
import asyncio
import os
from pathlib import Path
import sys
import uuid

if "--pad" in sys.argv:
    import site
    site.addsitedir(sys.argv[-1])

from mouse_pad import MousePad, gui, wc, win_core


async def main():
    from flow import tools  # The child window never needs an MCP client.
    async with tools() as call:
        tag = "AGY lifecycle " + uuid.uuid4().hex
        try:
            result = await call("launch_app", command=str(Path(sys._base_executable).with_name("pythonw.exe")),
                                args=["-B",str(Path(__file__).resolve()),"--pad",str(Path(sys.prefix)/"Lib"/"site-packages")],env={"AGY_TEST_TITLE":tag},
                                wait_for_title=tag,detach=True,return_state=True,timeout_s=5)
            details = {k: result.get(k) for k in ("pid","window_pid","hwnd","matched_by",
                       "observation_error","detached","reason","next")}
            assert result.get("state_id") and result["hwnd"]==result["window"]["hwnd"] and result["detached"], details
            assert "AGY_TEST_TITLE" not in str(result)
            q = dict(pid=result["pid"],process="PYTHONW.EXE",compact=True)
            hits = await call("list_windows",**q)
            assert hits["count"]==1 and hits["windows"][0]["title"]==tag
            assert (await call("list_windows",**q,exclude_process="pythonw.exe"))["count"]==0
            print("PASS child environment, detached launch, PID, process inclusion and exclusion, immediate state")
            out = await call("manage_window",hwnd=result["hwnd"],action="close",wait_exit_ms=3200)
            assert out["result"]["closed"] and out["result"]["exited"] and out["result"]["exit_code"]==0,out
            print("PASS WM_CLOSE reports process exit with code 0")
        finally:
            hwnd = gui.FindWindow(None,tag)
            if hwnd:
                gui.PostMessage(hwnd,wc.WM_CLOSE,0,0)
        with MousePad() as pad:
            state = await call("get_window_state",hwnd=pad.hwnd,activate=True,include_text=False)
            out = await call("window_action",state_id=state["state_id"],action="close")
            assert out["closed"] and out["ok"] and out["result"]["exited"] is False
            print("PASS closing only the window does not claim its process exited")


if __name__=="__main__":
    if "--pad" in sys.argv:
        probe = MousePad(restore_cursor=False)
        probe.title = os.environ["AGY_TEST_TITLE"]
        with probe:
            probe.stop.wait(12)
    else:
        asyncio.run(main())
