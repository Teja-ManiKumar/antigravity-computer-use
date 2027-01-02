"""Use a real Windows IFileSaveDialog. GetResult returns a path. No file is saved."""
import asyncio
import ctypes as c
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
import uuid

from flow import tools
from mouse_pad import gui, wc, win_core
from win32process import GetWindowThreadProcessId
import os


def file_dialog(title, old_path, result, opening):
    # COM slots and IDs from Windows SDK ShObjIdl_core.h, IFileDialog and IShellItem.
    import pythoncom
    from comtypes import GUID
    pythoncom.CoInitialize()
    ole = c.OleDLL("ole32")
    ptr = c.c_void_p

    def invoke(obj, slot, *args):
        table = c.cast(obj, c.POINTER(c.POINTER(ptr))).contents
        proc = c.WINFUNCTYPE(c.c_long, ptr, *(kind for kind, _ in args))(table[slot])
        hr = proc(obj, *(value for _, value in args))
        if hr < 0:
            raise OSError(f"Dialog slot {slot} returned {hr:#x}")

    dialog, item, path = ptr(), ptr(), ptr()
    try:
        cls = GUID("{C0B4E2F3-BA21-4773-8DBA-335EC946EB8B}")
        iid = GUID("{84BCCD23-5FDE-4CDB-AEA4-AF64B83D78AB}")
        if opening:
            cls = GUID("{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}")
            iid = GUID("{D57C7288-D4AD-4768-BE02-9D969532D960}")
        ole.CoCreateInstance(c.byref(cls), None, 1, c.byref(iid), c.byref(dialog))
        flags = c.c_uint()
        invoke(dialog, 10, (ptr, c.byref(flags)))
        invoke(dialog, 9, (c.c_uint, flags.value | 0x2000000 | (0 if opening else 2)))  # DONTADDTORECENT, OVERWRITEPROMPT
        invoke(dialog, 17, (c.c_wchar_p, title))
        invoke(dialog, 15, (c.c_wchar_p, str(old_path)))
        invoke(dialog, 3, (ptr, None))
        invoke(dialog, 20, (ptr, c.byref(item)))
        invoke(item, 5, (c.c_uint, 0x80058000), (ptr, c.byref(path)))
        result.append(Path(c.wstring_at(path)))
    except Exception as exc:
        result.append(exc)
    finally:
        if path:
            ole.CoTaskMemFree(path)
        for obj in (item, dialog):
            if obj:
                invoke(obj, 2)
        pythoncom.CoUninitialize()


async def check(call, folder, overwrite=False, opening=False, helper=False):
    title = "AGY private dialog " + uuid.uuid4().hex[:8]
    result = []
    old = folder / "old.json"
    old.write_text("unchanged", encoding="utf8")
    wanted = old if overwrite else folder / "replacement Ω.json"
    if opening:
        wanted.write_text("test",encoding="utf8")
    t = Thread(target=file_dialog, args=(title, old, result, opening), daemon=True)
    t.start()
    hwnd = None
    try:
        # FindWindow can return before the shell has made a dialog visible.
        # Require the same owned, usable HWND for two polls before any input.
        ready = None
        for _ in range(100):
            hwnd = gui.FindWindow("#32770", title)
            if result:
                break
            if hwnd and GetWindowThreadProcessId(hwnd)[1] == os.getpid():
                window = win_core.resolve_window(hwnd=hwnd)
                if (window["is_visible"] and window["enabled"] and not window["is_minimized"]
                        and not window["is_cloaked"]):
                    if ready == hwnd:
                        break
                    ready = hwnd
                else:
                    ready = None
            else:
                ready = None
            await asyncio.sleep(.08)
        else:
            raise AssertionError("No visible, enabled test dialog within 8 seconds")
        assert not result and hwnd and GetWindowThreadProcessId(hwnd)[1] == os.getpid(), result
        d = await call("get_window_state", hwnd=hwnd, activate=True, max_elements=400, max_depth=12,
                       include_screenshot=False)
        tree = d["accessibility"]["tree"]
        field = re.search(r"#(\w+) Edit .*?aid=(?:1001|1148)\b", tree)
        save = re.search(r"#(\w+) (?:Split)?Button .*?aid=1\b", tree)
        assert field and save, "Expected native filename edit and action button."
        if opening or helper:
            method = "file_dialog_open" if opening else "file_dialog_save"
            if not opening:
                await call(method,state_id=d["state_id"],path=str(old),confirm_overwrite=True,error="overwrite")
                blocked = await call(method,state_id=d["state_id"],path=str(old),submit=True)
                assert blocked["overwrite_required"] and not blocked["submitted"]
                staged = await call(method,state_id=blocked["state_id"],path=str(wanted))
                assert staged["verified_edit_path"]==str(wanted) and not staged["submitted"] and not result
                print("PASS default staging leaves dialog open, existing file and overwrite flag refused")
                d = staged
            d = await call(method,state_id=d["state_id"],path=str(wanted),submit=True)
            assert d["submitted"] and d["verified_edit_path"]==str(wanted)
        else:
            d = await call("window_action", state_id=d["state_id"], action="set_value",
                           element_id=field[1], text=str(wanted))
            assert d["result"].get("filename_verified"), d["result"]
            d = await call("window_action", state_id=d["state_id"], action="invoke", element_id=save[1],
                           expect_close=True, settle_ms=200)
        if overwrite:
            child = d["child_modal_hwnd"]
            assert gui.GetWindow(child, wc.GW_OWNER) == hwnd and not d.get("closed")
            parent = await call("get_window_state", hwnd=hwnd, include_screenshot=False)
            assert parent["child_modal_hwnd"] == child and "accessibility" not in parent
            prompt = await call("get_window_state", hwnd=child, include_screenshot=False)
            assert prompt["overwrite_confirmation"]
            await call("window_action", state_id=prompt["state_id"], action="hotkey", keys=["enter"], error="overwrite")
            print("PASS actual overwrite prompt surfaced and automatic confirmation refused")
        else:
            t.join(2)
            assert d.get("ok") and d.get("closed") and not d.get("refresh_error"), list(d)
            assert result == [wanted], result
            print("PASS real",method if opening or helper else "set_value","GetResult returned the requested Unicode path and clean close")
        assert old.read_text() == "unchanged"
    finally:
        for _ in range(20):
            if not t.is_alive():
                break
            if hwnd and gui.IsWindow(hwnd) and GetWindowThreadProcessId(hwnd)[1] == os.getpid():
                for w in win_core.list_windows(include_untitled=True):
                    if w["owner_hwnd"] == hwnd and w["pid"] == os.getpid():
                        def decline(h, _):
                            if (gui.GetClassName(h) == "Button" and
                                    gui.GetWindowText(h).replace("&", "").strip().casefold() == "no"):
                                gui.PostMessage(h, wc.BM_CLICK, 0, 0)
                        gui.EnumChildWindows(w["hwnd"], decline, None)
                if gui.IsWindowEnabled(hwnd):
                    gui.PostMessage(hwnd, wc.WM_COMMAND, wc.IDCANCEL, 0)
            t.join(.15)
        assert not t.is_alive(), "Test dialog failed to close"


async def main():
    with TemporaryDirectory(prefix="cu-dialog-") as temp:
        async with tools() as call:
            await check(call, Path(temp), False)
            await check(call, Path(temp), True)
            await check(call, Path(temp), helper=True)
            await check(call, Path(temp), opening=True)


if __name__ == "__main__":
    asyncio.run(main())
