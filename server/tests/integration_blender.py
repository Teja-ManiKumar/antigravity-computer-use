"""Opt-in smoke test. Run against a trusted blender.exe on an idle, unlocked desktop."""

import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time

from flow import tools
from mouse_pad import gui, win_core
from screen_engine import ScreenEngine
from win32process import GetWindowThreadProcessId

# Read-only telemetry on a factory scene, independent of the MCP tool's image evidence.
# No model edits or preference changes. A temporary signal closes the private test process.
PROBE = """
import bpy, json, os
from bpy_extras.view3d_utils import location_3d_to_region_2d
def report():
    win=bpy.context.window_manager.windows[0]
    # Only this private empty-path factory test scene can receive the shutdown signal.
    if (os.path.isfile(os.path.join(os.environ["BLENDER_USER_CONFIG"],"finish"))
            and not bpy.data.filepath and len(bpy.context.window_manager.windows)==1):
        bpy.ops.wm.quit_blender("EXEC_DEFAULT")
        return None
    area=next(a for a in win.screen.areas if a.type=='VIEW_3D')
    r=next(r for r in area.regions if r.type=='WINDOW')
    view=area.spaces.active.region_3d
    cube=win.scene.objects["Cube"]
    point=location_3d_to_region_2d(r,view,cube.matrix_world.translation)
    print('AGY_VIEW '+json.dumps(dict(version=bpy.app.version_string, size=[win.width,win.height],
        box=[r.x,win.height-r.y-r.height,r.width,r.height], orbit=list(view.view_rotation),
        cube=[r.x+point.x,win.height-r.y-point.y],selected=cube.select_get(),
        geometry=[list(cube.location),list(cube.dimensions),len(cube.data.vertices)],
        pan=list(view.view_location), zoom=view.view_distance, dirty=bpy.data.is_dirty)),flush=True)
    return 0.12
bpy.app.timers.register(report,first_interval=0.25)
"""


def reader(pipe, latest, warnings):
    for line in pipe:
        tag = "AGY_VIEW "
        if tag in line and line.split(tag, 1)[-1].startswith("{"):
            latest[:] = [json.loads(line.split(tag, 1)[-1])]
        elif line.strip():
            warnings[:] = warnings[-5:] + [line.strip()[:200]]


async def test(call, executable, directory, capture):
    temp = str(directory)
    env = dict(
        os.environ,
        BLENDER_USER_RESOURCES=temp,
        BLENDER_USER_CONFIG=temp,
        TEMP=temp,
        TMP=temp,
        APPDATA=temp,
        LOCALAPPDATA=temp,
        OMP_NUM_THREADS="2",
        PYTHONDONTWRITEBYTECODE="1",
    )
    original = gui.GetForegroundWindow()
    process = subprocess.Popen(
        [
            executable,
            "--factory-startup",
            "--disable-autoexec",
            "--offline-mode",
            "-noaudio",
            "-t",
            "2",
            "-p",
            "130",
            "130",
            "1080",
            "740",
            "--python-expr",
            PROBE,
        ],
        cwd=directory,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    latest, warnings = [], []
    thread = threading.Thread(target=reader, args=(process.stdout, latest, warnings), daemon=True)
    thread.start()
    hwnd = None
    try:
        limit = time.monotonic() + 45
        while not latest:
            assert time.monotonic() < limit and process.poll() is None, warnings
            await asyncio.sleep(0.15)
        await asyncio.sleep(1)
        windows = [
            w for w in win_core.list_windows() if w["pid"] == process.pid and not w["owner_hwnd"]
        ]
        assert len(windows) == 1, [(w["class_name"], w["bounds"]) for w in windows]
        hwnd = windows[0]["hwnd"]
        state = await call(
            "get_window_state",
            hwnd=hwnd,
            include_text=False,
            activate=True,
            pointer_mode="system",
            view="focus",
            goal="model",
        )
        # The factory startup window shows a Quick Setup splash. Escape closes it
        # without changing preferences or selecting anything in the scene.
        state = await call(
            "window_action",
            state_id=state["state_id"],
            action="hotkey",
            keys=["esc"],
            input_kind="shortcut",
            settle_ms=300,
        )
        assert state.get("state_id") and not state.get("paused"), state
        info = latest[0]
        print(
            "Blender",
            info,
            "frame",
            state["screenshot"]["img_width"],
            state["screenshot"]["img_height"],
        )
        tf = state["screenshot"]
        _, _, cw, ch = gui.GetClientRect(hwnd)
        w, h = info["size"]
        x, y, width, height = info["box"]

        def to_image(u, v):
            xy = gui.ClientToScreen(hwnd, (round(u * cw / w), round(v * ch / h)))
            return ScreenEngine.image_point(tf, *xy)

        left, top = to_image(x + 65, y + 47)
        right, bottom = to_image(x + width - 95, y + height - 42)
        region = [left, top, right - left, bottom - top]
        cx, cy = to_image(x + width * 0.45, y + height * 0.52)
        for action, args in [
            ("orbit", dict(x2=cx + 80, y2=cy - 51)),
            ("pan", dict(x2=cx - 59, y2=cy + 30)),
            ("zoom", dict(ticks=2)),
        ]:
            before = latest[0]
            assert (
                GetWindowThreadProcessId(hwnd)[1] == process.pid and gui.GetForegroundWindow() == hwnd
            )
            state = await call(
                "viewport_action",
                state_id=state["state_id"],
                screenshot_id=state["screenshot"]["id"],
                profile="blender",
                action=action,
                region=region,
                x=cx,
                y=cy,
                **args,
                restore_cursor=True,
                timeout_ms=2200,
            )
            await asyncio.sleep(0.24)
            after = latest[0]
            old, new = before[action], after[action]
            delta = abs(old - new) if action == "zoom" else math.dist(old, new)
            print(
                action, "delta", round(delta, 5), "result", state.get("reason"), state.get("viewport")
            )
            assert state["ok"] and delta > 0.001 and not after["dirty"], (
                state.get("error"),
                before,
                after,
            )
            assert not win_core.user32.GetAsyncKeyState(4) & 32768
            print("PASS live Blender", action, "camera state and viewport changed, scene clean")
        for selected in [False, True]:
            target = latest[0]["cube"] if selected else (x + width * 0.19, y + height * 0.23)
            px, py = to_image(*target)
            assert left <= px < right and top <= py < bottom
            state = await call(
                "viewport_action",
                state_id=state["state_id"],
                screenshot_id=state["screenshot"]["id"],
                profile="blender",
                action="select",
                region=region,
                x=px,
                y=py,
                restore_cursor=True,
                timeout_ms=4000,
            )
            assert state["ok"], (state.get("reason"), state.get("error"), state.get("viewport"))
            await asyncio.sleep(0.17)
            assert latest[0]["selected"] is selected, latest[0]
            assert latest[0]["geometry"] == info["geometry"]
            print("selection", selected, "elapsed ms", state["elapsed_ms"], "dirty", latest[0]["dirty"])
        print("PASS live Blender deselected and reselected the projected cube")
        if capture:
            await call(
                "get_window_state", hwnd=hwnd, include_text=False, view="focus", save_to=str(capture)
            )
    finally:
        active = hwnd and gui.GetForegroundWindow() == hwnd
        (directory / "finish").touch()
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=5)
        thread.join(2)
        process.stdout.close()
        assert not thread.is_alive() and process.poll() is not None
        if active and original and gui.IsWindow(original):
            try:
                gui.SetForegroundWindow(original)
            except gui.error:
                pass
        print("Blender test process exited", process.returncode)
        if sys.exc_info()[0] is None:
            assert process.returncode == 0, warnings


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--capture", type=Path)
    args = parser.parse_args()
    if not args.blender.is_file() or args.blender.name.lower() != "blender.exe":
        parser.error("Supply an existing trusted blender.exe")
    with TemporaryDirectory(prefix="cu-blender-") as temp:
        async with tools() as call:
            await test(call, args.blender.resolve(), Path(temp), args.capture)


if __name__ == "__main__":
    asyncio.run(main())
