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
import dialogs
import labels
import navigation
from desktop_mouse import DesktopMouse, Space, VisualCheck, cursor_crop, live_info
from delivery import Output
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
    output=None, grid_space="screen",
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
        save_path=save_path, grid_space=grid_space,
    )
    meta = dict(extra or {})
    meta["screenshot"] = tf
    return _response(meta, (raw, out_fmt), output)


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


def _response(data, image, output=None):
    if output:
        data,image = output.deliver(data, image, session)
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


def _window_image(win, extra, output=None, **options):
    img, box, _ = capture_window(win)
    raw, fmt, tf = screen.encode(img, box["left"], box["top"], window=win, **options)
    return _response({**(extra or {}), "screenshot": tf}, (raw, fmt), output)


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
    ttl_s: int = 120,
    save_to: str | None = None,
    include_image: bool = True,
    grid_space: Literal["screen","image"] = "screen",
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
    """Observe one hwnd. Compact UIA first, optional window image with OCR. Scout caps at 800px, focus at 4096. grounding adds UIA/OCR centers and visual zoom hints on sparse canvases. Use current state_id plus element_id or screenshot_id. Use ttl_s=1–300 (default 120). include_image=false suppresses image bytes. save_to exports a new absolute PNG. Setting goal pins the main HWND. Independent pointer by default. Use activate=true for keyboard or system input. System actions yield to external mouse input until explicit resume."""
    safety.check()
    if not 1 <= ttl_s <= 300:
        raise ValueError("ttl_s must be 1–300.")
    output = Output(save_to,include_image)
    if view != "auto" or grid or grounding or show_cursor or save_to:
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
        if target["enabled"] and (not target["is_foreground"] or target["is_minimized"]):
            win_core.focus_window(hwnd)
            safety.log("focus_window", {"hwnd": hwnd})
    return _response(*session.observe(hwnd, ttl_s=ttl_s, goal=goal, omit_pixels=not include_image and not save_to, include_text=include_text, include_screenshot=include_screenshot,
                         ocr=ocr, max_depth=max_depth, max_elements=max_elements, max_dim=max_dim,
                         compact_images=compact_images, pointer_mode=pointer_mode,
                         grounding=grounding, grid=grid, grid_space=grid_space, show_cursor=show_cursor), output)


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
    coord_space: Literal["image", "normalized", "root"] = "image",
    hold_before_ms: int = 0,
    expect_close: bool = False,
    wait_exit_ms: int = 100,
    value: str | None = None,
    wait_stable_ms: int = 0,
    ignore_hover_change: bool = False,
    restore_cursor: bool = False,
    input_kind: Literal["text","shortcut"] = "text",
    region: list[int] | None = None,
    exact: bool = True,
    match_index: int | None = None,
    offset_x: int = 0,
    offset_y: int = 0,
    save_to: str | None = None,
    include_image: bool = True,
    observe_region: list[int] | None = None,
    changed_region_crop: bool = False,
) -> list[TextContent | ImageContent]:
    """Use latest state_id. Invoke, toggle, select, expand, collapse, focus, scroll_into_view or set_value(text or value) by element_id. Type, hotkey, hold_key and key_sequence require safe focus. input_kind=shortcut allows selected hotkeys without a tree. Click, hover, move, hold, scroll, drag, draw or touch using observed image coordinates, normalized 0–1 or root inside the crop. click_text and hover_text use unique current OCR labels. Optional settle_ms after input, wait_stable_ms and observe_region. Use close or expect_close=true for intended closure. Inspect changes and child_modal_hwnd. On human_intervention wait for explicit user resume. Never replay."""
    options = locals().copy()
    output = Output(options.pop("save_to"), options.pop("include_image"), options.pop("observe_region"),
                    options.pop("changed_region_crop"), session.require(state_id))
    return _with_output(output, session.act, **options)


def _with_output(output, operation, *args, **options):
    # Apply to this call only. Never export a later unrelated frame or reuse a hidden image.
    obs = session.last
    if output.force:
        obs.options["force_output"] = True
    elif not output.send:
        obs.options["omit_pixels"] = True
    try:
        return _response(*operation(*args, **options), output)
    finally:
        obs.options.pop("force_output",None)
        obs.options.pop("omit_pixels",None)


flow = WindowFlow(session, window_action)


def _file_action(state_id, path, saving, submit):
    obs = session.require(state_id)
    args = session,flow.schema,state_id,path,saving,submit
    if obs.options["pointer_mode"] == "system":
        return _shared_call(dialogs.file_action,*args)
    return _response(*dialogs.file_action(*args))


@mcp.tool(structured_output=False)
def file_dialog_save(state_id: str, path: str, confirm_overwrite: bool = False, submit: bool = False):
    """Stage and read back an absolute filename in a foreground common Save dialog. Explicit submit only for a new path with extension. Never confirms overwrite."""
    if confirm_overwrite:
        raise ValueError("Automatic overwrite is disabled. Leave the replacement decision to the user.")
    return _file_action(state_id,path,True,submit)


@mcp.tool(structured_output=False)
def file_dialog_open(state_id: str, path: str, submit: bool = False):
    """Stage and verify an existing local file path in a foreground common Open dialog. Set submit=true only when opening is authorized."""
    return _file_action(state_id,path,False,submit)


@mcp.tool(structured_output=False)
def ocr_find(state_id: str, text: str, region: list[int] | None = None,
             exact: bool = True, match_index: int | None = None) -> str:
    """Search cached visible OCR from get_window_state(ocr=true). Case-insensitive word spans, image centers, zero-based match_index. Does not consume the state."""
    obs = session.require(state_id)
    matches = labels.find(obs, text, region, exact, match_index)
    return _json(dict(count=len(matches), matches=matches[:100], screenshot_id=obs.transform["id"],
                      truncated=len(matches)>100))


@mcp.tool(structured_output=False)
def viewport_action(
    state_id: str, screenshot_id: str, profile: navigation.Profile, action: navigation.Action,
    region: list[int], x: float, y: float,
    x2: float | None = None, y2: float | None = None, path: list[list[float]] | None = None,
    ticks: int = 0, duration_ms: int = 300, timeout_ms: int = 1400,
    restore_cursor: bool = False, include_image: bool = True,
):
    """Orbit, pan, zoom or select (one left click at x,y) in a 3D viewport. Requires foreground get_window_state with pointer_mode=system and screenshot. Profile selects a known navigation keymap. Use a measured region=[left,top,width,height] and full current image pixels. Drag from x,y to x2,y2 for orbit, pan or Unreal zoom. Other zoom takes signed wheel ticks (+up). Returns a crop and evidence of visible change and settling only. Inspect results before further input. Never replay automatically."""
    args = locals().copy()
    send = args.pop("include_image")
    output = Output(None,send,region if send else None,False,session.require(state_id))
    return _with_output(output,navigation.navigate,session,**args)


@mcp.tool(structured_output=False)
def window_batch(state_id: str, steps: list[dict[str, Any]], screenshot_id: str | None = None,
                 recheck_ms: int = 0, observe_region: list[int] | None = None,
                 changed_region_crop: bool = False, include_image: bool = True, save_to: str | None = None):
    """1–16 ordered window_action objects, one window and mode. Supply screenshot_id once for coordinates. With ocr=true use click_text, wait_for_text(text,timeout_ms), then click_text on a fresh label. Step expect supports verify_window checks including region, pixels and value_equals. recheck_ms (0–5000) polls unmet checks per step without replay. Stops on first failure, focus or target drift, or changed image before more pixel input. Returns step reports and the final state. On human_intervention, wait for explicit user resume. No replay."""
    output = Output(save_to,include_image,observe_region,changed_region_crop,session.require(state_id))
    return _with_output(output,flow.batch,state_id,steps,screenshot_id,recheck_ms)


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
            **win_core.pointer_status(),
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
    process: str | None = None,
    exclude_process: str | None = None,
    pid: int | None = None,
) -> str:
    """Find windows by title or process substring. Narrow with exact process, exclude_process and pid. Use compact=true for inexpensive selection. Use shell=true to discover visible taskbars, tray regions, Start and desktop surfaces without clicking."""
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
    if process:
        wins = [w for w in wins if (w["process"] or "").casefold() == process.casefold()]
    if exclude_process:
        wins = [w for w in wins if (w["process"] or "").casefold() != exclude_process.casefold()]
    if pid is not None:
        wins = [w for w in wins if w["pid"] == pid]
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
    wait_exit_ms: int = 100,
) -> str:
    """Maximize, minimize, restore, close, move_resize, topmost or untopmost. Close posts WM_CLOSE and reports window, process and modal outcomes after up to wait_exit_ms."""
    session.discard()
    safety.check()
    target = win_core.resolve_window(hwnd=hwnd, title_contains=title_contains, process_contains=process_contains)
    win_core.check_integrity(target)
    if action.strip().lower() == "close":
        res = win_core.request_close(target,wait_exit_ms,safety.check)
    else:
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
    env: dict[str,str] | None = None,
    detach: bool = False,
    return_state: bool = False,
) -> str:
    """Launch an app or document. Executables accept env and detach. wait_for_title narrows matches. return_state=true waits for one PID-matched window and returns compact state when available."""
    session.discard()
    safety.check()
    wait = bool(wait_for_title or return_state)
    before = {w["hwnd"] for w in win_core.list_windows(include_minimized=True)} if wait else set()
    if command.startswith("app:"):
        if args or cwd or env is not None or detach:
            raise ValueError("AppsFolder commands do not accept args, cwd, env or detach.")
        res = catalog.launch(command, safety.check)
    else:
        res = win_core.launch_app(command=command, args=args, cwd=cwd, env=env, detach=detach)
    safety.log("launch_app", {"mode": res["mode"], "pid": res.get("pid")})
    if wait:
        deadline = time.monotonic() + max(0.5, min(60.0, timeout_s))
        found = None
        title = (wait_for_title or "").casefold()
        while time.monotonic() < deadline:
            safety.check()
            candidates = [w for w in win_core.list_windows() if title in w["title"].casefold()
                          and not w["owner_hwnd"]]
            same = [w for w in candidates if w["pid"] == res["pid"]]
            # AppsFolder and launcher stubs may forward to another process.
            fresh = [w for w in candidates if w["hwnd"] not in before] if title else []
            choices = same or fresh
            if len(choices) == 1:
                found = choices[0]
                res.update(hwnd=found["hwnd"], window_pid=found["pid"], matched_by="pid" if same else "new_title")
                break
            time.sleep(.12)
        res["window"] = found
        if return_state and found and same:
            try:
                data,_ = session.observe(found["hwnd"], include_text=True, include_screenshot=False,
                    ocr=False, max_depth=10, max_elements=100, max_dim=1440, compact_images=True)
                if data["window"]["pid"] != res["pid"]:
                    session.discard()
                    raise ValueError("Launch target changed.")
                res.update(data)
            except Exception as exc:
                res.update(observation_error=type(exc).__name__, next="Launch dispatched. Inspect the window before continuing.")
        elif return_state:
            res["next"] = "No unique PID match. Check list_windows and observe the intended target. Do not relaunch."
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
    save_to: str | None = None,
    include_image: bool = True,
    grid_space: Literal["screen","image"] = "screen",
) -> list[TextContent | ImageContent]:
    """Capture one window, region, monitor or desktop. save_to writes a new absolute PNG. include_image=false suppresses returned bytes. Scout caps at 800px. Focus uses native resolution."""
    safety.check()
    if save_to is not None and (save_path is not None or fmt.lower() != "png"):
        raise ValueError("save_to requires PNG and cannot be combined with save_path.")
    output = Output(save_to,include_image)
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
                             show_cursor=show_cursor, grid=grid, grid_step=grid_step, save_path=save_path,
                             output=output, grid_space=grid_space)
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
        extra=extra, output=output, grid_space=grid_space,
    )


@mcp.tool(structured_output=False)
def zoom(screenshot_id: str, region: list[int], state_id: str | None = None,
         grid: bool = False, show_cursor: bool = False,
         space: Literal["image","root"] = "image", grid_space: Literal["screen","image"] = "screen",
         save_to: str | None = None, include_image: bool = True) -> list[TextContent | ImageContent]:
    """Fresh native crop from image [left,top,width,height]. parent_bbox_in_root maps the view back to the original. grid_space=image labels local pixels. Use current state_id for window input. space=root reads the original scout coordinates with the latest IDs. Omit it only for legacy screenshot images."""
    safety.check()
    output = Output(save_to,include_image)
    if state_id is not None:
        session.require(state_id)
        return _with_output(output,session.zoom,state_id,screenshot_id,region,grid,show_cursor,space,grid_space)
    if space != "image":
        raise ValueError("Root coordinates require a guarded state_id.")
    raw,fmt,tf = screen.zoom(screenshot_id,region,grid,show_cursor,grid_space)
    return _response({"screenshot": tf},(raw,fmt),output)


@mcp.tool(structured_output=False)
def capture_burst(hwnd: int, count: int = 4, interval_ms: int = 400, layout: Literal["grid"] = "grid",
                  max_dim: int = 640, save_to: str | None = None, include_image: bool = True):
    """Collect 2–9 sequential window samples into one inspection-only PNG. Returns actual sample times. No input coordinates."""
    import io
    import math
    from PIL import Image
    from pointer import _wait
    if not 2 <= count <= 9 or not 50 <= interval_ms <= 2000 or not 160 <= max_dim <= 1024:
        raise ValueError("Use count 2–9, interval_ms 50–2000 and max_dim 160–1024.")
    safety.check()
    output = Output(save_to,include_image)
    win = win_core.resolve_window(hwnd=hwnd)
    win_core.check_integrity(win)
    if win_core.user32.GetAncestor(hwnd,2) != hwnd:
        raise ValueError("Choose a top-level window.")
    session.discard()
    screen.invalidate()
    cols = math.ceil(math.sqrt(count))
    times = []
    start = time.perf_counter()
    for i in range(count):
        _wait(start + i*interval_ms/1000 - time.perf_counter(),safety.check)
        now = win_core.resolve_window(hwnd=hwnd)
        if any(win[k] != now[k] for k in ("class_name","pid","title","bounds","enabled")):
            raise ValueError("Burst target changed. Reobserve.")
        times.append(round((time.perf_counter()-start)*1000))
        frame,_,_ = capture_window(now)
        frame.thumbnail((max_dim,max_dim),Image.Resampling.LANCZOS)
        if not i:
            w,h = frame.size
            sheet = Image.new("RGB",(cols*w,math.ceil(count/cols)*h))
        if frame.size != (w,h):
            raise ValueError("Burst frame size changed.")
        sheet.paste(frame,((i%cols)*w,(i//cols)*h))
    safety.check()
    buf = io.BytesIO()
    sheet.save(buf,format="PNG",compress_level=3)
    tf = dict(img_width=sheet.width,img_height=sheet.height,format="png",source="contact_sheet")
    return _response(dict(count=count,columns=cols,sample_ms=times,screenshot=tf), (buf.getvalue(),"png"),output)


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
def desktop_mouse(
    steps: list[dict[str, Any]] | None = None,
    coord_space: Space | None = None,
    screenshot_id: str | None = None,
    include_screenshot: bool | None = None,
    region: list[int] | None = None,
    max_dim: int = 1440,
    grid: bool = False,
    settle_ms: int = 70,
    restore_cursor: bool = False,
    keep_down_ms: int = 0,
    around_cursor: int | None = None,
    wait_for: Literal["change", "stable", "change_and_stable"] | None = None,
    timeout_ms: int = 1200,
) -> list[TextContent | ImageContent]:
    """Freeform shared Windows mouse across apps, menus and window borders. Omit steps to see the desktop. Pass screenshot.id as screenshot_id for image pixels, else physical screen. Step coord_space can be relative (from step start) or normalized (0–1 image). Steps use action, x,y and optional target_hwnd. Use move/hover, click, double_click, right_click, middle_click, hold, down, up, scroll, drag to x2,y2 with optional drop_hwnd, draw with strokes=[[[x,y],...]], key_down/key_up (key=ctrl, shift or alt), wait(duration_ms) or release. Button left/right/middle/x1/x2. Optional duration_ms, modifiers, click_count, dx/dy notches or scroll_x/scroll_y units. For a Space drag use modifiers=["space"] and foreground target_hwnd. Use path=[[x,y],...] on move, drag or up. Optional curve=cubic uses two controls then endpoint per segment, including draw. For split drags set keep_down_ms=100–30000 on down, steer with move, finish with up before expiry. For pixels use include_screenshot=true, around_cursor=320 or physical region=[left,top,width,height]. With region use wait_for=change_and_stable for delayed feedback. Stop on takeover or timeout. Never replay."""
    safety.check()
    if not 320 <= max_dim <= 4096 or not 0 <= settle_ms <= 5000:
        raise ValueError("Use max_dim 320–4096 and settle_ms 0–5000.")
    area = None
    if region is not None:
        if len(region)!=4 or min(region[2:])<1:
            raise ValueError("region requires physical [left,top,width,height].")
        area = dict(zip(("left","top","width","height"),region))
        vs = win_core.get_virtual_screen()
        if (region[0]<vs["left"] or region[1]<vs["top"] or
                region[0]+region[2]>vs["right"] or region[1]+region[3]>vs["bottom"]):
            raise ValueError("region outside the virtual desktop.")
    observe = steps is None
    if around_cursor is not None and (area or not 64 <= around_cursor <= 2048):
        raise ValueError("Use around_cursor 64–2048 without region.")
    if wait_for and (observe or not area or min(region[2:]) < 24 or not 200 <= timeout_ms <= 5000):
        raise ValueError("wait_for needs steps, a physical region at least 24x24 and timeout_ms 200–5000.")
    if observe and (keep_down_ms or restore_cursor or screenshot_id is not None):
        raise ValueError("Use steps for input options. Omit screenshot_id for a new observation.")
    capture = observe if include_screenshot is None else include_screenshot
    if grid or around_cursor or (area and not (wait_for and include_screenshot is False)):
        if include_screenshot is False:
            raise ValueError("grid and crops require a screenshot.")
        capture = True
    visual = VisualCheck(area, wait_for, timeout_ms) if wait_for else None
    data = {"ok":True} if observe else DesktopMouse(session).run(
        steps,coord_space,screenshot_id,keep_down_ms,restore_cursor,visual)
    if data.get("paused"):
        return _response(data,None)
    image = None
    try:
        if capture:
            if not observe and not visual:
                from pointer import _wait
                _wait(settle_ms/1000, safety.check)
            session.discard()
            try:
                if around_cursor:
                    area = cursor_crop(around_cursor)
                opts = dict(max_dim=max_dim, show_cursor=True, grid=grid, grid_space="image")
                if visual and data["ok"] and not restore_cursor:
                    raw,fmt,tf = screen.encode(visual.frame, area["left"], area["top"], **opts)
                else:
                    raw,fmt,tf = screen.capture(region=area, **opts)
            except Exception as exc:
                screen.invalidate()
                win_core.release_all_modifiers_and_buttons()
                if observe:
                    raise
                data.update(ok=False, capture_error=type(exc).__name__,
                            next="Reobserve the desktop. Do not replay input.")
            else:
                data.update(screenshot=tf, cursor_image=screen.image_point(tf, *tf["cursor_screen"]))
                image = (raw, fmt)
        # A bounded press is still monitored while the image is encoded.
        # Return the remaining time at delivery and discard pixels after takeover.
        data.update(live_info())
        safety.check()
    except HumanIntervention as stop:
        session.forget()
        return _response(dict(stop.report(), completed=data.get("completed", 0)), None)
    return _response(data, image)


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
    path: list[list[float]] | None = None,
    strokes: list[list[list[float]]] | None = None,
    scroll_x: int = 0,
    scroll_y: int = 0,
    hold_before_ms: int = 0,
    restore_cursor: bool = False,
) -> list[TextContent | ImageContent]:
    """One shared mouse move, hover, hold, click, double_click, right_click, middle_click, down, up, drag, draw or scroll. Use desktop_mouse for full freeform sequences across apps. Path, strokes, relative or normalized motion and raw wheel units use the desktop engine. Independent pointer uses window_action."""
    space = coord_space.strip().lower()
    if (path is not None or strokes is not None or action.strip().lower()=="draw"
            or scroll_x or scroll_y or hold_before_ms or restore_cursor or space in ("relative","normalized")):
        step = dict(action=action,button=button)
        values = dict(x=x,y=y,x2=x2,y2=y2,path=path,strokes=strokes,modifiers=modifiers,
                      duration_ms=duration_ms,hold_before_ms=hold_before_ms or None,
                      click_count=clicks if clicks!=1 else None,dx=dx or None,dy=dy or None,
                      scroll_x=scroll_x or None,scroll_y=scroll_y or None)
        step.update({k:v for k,v in values.items() if v is not None})
        if screenshot_id and space=="screen":
            raise ValueError("Use image or normalized coordinates with a desktop screenshot_id.")
        # Legacy down/move/up may cross calls. Preserve that composition for
        # paths and relative motion, with the same bounded idle hold.
        held = set(win_core.pointer_status()["held_buttons"])
        if action.strip().lower()=="down":
            held.add(button.lower())
        elif action.strip().lower()=="up":
            held.discard(button.lower())
        return desktop_mouse(steps=[step], coord_space=space, screenshot_id=screenshot_id,
                             include_screenshot=include_screenshot, restore_cursor=restore_cursor,
                             keep_down_ms=30000 if held else 0)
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
            dialogs.guard(win_core.user32.GetAncestor(hit, 2))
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
        dialogs.guard(target["hwnd"])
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
        dialogs.guard(target["hwnd"])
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
        dialogs.guard(target["hwnd"])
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
    return _json({"safety": safety.status(), "overlay_enabled": overlay.enabled, **win_core.pointer_status()})


if __name__ == "__main__":
    try:
        mcp.run(transport="stdio")
    finally:
        atexit.unregister(_cleanup)
        _cleanup()
