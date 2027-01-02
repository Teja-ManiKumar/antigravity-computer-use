"""Guarded 3D viewport gestures. A visible change never certifies model geometry."""

from __future__ import annotations

import math
import time
from typing import Literal

from PIL import ImageChops
import win32gui as gui

import dialogs
import win_core as win
from pointer import Gesture, _wait
from safety import EmergencyStopError, HumanIntervention
from screen_engine import ScreenEngine
from window_capture import capture_window
from window_flow import check_target, same_view, InterruptedTarget
from window_session import _preview

Profile = Literal["blender", "unreal", "onshape", "solidworks", "fusion360", "siemens_nx", "solid_edge"]
Action = Literal["orbit", "pan", "zoom", "select"]

# Explicit keymap choice. Never infer a mapping from the process name.
# An empty zoom binding uses signed wheel notches, independent of inversion preferences.
BINDINGS = {
    "blender": ("middle", "shift+middle", ""),
    "unreal": ("alt+left", "alt+middle", "alt+right"),
    "onshape": ("right", "middle", ""),
    "solidworks": ("middle", "ctrl+middle", ""),
    "fusion360": ("shift+middle", "middle", ""),
    "siemens_nx": ("middle", "shift+middle", ""),
    "solid_edge": ("middle", "shift+middle", ""),
}


def plan(obs, screenshot_id, profile, action, region, x, y, x2, y2, path, ticks, duration_ms):
    tf = obs.transform
    if not tf or tf["id"] != screenshot_id or obs.preview is None:
        raise ValueError("Use the current window screenshot_id.")
    if obs.options["pointer_mode"] != "system" or not obs.window["is_foreground"]:
        raise ValueError("Viewport input requires a foreground observation with pointer_mode=system.")
    if win.pointer_status()["held_buttons"]:
        raise ValueError("Finish the current mouse hold before navigation.")
    ScreenEngine.crop_box(tf, region)
    l, t, w, h = region
    if min(w, h) < 48:
        raise ValueError("Choose a visible viewport at least 48 image pixels on each side.")
    binding = (
        "left" if action == "select" else BINDINGS[profile][("orbit", "pan", "zoom").index(action)]
    )
    points = [[x, y]]
    if action == "select":
        if x2 is not None or y2 is not None or path is not None or ticks:
            raise ValueError("Select takes only one x,y position.")
        gesture = Gesture.parse("click", "left", 1, [], 0, 0, 0, 0, 40)
    elif binding:
        if x2 is None or y2 is None or ticks:
            raise ValueError("Drag requires x2 and y2, without ticks.")
        if len(path or []) > 128:
            raise ValueError("Use at most 128 intermediate points.")
        points.extend(path or [])
        points.append([x2, y2])
        *mods, button = binding.split("+")
        gesture = Gesture.parse("drag", button, 1, mods, 0, 0, 0, 0, duration_ms, 45)
    else:
        if x2 is not None or y2 is not None or path is not None or not 1 <= abs(ticks) <= 12:
            raise ValueError("Wheel zoom requires signed ticks in ±1–12 and no path or endpoint.")
        # Whole detents matter for applications which discard fractional wheel input.
        gesture = Gesture.parse("scroll", "left", 1, [], 0, ticks, 0, 0, 0)
    if gesture.kind == "drag" and not 60 <= duration_ms <= 4000:
        raise ValueError("Use duration_ms in 60–4000 for a drag.")
    native = []
    hwnd = obs.window["hwnd"]
    _, _, cw, ch = gui.GetClientRect(hwnd)
    for pair in points:
        if len(pair) != 2 or not (l <= pair[0] < l + w and t <= pair[1] < t + h):
            raise ValueError("Keep the entire path inside the measured viewport region.")
        p = ScreenEngine.project(tf, *pair)
        u, v = gui.ScreenToClient(hwnd, p)
        if not (0 <= u < cw and 0 <= v < ch):
            raise ValueError("Viewport points must be inside the client area.")
        native.append(p)
    length = sum(math.dist(a, b) for a, b in zip(native, native[1:]))
    if gesture.kind == "drag" and (length > 16000 or max(math.dist(native[0], p) for p in native) < 6):
        raise ValueError("Choose a clear drag of at least 6 pixels and length at most 16000.")
    return gesture, native, binding or "wheel"


def panel(obs, region, preview):
    x, y, w, h = region
    sx = preview.width / obs.transform["img_width"]
    sy = preview.height / obs.transform["img_height"]
    return preview.crop((int(x * sx), int(y * sy), math.ceil((x + w) * sx), math.ceil((y + h) * sy)))


def pointer_exclusions(obs, region, points):
    """Ignore hover badges around cursor locations when measuring visible effect."""
    tf = obs.transform
    sx, sy = obs.preview.width / tf["src_width"], obs.preview.height / tf["src_height"]
    left = int(region[0] * obs.preview.width / tf["img_width"])
    top = int(region[1] * obs.preview.height / tf["img_height"])
    r = max(5, math.ceil(20 * max(sx, sy)))
    boxes = []
    for px, py in points:
        x, y = int((px - tf["origin_x"]) * sx) - left, int((py - tf["origin_y"]) * sy) - top
        boxes.append((x - r, y - r, x + r + 1, y + r + 1))
    return boxes


def difference(a, b, ignore=()):
    # Require motion distributed across the panel. A caret or a single status pixel is insufficient.
    mask = ImageChops.difference(a, b).point(lambda v: 255 if v > 12 else 0)
    for box in ignore:
        mask.paste(0, box)
    count = mask.histogram()[255]
    fraction = count / (mask.width * mask.height)
    bounds = mask.getbbox()
    spread = bool(bounds and max(bounds[2] - bounds[0], bounds[3] - bounds[1]) >= 24)
    return spread and count >= 48 and fraction >= 0.001, round(fraction, 6)


def check_after(obs, current, allow_dirty):
    # A verified Blender selection can add the unsaved prefix. Do not relax
    # path, process, class, focus, placement or modal checks for any target.
    marked = allow_dirty and current["title"] == "* " + obs.window["title"]
    check_target(obs, current, check_title=not marked)


def sample(session, obs, region, allow_dirty=False):
    session.safety.check()
    current = win.resolve_window(hwnd=obs.window["hwnd"])
    check_after(obs, current, allow_dirty)
    image, box, _ = capture_window(current)
    image, box = session.screen.native_crop(image, box, obs.options.get("area"))
    tf = obs.transform
    if (box["left"], box["top"], *image.size) != tuple(
        tf[k] for k in ("origin_x", "origin_y", "src_width", "src_height")
    ):
        raise ValueError("Window capture moved. Observe again.")
    return panel(obs, region, _preview(image))


def navigate(
    session,
    state_id,
    screenshot_id,
    profile,
    action,
    region,
    x,
    y,
    x2,
    y2,
    path,
    ticks,
    duration_ms,
    timeout_ms,
    restore_cursor,
):
    obs = session.require(state_id)
    if not 300 <= timeout_ms <= 5000:
        raise ValueError("Use timeout_ms in 300–5000.")
    gesture, points, binding = plan(
        obs, screenshot_id, profile, action, region, x, y, x2, y2, path, ticks, duration_ms
    )
    started = time.perf_counter()
    meta = dict(profile=profile, action=action, binding=binding, region=region, evidence="pixels_only")
    old = panel(obs, region, obs.preview)
    hwnd = obs.window["hwnd"]
    allow_dirty = (
        profile == "blender"
        and action == "select"
        and (obs.window["process"] or "").casefold() == "blender.exe"
        and not obs.window["title"].startswith("* ")
    )
    dispatched = False
    try:
        with session.safety.shared_input():
            origin = win.get_cursor_pos()
            ignore = pointer_exclusions(obs, region, (origin, points[0], points[-1]))
            win.check_integrity(obs.window)
            dialogs.guard(hwnd)
            session._check(obs)
            current = sample(session, obs, region)
            if difference(old, current)[0]:
                session.discard()
                raise ValueError("Viewport changed before input. Observe the current model again.")
            child = gui.WindowFromPoint(points[0])
            # Inspect the actual interpolated route before any modifier or button goes down.
            # The dispatcher also repeats the hit test before every SendInput sample.
            if not child or win.user32.GetAncestor(child, 2) != hwnd:
                raise ValueError("The viewport is covered. Observe again.")
            for p in gesture.samples(points, precise=True, paced=False):
                session.safety.check()
                if gui.WindowFromPoint(p) != child:
                    raise ValueError("Viewport path crosses controls. Choose one unobscured canvas.")
            dispatched = True
            result = session._dispatch(obs, gesture, [points], "image", viewport_child=child)
            session.safety.log("viewport_action", dict(profile=profile, action=action, hwnd=hwnd))
            deadline = time.perf_counter() + timeout_ms / 1000
            prior = None
            samples = 0
            while True:
                _wait(0.085, session.safety.check)
                latest = sample(session, obs, region, allow_dirty)
                samples += 1
                changed = difference(current, latest, ignore)[0]
                stable = prior is not None and not difference(prior, latest)[0]
                if (changed and stable) or time.perf_counter() >= deadline:
                    break
                prior = latest
            # The app may still be releasing a cursor grab when SendInput returns.
            # Let it finish. Never pull the cursor away from a takeover or a moving view.
            if restore_cursor:
                result["cursor_restored"] = False
                session.safety.check()
                if changed and stable and win.get_cursor_pos() == points[-1]:
                    session._check(obs)
                    session.screen.check_layout(obs.transform)
                    result["cursor_restored"] = (
                        win.move_mouse(*origin, abort_check=session.safety.check) == origin
                    )
            # Only the final frame pays for OCR, accessibility and image encoding.
            data, image = session.observe(hwnd, previous=obs, force_image=True, **obs.options)
            final = session.last
            if not final or not same_view(obs, final):
                session.discard()
                return dict(
                    ok=False,
                    reason=data.get("reason", "mapping_changed"),
                    viewport=meta,
                    dialog_hwnd=data.get("dialog_hwnd"),
                    next="Reobserve. Do not replay.",
                ), None
            check_after(obs, final.window, allow_dirty)
            meta["title_changed"] = final.window["title"] != obs.window["title"]
            actual = panel(final, region, final.preview)
            changed, ratio = difference(current, actual, ignore)
            stable = stable and not difference(latest, actual)[0]
            meta.update(changed=changed, stable=stable, changed_fraction=ratio, samples=samples + 1)
            data.update(
                ok=changed and stable,
                viewport=meta,
                result=result,
                elapsed_ms=round((time.perf_counter() - started) * 1000),
            )
            if not data["ok"]:
                data.update(
                    reason="viewport_unstable" if not stable else "no_viewport_change",
                    next="Inspect the crop and keymap. Input may have been delivered. Do not replay.",
                )
            return data, image
    except HumanIntervention as stop:
        session.forget()
        return dict(stop.report(), viewport=meta, input_possible=dispatched), None
    except EmergencyStopError:
        raise
    except Exception as exc:
        if not dispatched:
            raise
        session.discard()
        failure = (
            exc.recovery
            if isinstance(exc, InterruptedTarget)
            else dict(
                reason="viewport_interrupted",
                error=str(exc),
                next="Inspect partial effects. Do not replay.",
            )
        )
        return dict(ok=False, viewport=meta, **failure), None
