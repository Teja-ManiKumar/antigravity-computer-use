"""Opt-in, real Windows Calculator smoke test. Skip if already running."""
import asyncio
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import win_core
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(client, use_mouse):
    async def call(name, **kwargs):
        res = await client.call_tool(name, kwargs)
        assert not res.isError, res.content[0].text[:300]
        assert len(res.content) == 1, "Expected text-only result"
        payload = json.loads(res.content[0].text)
        payload["_bytes"] = len(res.content[0].text.encode("utf8"))
        return payload

    async def candidates():
        wins = await call("list_windows", include_minimized=True, query="Calculator", compact=True)
        return [w for w in wins["windows"] if w["title"] == "Calculator"
                and (w["process"] or "").lower() in ("calculatorapp.exe", "calculator.exe", "applicationframehost.exe")]

    if await candidates():
        print("SKIP already open")
        return
    apps = await call("list_apps", query="Calculator")
    choices = [a for a in apps["apps"] if a["command"].startswith("app:Microsoft.WindowsCalculator_")]
    if len(choices) != 1:
        print("SKIP Windows Calculator unavailable")
        return
    await call("launch_app", command=choices[0]["command"])
    w = None
    try:
        for _ in range(24):
            await asyncio.sleep(.25)
            matches = await candidates()
            if len(matches) == 1:
                w = matches[0]
                break
        assert w, "No unique Calculator window"
        h = w["hwnd"]
        await asyncio.sleep(.5)
        if not win_core.resolve_window(hwnd=h)["is_foreground"]:
            await call("focus_window", hwnd=h)
        legacy = await call("ui_tree", hwnd=h, max_depth=10, max_elements=100)
        state = await call("get_window_state", hwnd=h, pointer_mode="system")
        assert state["accessibility"]["count"] == legacy["count"]
        print("controls", legacy["count"], "text bytes full/compact", legacy["_bytes"],
              state["_bytes"], "ms", state["elapsed_ms"])
        controls = {}
        for key in ("num7Button", "plusButton", "num5Button", "equalButton"):
            snap = state["accessibility"]
            if "tree" in snap:
                controls.clear()
            for eid in snap.get("removed", []):
                controls.pop(eid, None)
            for row in snap.get("tree", snap.get("updated", "")).splitlines():
                controls[row.split()[0].lstrip("#")] = row
            eid, = [i for i, row in controls.items() if f"aid={key}" in row]
            state = await call("window_action", state_id=state["state_id"],
                               action="click" if use_mouse else "invoke", element_id=eid)
            assert state["result"]["via"] == ("mouse" if use_mouse else "uia_pattern")
            print(key, state["_bytes"], "bytes", state.get("elapsed_ms"), "ms")
            assert state.get("accessibility"), state.get("refresh_error")
        display = next(row for row in state["accessibility"].get("updated",
                       state["accessibility"].get("tree", "")).splitlines() if "aid=CalculatorResults" in row)
        assert re.search(r"\b12\b", display), display
        print("PASS", display.strip())
    finally:
        if w and any(c["pid"] == w["pid"] and c["hwnd"] == w["hwnd"] for c in await candidates()):
            await call("manage_window", action="close", hwnd=w["hwnd"])
            await asyncio.sleep(.3)
            assert not win_core.user32.IsWindow(w["hwnd"]), "Calculator did not close"


async def main():
    with TemporaryDirectory(prefix="cu-calculator-") as local:
        async with stdio_client(StdioServerParameters(command=sys.executable,
            args=["-B", "-u", str(ROOT / "server.py")],
            env={"LOCALAPPDATA": local, "PYTHONUTF8": "1"})) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                await run(client, "--mouse" in sys.argv)


if __name__ == "__main__":
    asyncio.run(main())
