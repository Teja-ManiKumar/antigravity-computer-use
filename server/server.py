"""Antigravity Computer Use MCP Server (Windows 10/11)."""

from __future__ import annotations

import atexit
import json
import time
import base64
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

import win_core
import catalog
from window_capture import capture_window, close_capture
from window_session import WindowSession
from window_flow import WindowFlow
from pointer import Gesture, ACTIONS
from overlay import HighlightOverlay
from safety import SafetyManager, HumanIntervention
from screen_engine import ScreenEngine
from uia_worker import UIAWorker

mcp = FastMCP("computer-use-win")
safety = SafetyManager(start_watcher=True)
overlay = HighlightOverlay(enabled=True)
screen = ScreenEngine()
uia = UIAWorker()
session = WindowSession(screen, uia, safety, overlay)


def _cleanup() -> None:
    win_core.set_input_paused(True)
    win_core.release_all_modifiers_and_buttons()
    overlay.close()
    safety.close()
    uia.close()
    close_capture()


atexit.register(_cleanup)


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _image_content(raw: bytes, out_fmt: str) -> ImageContent:
    return ImageContent(
        type="image",
        data=base64.b64encode(raw).decode("ascii"),
        mimeType=f"image/{out_fmt}",
    )


def _capture_result(
    region: dict[str, int] | None = None,
    monitor_index: int | None = None,
    max_dim: int = 1600,
    fmt: str = "png",
    quality: int = 85,
    show_cursor: bool = True,
    grid: bool = False,
    grid_step: int = 200,
    save_path: str | None = None,
    extra: dict[str, Any] | None = None,
) -> list[TextContent | ImageContent]:
    raw, out_fmt, tf = screen.capture(
        region=region,
        monitor_index=monitor_index,
        max_dim=max_dim,
        fmt=fmt,
        quality=quality,
        show_cursor=show_cursor,
        grid=grid,
        grid_step=grid_step,
        save_path=save_path,
    )
    meta = dict(extra or {})
    meta["screenshot"] = tf
    return [TextContent(type="text", text=_json(meta)), _image_content(raw, out_fmt)]


def _maybe_shot(
    include_screenshot: bool,
    hwnd: int | None = None,
    extra: dict[str, Any] | None = None,
) -> list[TextContent | ImageContent]:
    if not include_screenshot:
        return [TextContent(type="text", text=_json(extra or {"ok": True}))]
    time.sleep(0.18)
    safety.check()
    if hwnd:
        try:
            return _window_image(win_core.resolve_window(hwnd=hwnd), extra)
        except Exception as exc:
            return _response({**(extra or {}), "refresh_error": str(exc), "verified": False}, None)
    return _capture_result(max_dim=1400, extra=extra)


def _response(data, image):
    session.remember(data)
    result = [TextContent(type="text", text=_json(data))]
    if image:
        result.append(_image_content(*image))
    return result


def _shared_call(operation, *args, **options):
    """Route real input through one monitor, including legacy shared mouse entry points."""
    safety.check()
    try:
        with safety.shared_input():
            return operation(*args, **options)
    except HumanIntervention as stop:
        session.forget()
        return _response(stop.report(), None)


def _window_image(win, extra, **options):
    img, box, _ = capture_window(win)
    raw, fmt, tf = screen.encode(img, box["left"], box["top"], window=win, **options)
    return _response({**(extra or {}), "screenshot": tf}, (raw, fmt))


@mcp.tool(structured_output=False)
def list_apps(query: str = "", limit: int = 40, offset: int = 0) -> str:
    """Search installed Windows apps by name or ID. Pass a returned command unchanged to launch_app. Use list_windows for running windows."""
    apps = catalog.applications(query.strip())
    start = max(0, offset)
    page = apps[start:start + min(150, max(1, limit))]
    return _json({"count": len(apps), "apps": page, "offset": start, "more": start + len(page) < len(apps)})


@mcp.tool(structured_output=False)
def get_window_state(
    hwnd: int,
    include_text: bool = True,
    include_screenshot: bool | None = None,
    ocr: bool = False,
    max_depth: int = 10,
    max_elements: int = 100,
    max_dim: int = 1440,
    activate: bool = False,
    compact_images: bool = True,
    pointer_mode: Literal["independent", "system"] = "independent",
    view: Literal["auto", "scout", "focus"] = "auto",
    grounding: bool = False,
    goal: Literal["inspect","edit","draw","navigate","test","design","model","sketch","dimension"] | None = None,
    grid: bool = False,
    show_cursor: bool = False,
) -> list[TextContent | ImageContent]:
    """Observe one hwnd. Compact UIA first, optional window image with OCR. Scout caps at 800px, focus at 4096. grounding adds UIA/OCR centers and visual zoom hints on sparse canvases. Use current state_id plus element_id or screenshot_id. Unchanged images reuse pixels with fresh IDs. Setting goal pins the main HWND. Independent pointer by default. Use activate=true for keyboard or system input. System actions yield to external mouse input until explicit resume."""
    safety.check()
    if view != "auto" or grid or grounding or show_cursor:
        if include_screenshot is False:
            raise ValueError("Visual options require a screenshot.")
        include_screenshot = True
    if view == "scout":
        max_dim = min(800, max_dim)
    elif view == "focus":
        max_dim = 4096
    if include_screenshot is False and (not include_text or ocr):
        raise ValueError("Enable screenshots when using OCR or disabling text.")
    if activate:
        safety.check()
        session.discard()
        target = win_core.resolve_window(hwnd=hwnd)
        win_core.check_integrity(target)
        if win_core.user32.GetAncestor(hwnd, 2) != hwnd:
            raise ValueError("Select a top-level window.")
        if not target["is_foreground"] or target["is_minimized"]:
            win_core.focus_window(hwnd)
            safety.log("focus_window", {"hwnd": hwnd})
    return _response(*session.observe(hwnd, goal=goal, include_text=include_text, include_screenshot=include_screenshot,
                         ocr=ocr, max_depth=max_depth, max_elements=max_elements, max_dim=max_dim,
                         compact_images=compact_images, pointer_mode=pointer_mode,
                         grounding=grounding, grid=grid, show_cursor=show_cursor))


@mcp.tool(structured_output=False)
def window_action(
    state_id: str,
    action: str,
    element_id: str | None = None,
    screenshot_id: str | None = None,
    x: float | None = None,
    y: float | None = None,
    x2: float | None = None,
    y2: float | None = None,
    button: str = "left",
    dx: int = 0,
    dy: int = 0,
    duration_ms: int | None = None,
    text: str | None = None,
    keys: list[str] | None = None,
    sequence: list[list[str]] | None = None,
    interval_ms: int = 40,
    settle_ms: int | None = None,
    modifiers: list[str] | None = None,
    click_count: int = 1,
    scroll_x: int = 0,
    scroll_y: int = 0,
    path: list[list[float]] | None = None,
    strokes: list[list[list[float]]] | None = None,
    contacts: list[list[list[float]]] | None = None,
    pressure: int | None = None,
    pointer_mode: Literal["system", "independent"] | None = None,
    compact_images: bool | None = None,
    coord_space: Literal["image", "normalized"] = "image",
    hold_before_ms: int = 0,
) -> list[TextContent | ImageContent]:
    """Use latest state_id. Element actions: invoke, toggle, select, expand, collapse, set_value, focus, scroll_into_view. Focused: type, hotkey, hold_key(keys,duration_ms), key_sequence(sequence of 1–32 chords,interval_ms). Click, double_click, right_click, middle_click, hover, move, hold, scroll by element_id or screenshot_id and x,y. Scroll dx right/dy up in notches or scroll_x right/scroll_y down in units, duration_ms smooths. Drag to x2,y2 via path with optional hold_before_ms (0–2000). Draw with strokes=[[[x,y],[x,y]],...]. Touch uses 1–2 contacts in the same shape and requires prior system mode. Image pixels or normalized 0–1. Check changes and use fresh IDs. On human_intervention, wait for explicit user resume. Never replay."""
    return _response(*session.act(state_id=state_id, action=action, element_id=element_id,
        screenshot_id=screenshot_id, x=x, y=y, x2=x2, y2=y2, button=button, dx=dx, dy=dy,
        duration_ms=duration_ms, text=text, keys=keys, sequence=sequence, interval_ms=interval_ms, settle_ms=settle_ms,
        modifiers=modifiers, click_count=click_count, scroll_x=scroll_x, scroll_y=scroll_y, path=path,
        strokes=strokes, pointer_mode=pointer_mode, compact_images=compact_images, coord_space=coord_space,
        contacts=contacts, pressure=pressure, hold_before_ms=hold_before_ms))


flow = WindowFlow(session, window_action)


@mcp.tool(structured_output=False)
def window_batch(state_id: str, steps: list[dict[str, Any]], screenshot_id: str | None = None,
                 recheck_ms: int = 0):
    """1–16 ordered window_action objects, one window and mode. Supply screenshot_id once for pixels. Step expect supports verify_window checks including region, pixels and value_equals. recheck_ms (0–5000) polls unmet checks per step without replay. Stops on first failure, focus or target drift, or changed image before more pixel input. Returns step reports and the final state. On human_intervention, wait for explicit user resume. No replay."""
    return _response(*flow.batch(state_id, steps, screenshot_id, recheck_ms))


@mcp.tool(structured_output=False)
def verify_window(state_id: str, expect: dict[str,Any], timeout_ms: int = 0):
    """Reobserve without input. Match text, title_contains, element_id, value_contains or value_equals with element_id, focused_element, pixels=changed/unchanged/stable. Optional region=[left,top,width,height] in current image pixels. Stable compares two fresh samples. Poll up to 10000 ms. Use the new state_id."""
    return _response(*flow.verify(state_id, expect, timeout_ms))


@mcp.tool(structured_output=False)
def session_info(clear: bool = False) -> str:
    """Get or clear the live state_id, goal category, main_hwnd, four successful_state_ids (history only) and last eight window handles/PIDs. No titles, keys or typed content."""
    if clear:
        session.forget()
    return _json(session.info())


@mcp.tool(structured_output=False)
def desktop_status() -> str:
    """Return Windows DPI mode, monitors, virtual screen bounds, cursor position, active window, elevation, overlay, and abort status."""
    fg_info = None
    try:
        fg_info = win_core.resolve_window()
    except Exception:
        pass
    cx, cy = win_core.get_cursor_pos()
    return _json(
        {
            "dpi_mode": win_core.DPI_MODE,
            "self_elevated": win_core.is_self_elevated(),
            "virtual_screen": win_core.get_virtual_screen(),
            "monitors": win_core.list_monitors(),
            "cursor": [cx, cy],
            "foreground_window": fg_info,
            "overlay_enabled": overlay.enabled,
            "safety": safety.status(),
            "last_screenshot": screen.last_transform(),
        }
    )


@mcp.tool(structured_output=False)
def list_windows(
    include_minimized: bool = False,
    include_untitled: bool = False,
    include_cloaked: bool = False,
    query: str = "",
    compact: bool = False,
    shell: bool = False,
) -> str:
    """Find windows by title or process. Use compact=true for inexpensive selection. Use shell=true to discover visible taskbars, tray regions, Start and desktop surfaces without clicking."""
    safety.check()
    wins = win_core.shell_windows() if shell else win_core.list_windows(
        include_minimized=include_minimized,
        include_untitled=include_untitled,
        include_cloaked=include_cloaked,
    )
    if query.strip():
        key = query.strip().casefold()
        wins = [win for win in wins if key in win["title"].casefold()
                or key in (win["process"] or "").casefold()]
    if compact:
        fields = ("hwnd", "title", "process", "pid", "is_foreground", "is_minimized",
                  "owner_hwnd", "enabled", "elevated")
        if shell:
            fields += ("shell_role","bounds","region")
        wins = [{key: win[key] for key in fields if key in win} for win in wins]
    return _json({"count": len(wins), "windows": wins})


@mcp.tool(structured_output=False)
def focus_window(
    hwnd: int | None = None,
    title_contains: str | None = None,
    process_contains: str | None = None,
    include_screenshot: bool = False,
) -> list[TextContent | ImageContent]:
    """Restore (if minimized) and bring a target window to the foreground."""
    session.discard()
    safety.check()
    target = win_core.resolve_window(hwnd=hwnd, title_contains=title_contains, process_contains=process_contains)
    win_core.check_integrity(target)
    info = win_core.focus_window(target["hwnd"])
    b = info["bounds"]
    overlay.flash_rect(b["left"], b["top"], b["width"], b["height"], duration_ms=350, label=info["process"] or "focus")
    safety.log("focus_window", {"hwnd": info["hwnd"]})
    return _maybe_shot(include_screenshot, hwnd=info["hwnd"], extra={"window": info})


@mcp.tool(structured_output=False)
def manage_window(
    action: str,
    hwnd: int | None = None,
    title_contains: str | None = None,
    process_contains: str | None = None,
    x: int | None = None,
    y: int | None = None,
    width: int | None = None,
    height: int | None = None,
) -> str:
    """Manage a window: action is one of maximize, minimize, restore, close, move_resize, topmost, untopmost."""
    session.discard()
    safety.check()
    target = win_core.resolve_window(hwnd=hwnd, title_contains=title_contains, process_contains=process_contains)
    win_core.check_integrity(target)
    res = win_core.manage_window(target["hwnd"], action=action, x=x, y=y, width=width, height=height)
    safety.log("manage_window", {"hwnd": target["hwnd"], "op": action})
    return _json({"result": res})


@mcp.tool(structured_output=False)
def launch_app(
    command: str,
    args: list[str] | None = None,
    cwd: str | None = None,
    wait_for_title: str | None = None,
    timeout_s: float = 10.0,
) -> str:
    """Launch a list_apps command, executable, document or URI. Optionally wait for a window title."""
    session.discard()
    safety.check()
    if command.startswith("app:"):
        if args or cwd:
            raise ValueError("AppsFolder commands do not accept args or cwd.")
        res = catalog.launch(command, safety.check)
    else:
        res = win_core.launch_app(command=command, args=args, cwd=cwd)
    safety.log("launch_app", {"mode": res["mode"], "pid": res.get("pid")})
    if wait_for_title:
        deadline = time.monotonic() + max(0.5, min(60.0, timeout_s))
        found = None
        while time.monotonic() < deadline:
            safety.check()
            try:
                found = win_core.resolve_window(title_contains=wait_for_title)
                break
            except ValueError:
                time.sleep(0.2)
        res["window"] = found
    return _json(res)


@mcp.tool(structured_output=False)
def screenshot(
    monitor_index: int | None = None,
    hwnd: int | None = None,
    title_contains: str | None = None,
    region_left: int | None = None,
    region_top: int | None = None,
    region_width: int | None = None,
    region_height: int | None = None,
    max_dim: int = 1600,
    fmt: str = "png",
    quality: int = 85,
    show_cursor: bool = True,
    grid: bool = False,
    grid_step: int = 200,
    save_path: str | None = None,
    view: Literal["auto","scout","focus"] = "auto",
) -> list[TextContent | ImageContent]:
    """Capture one window, region, monitor or the full virtual desktop. Scout caps at 800px. Focus uses native resolution."""
    safety.check()
    if view == "scout":
        max_dim = min(800, max_dim) if max_dim > 0 else 800
    elif view == "focus":
        max_dim = 0
    session.discard()
    region: dict[str, int] | None = None
    extra: dict[str, Any] = {}
    screen.invalidate()
    region_args = (region_left, region_top, region_width, region_height)
    if sum((any(v is not None for v in region_args), hwnd is not None or title_contains is not None,
            monitor_index is not None)) > 1:
        raise ValueError("Choose one capture target.")
    if any(v is not None for v in region_args) and None in region_args:
        raise ValueError("Provide all four region fields.")
    if None not in region_args:
        region = {
            "left": int(region_left),  # type: ignore[arg-type]
            "top": int(region_top),  # type: ignore[arg-type]
            "width": int(region_width),  # type: ignore[arg-type]
            "height": int(region_height),  # type: ignore[arg-type]
        }
    elif hwnd is not None or title_contains is not None:
        win = win_core.resolve_window(hwnd=hwnd, title_contains=title_contains)
        return _window_image(win, {"window": win}, max_dim=max_dim, fmt=fmt, quality=quality,
                             show_cursor=show_cursor, grid=grid, grid_step=grid_step, save_path=save_path)
    return _capture_result(
        region=region,
        monitor_index=monitor_index,
        max_dim=max_dim,
        fmt=fmt,
        quality=quality,
        show_cursor=show_cursor,
        grid=grid,
        grid_step=grid_step,
        save_path=save_path,
        extra=extra,
    )


@mcp.tool(structured_output=False)
def zoom(screenshot_id: str, region: list[int], state_id: str | None = None,
         grid: bool = False, show_cursor: bool = False,
         space: Literal["image","root"] = "image") -> list[TextContent | ImageContent]:
    """Fresh native crop from image [left,top,width,height]. Use current state_id for window input. space=root reads the original scout coordinates with the latest IDs. Omit it only for legacy screenshot images."""
    safety.check()
    if state_id is not None:
        return _response(*session.zoom(state_id,screenshot_id,region,grid,show_cursor,space))
    if space != "image":
        raise ValueError("Root coordinates require a guarded state_id.")
    raw,fmt,tf = screen.zoom(screenshot_id,region,grid,show_cursor)
    return _response({"screenshot": tf},(raw,fmt))


@mcp.tool(structured_output=False)
def ui_tree(
    hwnd: int | None = None,
    title_contains: str | None = None,
    process_contains: str | None = None,
    max_depth: int = 5,
    max_elements: int = 120,
    interactive_only: bool = True,
    include_text: bool = True,
) -> str:
    """Inspect a window's Windows UI Automation tree. Assigns compact element IDs (#e1, #e2, ...) for element_action."""
    session.discard()
    safety.check()
    win = win_core.resolve_window(hwnd=hwnd, title_contains=title_contains, process_contains=process_contains)
    snap = uia.snapshot_tree(
        win["hwnd"],
        max_depth=max_depth,
        max_elements=max_elements,
        interactive_only=interactive_only,
        include_text=include_text,
    )
    snap["window"] = {"hwnd": win["hwnd"], "title": win["title"], "process": win["process"], "elevated": win["elevated"]}
    return _json(snap)


@mcp.tool(structured_output=False)
def find_ui_elements(
    query: str = "",
    control_type: str | None = None,
    automation_id: str | None = None,
    hwnd: int | None = None,
    title_contains: str | None = None,
    process_contains: str | None = None,
    max_results: int = 20,
    max_depth: int = 10,
) -> str:
    """Search a window's UI Automation tree by name/query, control_type (e.g. Button, Edit), or automation_id."""
    session.discard()
    safety.check()
    win = win_core.resolve_window(hwnd=hwnd, title_contains=title_contains, process_contains=process_contains)
    matches = uia.find_elements(
        win["hwnd"],
        query=query,
        control_type=control_type,
        automation_id=automation_id,
        max_results=max_results,
        max_depth=max_depth,
    )
    return _json({"window": {"hwnd": win["hwnd"], "title": win["title"]}, "count": len(matches), "elements": matches})


@mcp.tool(structured_output=False)
def element_action(
    element_id: str,
    action: str = "click",
    text: str | None = None,
    clear: bool = True,
    sensitive: bool = False,
    include_screenshot: bool = False,
) -> list[TextContent | ImageContent]:
    """Act on a UIA element ID from ui_tree/find_ui_elements (click, double_click, right_click, invoke, set_value, type, focus, toggle, expand, collapse, select, scroll_into_view)."""
    session.discard()
    safety.check()
    meta = uia.get_element_meta(element_id)
    win_core.check_integrity(win_core.resolve_window(hwnd=meta["hwnd"]))
    rect = meta.get("rect")
    if rect:
        overlay.flash_rect(
            rect["left"], rect["top"], rect["width"], rect["height"],
            duration_ms=420, label=f"{action} #{element_id.lstrip('#')}",
        )
    try:
        with safety.shared_input():
            res = uia.act(element_id=element_id, action=action, text=text, clear=clear, abort_check=safety.check)
    except HumanIntervention as stop:
        session.forget()
        return _response(stop.report(), None)
    safety.log(
        "element_action",
        {
            "element_id": element_id,
            "op": action,
            "chars": len(text) if text else 0,
        },
    )
    return _maybe_shot(include_screenshot and not sensitive and not meta["is_password"], hwnd=meta.get("hwnd"), extra={"result": res})


@mcp.tool(structured_output=False)
def mouse_action(
    action: str,
    x: float | None = None,
    y: float | None = None,
    x2: float | None = None,
    y2: float | None = None,
    button: str = "left",
    clicks: int = 1,
    dx: int = 0,
    dy: int = 0,
    modifiers: list[str] | None = None,
    coord_space: str = "screen",
    duration_ms: int | None = None,
    include_screenshot: bool = False,
    screenshot_id: str | None = None,
) -> list[TextContent | ImageContent]:
    """Moves the shared Windows cursor. Prefer get_window_state + window_action for the independent mouse or drawing. Supports move, hover, hold, click, double_click, right_click, middle_click, down, up, drag, scroll with coord_space='screen' or 'image'."""
    return _shared_call(_mouse, action, x, y, x2, y2, button, clicks, dx, dy, modifiers, coord_space,
                  duration_ms, include_screenshot, screenshot_id)


def _mouse(action, x=None, y=None, x2=None, y2=None, button="left", clicks=1, dx=0, dy=0,
           modifiers=None, coord_space="screen", duration_ms=None, include_screenshot=False,
           screenshot_id=None, target=None):
    session.discard()
    safety.check()
    act = action.strip().lower()
    px, py = (None, None)
    if (x is None) != (y is None) or (x is None and (screenshot_id or coord_space != "screen")):
        raise ValueError("Provide both x and y for a targeted action.")
    if x is not None and y is not None:
        px, py = screen.map_point(x, y, coord_space=coord_space, screenshot_id=screenshot_id)
    tf = screen.last_transform() if coord_space.strip().lower() == "image" else None
    checked = set()
    def guard(point):
        safety.check()
        hit = win_core.user32.WindowFromPoint(win_core.POINT(*point))
        if not hit:
            raise ValueError("No window at the requested point.")
        if hit not in checked:
            win_core.check_integrity(win_core.resolve_window(hwnd=hit))
            checked.add(hit)
        if target:
            win_core.check_target(target["hwnd"], target["pid"], point)
        if tf and tf.get("hwnd"):
            if win_core.get_window_bounds(tf["hwnd"]) != tf["bounds"]:
                raise ValueError("Window moved since screenshot.")
            win_core.check_target(tf["hwnd"], tf["pid"], point)

    if px is None and act in ("move", "hover", "drag"):
        raise ValueError("Provide x and y for a move or drag.")
    start = (px, py) if px is not None else win_core.get_cursor_pos()
    if act in ("up", "down"):
        if modifiers:
            raise ValueError("Use a single hold or drag action with modifiers.")
        def reposition():
            guard(start)
            if px is not None:
                win_core.move_mouse(*start, abort_check=lambda: guard(start))
        if act == "up":
            try:
                reposition()
            finally:
                win_core.mouse_button_event(button, "up")
        else:
            reposition()
            win_core.mouse_button_event(button, "down", lambda: guard(start))
        res = {"action": act, "button": button}
    elif act in ACTIONS - {"draw"}:
        points = [start]
        if act == "drag":
            if x2 is None or y2 is None:
                raise ValueError("Provide x2 and y2 for drag.")
            points.append(screen.map_point(x2, y2, coord_space=coord_space, screenshot_id=screenshot_id))
        gesture = Gesture.parse(act, button, clicks, modifiers, dx, dy, 0, 0, duration_ms)
        gesture.perform(points, guard)
        overlay.flash_point(*points[-1], label=gesture.kind, duration_ms=280)
        res = {"action": act, "button": gesture.button}
        if gesture.kind == "click":
            res["clicks"] = gesture.count
        if act == "scroll":
            res.update(dx=dx, dy=dy)
        if act == "drag":
            res.update({"from": start, "to": points[-1]})
    else:
        raise ValueError("Unknown mouse action.")
    res["cursor"] = list(win_core.get_cursor_pos())
    safety.log("mouse_action", res)
    return _maybe_shot(include_screenshot, hwnd=tf.get("hwnd") if tf else None, extra=res)


@mcp.tool(structured_output=False)
def keyboard_type(
    text: str,
    method: str = "unicode",
    interval_ms: int = 0,
    sensitive: bool = False,
    include_screenshot: bool = False,
) -> list[TextContent | ImageContent]:
    """Type text into the focused control using Unicode SendInput (default) or clipboard paste (restores prior text clipboard)."""
    session.discard()
    safety.check()
    m = method.strip().lower()
    target = win_core.resolve_window()
    chars = _type_into(target, text, m, interval_ms, sensitive)
    safety.log("keyboard_type", {"method": m, "chars": chars})
    return _maybe_shot(include_screenshot and not sensitive, hwnd=target["hwnd"], extra={"typed_chars": chars, "method": m})


def _type_into(target, text, m, interval_ms, sensitive):
    win_core.check_integrity(target)
    def check():
        safety.check()
        win_core.check_target(target["hwnd"], target["pid"])
    check()
    focus = uia.focus_token(target["hwnd"])
    if not focus:
        raise ValueError("Cannot verify an unprotected focused control.")
    def type_check():
        check()
        if uia.focus_token(target["hwnd"]) != focus:
            raise ValueError("Text focus changed.")
        check()
    if m == "clipboard":
        if sensitive:
            raise ValueError("Use Unicode input for sensitive text.")
        win_core.paste_plain_text(text, type_check)
        chars = len(text)
    elif m == "unicode":
        chars = win_core.type_unicode_text(text, interval_ms=interval_ms, abort_check=type_check,
                                          chunk_size=1 if interval_ms else 24)
    else:
        raise ValueError(f"Unsupported method: {m!r} (expected 'unicode' or 'clipboard')")
    return chars


@mcp.tool(structured_output=False)
def keyboard_hotkey(
    keys: list[str],
    repeat: int = 1,
    include_screenshot: bool = False,
) -> list[TextContent | ImageContent]:
    """Press a single key (e.g. ['enter']) or chord (e.g. ['ctrl', 'shift', 's']), safely releasing all modifiers."""
    session.discard()
    safety.check()
    target = win_core.resolve_window()
    win_core.check_integrity(target)
    def check():
        safety.check()
        win_core.check_target(target["hwnd"], target["pid"])
    times = max(1, min(20, int(repeat)))
    for i in range(times):
        safety.check()
        win_core.press_hotkey(keys, on_self_esc=safety.mark_self_esc, abort_check=check)
        if i + 1 < times:
            time.sleep(0.06)
    safety.log("keyboard_hotkey", {"key_count": len(keys), "repeat": times})
    return _maybe_shot(include_screenshot, hwnd=target["hwnd"], extra={"keys": keys, "repeat": times})


@mcp.tool(structured_output=False)
def clipboard(action: str = "get", text: str | None = None, sensitive: bool = False) -> str:
    """Read ('get') or write ('set') Unicode text on the Windows clipboard."""
    session.discard()
    act = action.strip().lower()
    if act == "get":
        val = win_core.clipboard_get()
        return _json({"action": "get", "length": len(val), "text": val})
    if act == "set":
        safety.check()
        if text is None:
            raise ValueError("text is required when action='set'")
        win_core.clipboard_set(text)
        safety.log("clipboard_set", {"length": len(text)})
        return _json({"action": "set", "length": len(text)})
    raise ValueError(f"Unsupported clipboard action: {action!r}")


@mcp.tool(structured_output=False)
def wait_for(
    seconds: float = 0.0,
    window_title: str | None = None,
    element_query: str | None = None,
    hwnd: int | None = None,
    control_type: str | None = None,
    timeout_s: float = 10.0,
) -> str:
    """Wait a fixed duration, or poll until a window title or UIA element appears."""
    session.discard()
    safety.check()
    seconds = min(seconds, 60.0)
    if seconds > 0 and not window_title and not element_query:
        end = time.monotonic() + min(60.0, float(seconds))
        while time.monotonic() < end:
            safety.check()
            time.sleep(min(0.1, max(0.01, end - time.monotonic())))
        return _json({"waited_seconds": round(float(seconds), 3)})

    if not window_title and not element_query:
        raise ValueError("Provide a positive duration, a window title or an element query.")
    deadline = time.monotonic() + max(0.5, min(60.0, float(timeout_s)))
    while time.monotonic() < deadline:
        safety.check()
        if window_title and not element_query:
            try:
                win = win_core.resolve_window(title_contains=window_title)
                return _json({"matched": "window", "window": win})
            except ValueError:
                pass
        elif element_query:
            try:
                win = win_core.resolve_window(hwnd=hwnd, title_contains=window_title)
                els = uia.find_elements(win["hwnd"], query=element_query, control_type=control_type, max_results=5)
                if els:
                    return _json({"matched": "element", "window": {"hwnd": win["hwnd"], "title": win["title"]}, "elements": els})
            except ValueError:
                pass
        time.sleep(0.2)
    return _json({"matched": None, "timed_out": True, "timeout_s": timeout_s})


@mcp.tool(structured_output=False)
def run_actions(steps: list[dict[str, Any]], include_screenshot: bool = True) -> list[TextContent | ImageContent]:
    """Legacy shared input. Prefer window_batch for guarded steps. Stops on error or abort.
    Supported step types: click, double_click, right_click, move, scroll, drag, type, hotkey,
    element_action, focus_window, wait.
    """
    return _shared_call(_run_actions, steps, include_screenshot)


def _run_actions(steps, include_screenshot):
    session.discard()
    safety.check()
    if not 1 <= len(steps) <= 50:
        raise ValueError("Use a batch of 1 to 50 steps.")
    target = win_core.resolve_window()
    win_core.check_integrity(target)
    results = []
    include_screenshot = include_screenshot and not any(step.get("sensitive") for step in steps)

    def check():
        safety.check()
        win_core.check_target(target["hwnd"], target["pid"])

    for idx, step in enumerate(steps):
        safety.check()
        kind = str(step.get("type", "")).strip().lower()
        result = {"step": idx, "type": kind, "ok": True}
        try:
            if kind == "focus_window":
                selected = win_core.resolve_window(hwnd=step.get("hwnd"), title_contains=step.get("title_contains"),
                                                   process_contains=step.get("process_contains"))
                win_core.check_integrity(selected)
                target = win_core.focus_window(selected["hwnd"])
                result["hwnd"] = target["hwnd"]
            elif kind == "wait":
                dur = min(30, max(0, float(step.get("seconds", .3))))
                if dur:
                    wait_for(seconds=dur)
                result["seconds"] = dur
            else:
                check()
                if kind in ("click", "double_click", "right_click", "move", "scroll", "drag"):
                    args = {k: v for k, v in step.items() if k in (
                        "x", "y", "x2", "y2", "button", "clicks", "dx", "dy", "modifiers",
                        "coord_space", "duration_ms", "screenshot_id")}
                    if kind != "scroll" and ("x" not in args or "y" not in args):
                        raise ValueError("Batch pointer action needs x and y.")
                    if kind == "move":
                        args.setdefault("duration_ms", 0)
                    reply = _mouse(kind, target=target, **args)
                    result.update(json.loads(reply[0].text))
                elif kind == "type":
                    result["chars"] = _type_into(target,str(step["text"]),"unicode",
                                                   int(step.get("interval_ms",0)),True)
                elif kind == "hotkey":
                    win_core.press_hotkey(step["keys"], on_self_esc=safety.mark_self_esc, abort_check=check)
                elif kind == "element_action":
                    eid = str(step["element_id"])
                    meta = uia.get_element_meta(eid)
                    if meta["hwnd"] != target["hwnd"]:
                        raise ValueError("Element belongs to a different window.")
                    if meta["is_password"]:
                        raise ValueError("Manual input required for a password control.")
                    result["result"] = uia.act(eid, str(step.get("action", "click")), text=step.get("text"),
                                               clear=bool(step.get("clear", True)), abort_check=check, strict=True)
                else:
                    raise ValueError("Unsupported batch step.")
            results.append(result)
        except Exception as exc:
            safety.check()
            results.append({"step": idx, "type": kind, "ok": False, "error": str(exc)})
            safety.log("run_actions", {"completed": idx, "error": type(exc).__name__})
            return _maybe_shot(include_screenshot, hwnd=target["hwnd"],
                               extra={"ok": False, "stopped_at": idx, "results": results})
    safety.check()
    safety.log("run_actions", {"completed": len(results), "ok": True})
    return _maybe_shot(include_screenshot, hwnd=target["hwnd"], extra={"ok": True, "results": results})


@mcp.tool(structured_output=False)
def highlight(
    left: int,
    top: int,
    width: int,
    height: int,
    label: str = "",
    color: str = "#00A8FF",
    duration_ms: int = 1500,
) -> str:
    """Draw a temporary click-through highlight box and optional label on screen (without clicking)."""
    safety.check()
    if not overlay.enabled:
        return _json({"shown": False, "reason": "overlay_disabled"})
    overlay.flash_rect(left, top, width, height, duration_ms=duration_ms, color=color, label=label, border=4)
    return _json({"shown": True, "rect": [left, top, width, height], "label": label, "duration_ms": duration_ms})


@mcp.tool(structured_output=False)
def control_state(
    action: str = "status",
    overlay_enabled: bool | None = None,
    log_limit: int = 20,
) -> str:
    """Inspect/manage emergency stop, human_intervention, overlay visibility and logs (status, resume, pause, set_overlay, logs). Resume only at the user’s request, then obtain fresh state."""
    act = action.strip().lower()
    if act in ("resume", "pause"):
        session.forget()
    if act == "resume":
        safety.resume()
    elif act == "pause":
        safety.trigger_abort("Paused via control_state")
    elif act == "set_overlay":
        if overlay_enabled is None:
            raise ValueError("overlay_enabled is required for set_overlay")
        overlay.set_enabled(overlay_enabled)
    elif act == "logs":
        return _json({"logs": safety.recent_logs(log_limit), "log_path": safety.status()["log_path"]})
    elif act != "status":
        raise ValueError(f"Unsupported action: {action!r}")
    return _json({"safety": safety.status(), "overlay_enabled": overlay.enabled})


if __name__ == "__main__":
    try:
        mcp.run(transport="stdio")
    finally:
        atexit.unregister(_cleanup)
        _cleanup()
