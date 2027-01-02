"""End-to-end OLE drag/drop and non-client movement on disposable WinForms apps."""

import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from flow import tools
from mouse_pad import gui, win32api, wc
from win32process import GetWindowThreadProcessId

FIXTURE = r"""
using System;
using System.Drawing;
using System.Windows.Forms;
class DropPad {
    [STAThread] static void Main(string[] args) {
        Application.EnableVisualStyles();
        var form = new Form {
            Text=args[0], StartPosition=FormStartPosition.Manual,
            Bounds=new Rectangle(int.Parse(args[2]), int.Parse(args[3]), 330, 240),
            AllowDrop=true
        };
        string token=args[1];
        if (args[4]=="source") {
            form.MouseDown += (o,e)=>{
                if (e.Button==MouseButtons.Left) form.DoDragDrop(token,DragDropEffects.Copy);
            };
        } else {
            form.DragEnter += (o,e)=>{
                if (e.Data.GetDataPresent(DataFormats.UnicodeText)) e.Effect=DragDropEffects.Copy;
            };
            form.DragDrop += (o,e)=>{
                if ((string)e.Data.GetData(DataFormats.UnicodeText)==token) form.Text+=" received";
            };
        }
        var menu = new ContextMenuStrip();
        menu.Items.Add("Mark received", null, (o,e)=>form.Text=args[0]+" marked");
        form.ContextMenuStrip=menu;
        var timer = new Timer {Interval=25000};
        timer.Tick += (o,e)=>form.Close();
        timer.Start();
        Application.Run(form);
    }
}
"""


@contextmanager
def pair():
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    old = gui.GetForegroundWindow()
    token = uuid4().hex
    with TemporaryDirectory(prefix="cu-drop-") as temp:
        src = Path(temp) / "DropPad.cs"
        exe = src.with_suffix(".exe")
        src.write_text(FIXTURE, encoding="utf8")
        subprocess.run(
            [
                compiler,
                "/nologo",
                "/target:winexe",
                "/r:System.Windows.Forms.dll",
                "/r:System.Drawing.dll",
                "/out:" + str(exe),
                src,
            ],
            cwd=temp,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=15,
        )
        handles, procs = [], []
        try:
            for i, role in enumerate(("source", "destination")):
                name = "AGY " + role + " " + token[:8]
                proc = subprocess.Popen([exe, name, token, str(75 + 370 * i), "106", role], cwd=temp)
                procs.append(proc)
                limit = time.monotonic() + 5
                while True:
                    hwnd = gui.FindWindow(None, name)
                    if (
                        hwnd
                        and gui.IsWindowVisible(hwnd)
                        and GetWindowThreadProcessId(hwnd)[1] == proc.pid
                    ):
                        handles.append(hwnd)
                        break
                    assert proc.poll() is None and time.monotonic() < limit
                    time.sleep(0.03)
            time.sleep(0.23)
            yield handles
        finally:
            active = gui.GetForegroundWindow() in handles
            for hwnd, p in zip(handles, procs):
                if gui.IsWindow(hwnd) and GetWindowThreadProcessId(hwnd)[1] == p.pid:
                    gui.PostMessage(hwnd, wc.WM_CLOSE, 0, 0)
            for p in procs:
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    p.terminate()
                    p.wait(timeout=2)
                assert p.poll() is not None
            if active and old and gui.IsWindow(old):
                try:
                    gui.SetForegroundWindow(old)
                except gui.error:
                    pass


async def main():
    async with tools() as call:
        with pair() as (a, b):
            assert GetWindowThreadProcessId(a)[1] != GetWindowThreadProcessId(b)[1]
            title = gui.GetWindowText(b)
            orig = win32api.GetCursorPos()
            x, y = gui.ClientToScreen(a, (108, 92))
            u, v = gui.ClientToScreen(b, (123, 100))
            drag = dict(
                action="drag",
                x=x,
                y=y,
                x2=u,
                y2=v,
                target_hwnd=a,
                drop_hwnd=b,
                path=[[x + 40, y + 25], [u - 65, v - 36]],
                duration_ms=550,
                hold_before_ms=75,
            )
            await call("desktop_mouse", steps=[dict(drag, drop_hwnd=a)], error="target")
            assert win32api.GetCursorPos() == orig and gui.GetWindowText(b) == title
            r = await call("desktop_mouse", steps=[drag], restore_cursor=True)
            assert r["ok"] and r["cursor_restored"] and not r["held_buttons"], r
            await asyncio.sleep(0.12)
            assert gui.GetWindowText(b) == title + " received", r
            print("PASS Windows OLE data received across two processes, wrong drop target refused")
            # Let the agent inspect the destination while the OS owns an OLE drag.
            start = await call("desktop_mouse", steps=[
                dict(action="down", x=x, y=y, target_hwnd=a),
                dict(action="wait", duration_ms=75)
            ], keep_down_ms=5000)
            assert start["ok"] and start["held_buttons"] == ["left"], start
            try:
                held = await call("desktop_mouse", steps=[
                    dict(action="move", x=u-50, y=v-25, duration_ms=350, target_hwnd=b)
                ], around_cursor=200)
                assert held["_bytes"] and held["held_buttons"] == ["left"], held
                result = await call("desktop_mouse", screenshot_id=held["screenshot"]["id"],
                                    steps=[dict(action="up", x=150, y=125, target_hwnd=b,
                                                duration_ms=190, path=[[118, 120]])])
                assert result["ok"] and not result["held_buttons"], result
            finally:
                if (await call("desktop_mouse", include_screenshot=False))["held_buttons"]:
                    await call("desktop_mouse", steps=[dict(action="release")])
            await asyncio.sleep(.12)
            assert gui.GetWindowText(b) == title + " received received"
            print("PASS second OLE transfer with live inspection, steering and timed release")
            l, t, _, _ = gui.GetWindowRect(a)
            x, y = gui.ClientToScreen(a, (78, -13))
            assert gui.WindowFromPoint((x, y)) == a and t < y
            r = await call(
                "desktop_mouse",
                steps=[
                    dict(action="drag", x=x, y=y, x2=x + 42, y2=y + 34, target_hwnd=a, duration_ms=320)
                ],
                restore_cursor=True,
            )
            assert r["ok"] and r["cursor_restored"], r
            await asyncio.sleep(0.13)
            left, top, _, _ = gui.GetWindowRect(a)
            assert abs(left - l - 42) <= 2 and abs(top - t - 34) <= 2, (left - l, top - t)
            print("PASS real window title-bar drag", left - l, top - t)
            await resize_and_menu(call, b, title)
            if gui.GetForegroundWindow() in (a, b) and win32api.GetCursorPos() == gui.ClientToScreen(
                b, (113, 78)
            ):
                win32api.SetCursorPos(orig)


async def resize_and_menu(call, hwnd, title):
    _, _, r, b = gui.GetWindowRect(hwnd)
    x, y = r - 4, b - 4
    assert gui.WindowFromPoint((x, y)) == hwnd
    result = await call(
        "desktop_mouse",
        steps=[dict(action="drag", x=x, y=y, x2=x + 51, y2=y + 38, target_hwnd=hwnd, duration_ms=320)],
        restore_cursor=True,
    )
    assert result["ok"], result
    await asyncio.sleep(0.15)
    _, _, new_r, new_b = gui.GetWindowRect(hwnd)
    assert abs(new_r - r - 51) <= 2 and abs(new_b - b - 38) <= 2, (new_r - r, new_b - b)
    print("PASS real corner resize", new_r - r, new_b - b)
    x, y = gui.ClientToScreen(hwnd, (80, 65))
    region = [x - 30, y - 30, 320, 180]
    result = await call(
        "desktop_mouse",
        steps=[dict(action="right_click", x=x, y=y, target_hwnd=hwnd)],
        region=region,
        settle_ms=320,
    )
    assert result["ok"] and result["_bytes"]
    menu = gui.GetAncestor(gui.WindowFromPoint((x + 33, y + 13)), 2)
    assert menu != hwnd and GetWindowThreadProcessId(menu)[1] == GetWindowThreadProcessId(hwnd)[1]
    result = await call(
        "desktop_mouse",
        screenshot_id=result["screenshot"]["id"],
        steps=[dict(action="click", x=63, y=43, target_hwnd=menu)],
    )
    assert result["ok"], result
    await asyncio.sleep(0.14)
    assert gui.GetWindowText(hwnd) == title + " marked"
    print("PASS opened a context menu, captured it and selected its item on a different HWND")


if __name__ == "__main__":
    asyncio.run(main())
