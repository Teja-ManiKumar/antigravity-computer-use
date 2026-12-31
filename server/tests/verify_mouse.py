"""Profile the public MCP workflow on one small, private native window."""
from __future__ import annotations

import asyncio
import json
from tempfile import TemporaryDirectory
from time import perf_counter
from mouse_pad import MousePad, ROOT, win_core
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def measure(client, pad):
    async def call(name, error=None, **args):
        t = perf_counter()
        reply = await client.call_tool(name, args)
        elapsed = round(1000 * (perf_counter() - t))
        if error:
            assert reply.isError and error.lower() in reply.content[0].text.lower(), reply.content[0].text[:300]
            print("rejected", error)
            return
        assert not reply.isError, reply.content[0].text[:400]
        data = json.loads(reply.content[0].text)
        assert "refresh_error" not in data and "capture_error" not in data, data
        if name in ("get_window_state", "window_action"):
            assert data.get("screenshot")
            count = len(reply.content)
            if name == "get_window_state":
                assert count == 2
            elif data["screenshot"].get("unchanged_from"):
                assert count == 1 and data["changes"]["pixels"] is False
            else:
                assert count == 2
            data["_image"] = count == 2
            print(args.get("action", name), "roundtrip_ms", elapsed,
                  "state_ms", data.get("elapsed_ms"), "base64_chars", len(reply.content[1].data) if count == 2 else 0)
        return data

    async def act(current, op, x, y, **kwargs):
        pad.events.clear()
        result = await call("window_action", state_id=current["state_id"], action=op,
                            screenshot_id=current["screenshot"]["id"], x=x, y=y, **kwargs)
        events = [e for e in pad.events if e[1] != "move"]
        print(op, [e[1:] for e in events], "span_ms", round(events[-1][0]-events[0][0],1) if events else 0)
        return result, events

    # WGC includes the animated non-client caption. Establish an active, settled
    # window before asserting that the exact frame digest remains unchanged.
    if win_core.user32.GetForegroundWindow() != pad.hwnd:
        win_core.focus_window(pad.hwnd)
        await asyncio.sleep(.55)
    state = await call("get_window_state", hwnd=pad.hwnd, activate=True, pointer_mode="system", include_text=False, max_dim=480)
    first = state["screenshot"]["id"]
    assert state["screenshot"]["img_width"] == 480
    state, events = await act(state, "double_click", 104, 149)
    assert [e[1] for e in events] == ["left+", "left-", "left+", "left-"]
    assert not state["_image"], "duplicate image returned on unchanged pad"
    assert state["screenshot"]["unchanged_from"] == first and state["screenshot"]["id"] != first
    state, events = await act(state, "drag", 104, 149, x2=367, y2=149)
    assert [e[1] for e in events] == ["left+", "left-"]
    assert abs(events[1][2] - events[0][2] - 329) <= 2
    state, events = await act(state, "scroll", 366, 153, dy=-2)
    assert [e[-1] for e in events if e[1] == "wheel"] == [-240]
    state, events = await act(state, "click", 366, 149, button="right")
    assert [e[1] for e in events] == ["right+", "right-"]
    state, events = await act(state, "right_click", 366, 149)
    assert [e[1] for e in events] == ["right+", "right-"]
    state, events = await act(state, "click", 104, 149, click_count=3, modifiers=["ctrl","shift"])
    assert [e[1] for e in events] == ["left+", "left-"] * 3
    assert all(e[4] & 12 == 12 for e in events)
    state, events = await act(state, "middle_click", 104, 149)
    assert [e[1] for e in events] == ["middle+", "middle-"] and not events[-1][4]
    state, events = await act(state, "click", 104, 149, button="x1")
    assert [e[1] for e in events] == ["side+", "side-"] and events[0][-1] == 1
    state, events = await act(state, "scroll", 104, 149, scroll_x=60, scroll_y=-90, modifiers=["ctrl"])
    assert {(e[1], e[5]) for e in events} == {("horizontal", 60), ("wheel", 90)}
    assert all(e[4] & 8 for e in events)
    state, events = await act(state, "drag", 104, 149, x2=367, y2=149, button="middle",
                              path=[[200,224],[310,210]], modifiers=["shift"], duration_ms=125)
    assert [e[1] for e in events] == ["middle+", "middle-"]
    assert any(e[1] == "move" and e[3] > 225 and e[4] & 20 == 20 for e in pad.events)
    state, events = await act(state, "hold", 104, 149, duration_ms=90)
    assert events[1][0]-events[0][0] >= 80 and not events[1][4], events
    state, events = await act(state, "hover", 366, 149)
    assert not events
    pad.events.clear()
    await call("window_action", error="outside", state_id=state["state_id"], action="drag",
               screenshot_id=state["screenshot"]["id"], x=100, y=100, path=[[600,120]], x2=150, y2=190)
    assert all(e[1] == "move" for e in pad.events)
    state = await call("get_window_state", hwnd=pad.hwnd, include_text=False, max_dim=480,
                       compact_images=False, pointer_mode="system")
    result, events = await act(state, "hover", 104, 149)
    assert result["_image"] and not events
    print("explicit full image refresh PASS")
    win_core.check_target(pad.hwnd, win_core.describe_window(pad.hwnd)["pid"])
    screen = await call("screenshot", hwnd=pad.hwnd, max_dim=480)
    pad.events.clear()
    await call("mouse_action", action="scroll", coord_space="image", x=104, y=149,
               screenshot_id=screen["screenshot"]["id"], dy=1, modifiers=["ctrl"])
    await asyncio.sleep(.04)
    events = [e for e in pad.events if e[1]=="wheel"]
    assert events and events[-1][-1] == 120 and events[-1][4] & 8, "Legacy Ctrl-scroll lost its modifier"
    print("legacy modified scroll PASS")


async def main():
    conf = json.loads((ROOT.parent / "mcp_config.json").read_text(encoding="utf8"))
    server = conf["mcpServers"]["computer-use-win"]
    with TemporaryDirectory(prefix="cu-pad-") as temp:
        spec = StdioServerParameters(command=server["command"], args=server["args"],
                                     env={**server["env"], "LOCALAPPDATA": temp})
        async with stdio_client(spec) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                with MousePad() as pad:
                    await measure(client, pad)
    print("PASS")


if __name__ == "__main__":
    asyncio.run(main())
