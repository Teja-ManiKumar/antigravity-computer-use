"""Run against an interactive Windows desktop with the plugin venv, no external test apps."""
import asyncio
import base64
from io import BytesIO
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import win_core  # DPI awareness before creating windows.
from fixture import Fixture
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image
import win32gui
import win32con


async def verify(client, f):
    async def call(name, error=None, **kwargs):
        result = await client.call_tool(name, kwargs)
        if error:
            assert result.isError and error.lower() in result.content[0].text.lower(), (name, result.content[0].text[:350])
            print("blocked", error)
            return
        assert not result.isError, (name, result.content[0].text[:400])
        data = json.loads(result.content[0].text)
        assert "PRIVATE_FIXTURE" not in str(data)
        images = [c for c in result.content if c.type == "image"]
        if images:
            with Image.open(BytesIO(base64.b64decode(images[0].data))) as img:
                assert img.size == (data["screenshot"]["img_width"], data["screenshot"]["img_height"])
                img.verify()
        data["_image_count"] = len(images)
        data["_text_bytes"] = len(result.content[0].text.encode("utf-8"))
        return data

    h = f.hwnd
    windows = (await call("list_windows", query=f.title, compact=True))["windows"]
    assert len(windows) == 1 and "bounds" not in windows[0], "Compact window discovery failed"
    assert [w["hwnd"] for w in windows if w["title"] == f.title] == [h]
    if win32gui.GetForegroundWindow() != h:
        await call("focus_window", hwnd=h)
    state = await call("get_window_state", hwnd=h)
    assert state["_image_count"] == 0, "default must skip images for accessible windows"
    assert state["accessibility"]["focused_element"]
    assert "toggle=0" in state["accessibility"]["tree"]
    assert "REDACTED_PASSWORD" in state["accessibility"]["tree"]
    legacy = await call("ui_tree", hwnd=h)
    print("tree text bytes", legacy["_text_bytes"], "vs default", state["_text_bytes"],
          "default ms", state["elapsed_ms"])
    assert state["_text_bytes"] < legacy["_text_bytes"] * .55
    state = await call("get_window_state", hwnd=h)
    checkbox = re.search(r"#(\w+) CheckBox", state["accessibility"]["tree"])[1]
    prev = state["state_id"]
    result = await call("window_action", state_id=prev, action="toggle", element_id=checkbox)
    assert result["changes"]["accessibility"] is True
    assert "toggle=1" in str(result["accessibility"])
    assert "Minimize" not in str(result["accessibility"]), "omit unchanged controls"
    print("toggle response bytes", result["_text_bytes"])
    await call("window_action", error="Stale", state_id=prev, action="toggle", element_id=checkbox)
    edit_id = re.search(r"#(\w+) Edit .*aid=101", state["accessibility"]["tree"])[1]
    await call("window_action", state_id=result["state_id"], action="focus", element_id=edit_id)
    state = await call("get_window_state", hwnd=h, max_elements=1, include_screenshot=False)
    edit = state["accessibility"]["focused_element"]
    assert edit, "Focused edit must still be included with a one-row budget"
    value = "MCP ÅΩ 你好 🌍"
    changed = await call("window_action", state_id=state["state_id"], action="set_value",
                         element_id=edit, text=value)
    assert value in str(changed["accessibility"])
    hot = await call("window_action", state_id=changed["state_id"], action="hotkey", keys=["ctrl", "a"])
    typed = await call("window_action", state_id=hot["state_id"], action="type", text="Verified Ω 你好 🌍")
    assert "Verified Ω 你好 🌍" in str(typed["accessibility"]), typed["accessibility"]
    assert typed["changes"]["foreground"] is False
    print("semantic write + Unicode hotkey/type PASS")
    logs = await call("control_state", action="logs")
    assert "Verified" not in str(logs) and value not in str(logs)
    state = await call("get_window_state", hwnd=h)
    password = re.search(r"#(\w+) Edit .*aid=103", state["accessibility"]["tree"])[1]
    await call("window_action", error="password", state_id=state["state_id"], action="set_value",
               element_id=password, text="ignore")
    f.restore_cursor = True
    picture = await call("screenshot", hwnd=h, max_dim=360)
    old = picture["screenshot"]["id"]
    picture = await call("screenshot", hwnd=h, max_dim=400)
    outcome = await call("run_actions", steps=[dict(type="move", x=20, y=30, coord_space="image",
                                                   screenshot_id=old)], include_screenshot=False)
    assert not outcome["ok"] and "Stale" in str(outcome), "Batch accepted a stale image"
    catalog = await call("list_apps", limit=1)
    assert catalog["count"] >= 1 and catalog["apps"][0]["command"].startswith("app:")
    print("app discovery and stale batch ID PASS")
    state = await call("get_window_state", hwnd=h, ocr=True, max_dim=380)
    assert state["_image_count"] == 1 and state["screenshot"]["img_width"] == 380
    assert state["screenshot"]["source"] == "windows_graphics_capture"
    line = next(l for l in state["ocr"]["lines"] if "checkbox" in l["text"].lower())
    assert win32gui.SendMessage(f.check, win32con.BM_GETCHECK, 0, 0) == 1
    pixel = await call("window_action", state_id=state["state_id"], action="click",
        screenshot_id=state["screenshot"]["id"], x=line["x"], y=line["y"])
    assert win32gui.SendMessage(f.check, win32con.BM_GETCHECK, 0, 0) == 0
    assert pixel["changes"]["pixels"] and "toggle=0" in str(pixel["accessibility"])
    assert pixel["_image_count"] == 1 and "unchanged_from" not in pixel["screenshot"]
    print("downscaled OCR click PASS")
    await call("window_action", error="screenshot_id", state_id=pixel["state_id"], action="click",
               screenshot_id=state["screenshot"]["id"], x=0, y=0)
    state = await call("get_window_state", hwnd=h, include_text=False)
    await call("window_action", error="outside", state_id=state["state_id"], action="click",
               screenshot_id=state["screenshot"]["id"], x=-1, y=0)
    state = await call("get_window_state", hwnd=h, include_screenshot=False)
    checkbox = re.search(r"#(\w+) CheckBox", state["accessibility"]["tree"])[1]
    f.restore_cursor = True
    result = await call("window_action", state_id=state["state_id"], action="click", element_id=checkbox)
    assert result["_image_count"] == 0 and "toggle=1" in str(result["accessibility"])
    assert win32gui.SendMessage(f.check, win32con.BM_GETCHECK, 0, 0) == 1
    print("element mouse click without image PASS")
    f.request_custom.set()
    assert f.custom_ready.wait(2)
    state = await call("get_window_state", hwnd=h)
    custom = state["accessibility"]["focused_element"]
    assert custom and f"#{custom} Text" in state["accessibility"]["tree"], state["accessibility"]["tree"]
    await call("window_action", error="focused_element", state_id=state["state_id"], action="type", text="ignore")
    state = await call("get_window_state", hwnd=h)
    await call("window_action", state_id=state["state_id"], action="type",
               element_id=state["accessibility"]["focused_element"], text="Surface 42")
    assert f.custom_text == "Surface 42", f.custom_text
    print("explicit focused Text surface PASS")
    state = await call("get_window_state", hwnd=h)
    win32gui.SendMessage(f.check, win32con.BM_SETCHECK, 0, 0)
    checkbox = re.search(r"#(\w+) CheckBox", state["accessibility"]["tree"])[1]
    await call("window_action", error="changed", state_id=state["state_id"], action="toggle", element_id=checkbox)
    state = await call("get_window_state", hwnd=h)
    win32gui.SetWindowPos(h, 0, 192, 149, 0, 0, win32con.SWP_NOSIZE | win32con.SWP_NOZORDER)
    await call("window_action", error="changed", state_id=state["state_id"], action="hotkey", keys=["tab"])
    state = await call("get_window_state", hwnd=h, include_screenshot=True)
    f.switch.set()
    if not f.covered.wait(3):
        raise RuntimeError("fixture cover unavailable")
    await asyncio.sleep(.15)
    assert win32gui.GetForegroundWindow() != h
    await call("window_action", error="active", state_id=state["state_id"], action="click",
               screenshot_id=state["screenshot"]["id"], x=22, y=20)
    await call("focus_window", error="ambiguous", title_contains=f.title)
    covered = await call("get_window_state", hwnd=h, include_text=False, ocr=True)
    assert not covered["window"]["is_foreground"]
    assert "capture test" in str(covered["ocr"]).lower(), covered["ocr"]
    print("occluded window OCR PASS")
    await call("control_state", action="pause")
    await call("keyboard_type", error="paused", text="ignore")
    await call("highlight", error="paused", left=0, top=0, width=20, height=20)


async def main():
    config = ROOT.parent / "mcp_config.json"
    server = (json.loads(config.read_text(encoding="utf8"))["mcpServers"]["computer-use-win"]
              if config.exists() else {"command": sys.executable, "args": ["-B", "-u", str(ROOT / "server.py")]})
    with TemporaryDirectory(prefix="cu-verification-") as local:
        params = StdioServerParameters(command=server["command"], args=server["args"],
            env={**server.get("env", {}), "LOCALAPPDATA": local,
                 "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                names = {t.name for t in (await client.list_tools()).tools}
                assert len(names) == 30 and {"viewport_action","desktop_mouse","file_dialog_open","file_dialog_save","ocr_find","capture_burst","list_apps","get_window_state","window_action","window_batch",
                                             "verify_window","zoom","session_info"} <= names
                print("MCP tools", len(names))
                with Fixture() as f:
                    await asyncio.sleep(.15)
                    await verify(client, f)
                assert not win32gui.IsWindow(f.hwnd)
    print("PASS")


if __name__ == "__main__":
    asyncio.run(main())
