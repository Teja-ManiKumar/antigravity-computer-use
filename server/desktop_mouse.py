"""Shared desktop pointer. Compile the entire motion before sending Windows input."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
import time
from typing import Literal

from PIL import ImageChops, ImageStat
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pywintypes import error as Win32Error
import win32con as wc
import win32gui as gui
from win32process import GetWindowThreadProcessId

import dialogs
import win_core as win
from pointer import ACTIONS, BUTTONS, MODIFIERS, Gesture, modifiers_down, _wait
from safety import HumanIntervention, EmergencyStopError
from screen_engine import ScreenEngine, difference

Space = Literal["screen", "image", "normalized", "relative"]


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    action: str
    coord_space: Space | None = None
    x: float | None = None
    y: float | None = None
    x2: float | None = None
    y2: float | None = None
    curve: Literal["linear", "cubic"] = "linear"
    path: list[list[float]] | None = Field(None, max_length=8192)
    strokes: list[list[list[float]]] | None = Field(None, max_length=128)
    button: str = "left"
    click_count: int = 1
    modifiers: list[str] | None = None
    key: str | None = None
    duration_ms: int | None = None
    hold_before_ms: int = 0
    dx: int = 0
    dy: int = 0
    scroll_x: int = 0
    scroll_y: int = 0
    target_hwnd: int | None = None
    drop_hwnd: int | None = None


@dataclass
class Operation:
    index: int
    step: Step
    points: list
    gesture: Gesture | None = None
    source: tuple | None = None
    drop: tuple | None = None


def cubic_path(points, budget):
    """Flatten connected cubic Beziers to screen pixels with bounded subdivision."""
    if len(points) < 4 or (len(points) - 1) % 3:
        raise ValueError("A cubic path needs a start then two controls and an endpoint per segment.")
    line = [points[0]]

    def midpoint(p, q):
        return ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)

    def segment(a, b, c, d):
        # Compare each control to the matching control on the chord. This also
        # subdivides collinear loops/backtracking where line distance is zero.
        if all(abs(3*v - 2*x - y) <= 1.5 and abs(3*w - x - 2*y) <= 1.5
               for x, v, w, y in zip(a, b, c, d)):
            end = tuple(map(round, d))
            if line[-1] != end:
                line.append(end)
                if len(line) > budget:
                    raise ValueError("Split the curve. Limit 8192 expanded vertices per call.")
            return
        ab, bc, cd = midpoint(a, b), midpoint(b, c), midpoint(c, d)
        left, right = midpoint(ab, bc), midpoint(bc, cd)
        mid = midpoint(left, right)
        segment(a, ab, left, mid)
        segment(mid, right, cd, d)

    for i in range(0, len(points) - 1, 3):
        segment(*points[i:i+4])
    if len(line) < 2:
        raise ValueError("A cubic path must travel at least one pixel.")
    return line


def hit(point):
    child = win.user32.WindowFromPoint(win.POINT(*point))
    root = win.user32.GetAncestor(child, 2) if child else None
    if not root:
        raise ValueError("No visible window under this point.")
    return int(root), GetWindowThreadProcessId(root)[1]


CURSORS = {
    wc.IDC_ARROW: "arrow", wc.IDC_CROSS: "crosshair", wc.IDC_IBEAM: "text",
    wc.IDC_HAND: "hand", wc.IDC_WAIT: "busy", wc.IDC_APPSTARTING: "working",
    wc.IDC_NO: "forbidden", wc.IDC_SIZEALL: "move", wc.IDC_SIZEWE: "resize_ew",
    wc.IDC_SIZENS: "resize_ns", wc.IDC_SIZENESW: "resize_nesw", wc.IDC_SIZENWSE: "resize_nwse",
    wc.IDC_UPARROW: "up_arrow", wc.IDC_HELP: "help",
}


def cursor_shape():
    """Report recognizable system cursors. Do not guess at app-specific tool icons."""
    try:
        flags, current, _ = gui.GetCursorInfo()
        if not flags & 1:
            return "hidden"
        for resource, name in CURSORS.items():
            if current == gui.LoadCursor(0, resource):
                return name
        return "custom"
    except (Win32Error, OSError):
        return "unknown"


def live_info():
    cursor = win.get_cursor_pos()
    data = dict(
        cursor=list(cursor), cursor_shape=cursor_shape(), foreground_hwnd=win.user32.GetForegroundWindow(), **win.pointer_status()
    )
    try:
        hwnd, pid = hit(cursor)
        data.update(under_cursor_hwnd=hwnd, under_cursor_pid=pid)
    except (ValueError, OSError, Win32Error):
        pass
    return data


def cursor_crop(size):
    """Keep a small inspection image on the cursor's physical monitor, including at edges."""
    x, y = win.get_cursor_pos()
    for monitor in win.list_monitors():
        b = monitor["bounds"]
        if b["left"] <= x < b["right"] and b["top"] <= y < b["bottom"]:
            w, h = min(size, b["right"] - b["left"]), min(size, b["bottom"] - b["top"])
            return dict(left=max(b["left"], min(x - w//2, b["right"] - w)),
                        top=max(b["top"], min(y - h//2, b["bottom"] - h)), width=w, height=h)
    raise ValueError("Cursor outside desktop. Observe the current display layout.")


class VisualCheck:
    """Sample undecorated pixels. Never resend input to obtain a change."""
    def __init__(self, region, goal, timeout_ms):
        self.region = region
        self.goal = goal
        self.timeout_ms = timeout_ms
        self.frame = None
        self.before = None
        self.effect = {}

    def sample(self):
        self.frame = ScreenEngine.grab(**self.region)
        return ScreenEngine.preview(self.frame)

    def wait(self, check):
        start = time.perf_counter()
        deadline = start + self.timeout_ms / 1000
        prior = None
        samples = quiet = 0
        while True:
            _wait(min(.065, deadline - time.perf_counter()), check)
            current = self.sample()
            check()
            samples += 1
            changed, fraction = difference(self.before, current)
            quiet = quiet + 1 if prior is not None and not difference(prior, current)[0] else 0
            stable = quiet >= 2
            now = time.perf_counter()
            ok = (changed or self.goal == "stable") and (stable or self.goal == "change")
            if ok or now >= deadline:
                self.effect = dict(changed=changed, stable=stable, changed_fraction=fraction,
                                   samples=samples, elapsed_ms=round((now-start)*1000))
                return ok
            prior = current


def check_patches(tf, old, points, visual=None):
    """Recheck intended presses against the undecorated desktop, before any event."""
    if not points:
        return
    left, top = tf["origin_x"], tf["origin_y"]
    w, h = tf["src_width"], tf["src_height"]
    if visual and visual.region == dict(left=left, top=top, width=w, height=h):
        # One live read serves both stale-target detection and the pre-input baseline.
        new = visual.before = visual.sample()
    else:
        new = ScreenEngine.preview(ScreenEngine.grab(left, top, w, h))
    if new.size != old.size:
        raise ValueError("Desktop size changed. Observe again.")
    delta = ImageChops.difference(old, new)
    for x, y in points:
        i, j = int((x - left + 0.5) * old.width / w), int((y - top + 0.5) * old.height / h)
        box = (max(0, i - 16), max(0, j - 12), min(old.width, i + 17), min(old.height, j + 13))
        if ImageStat.Stat(delta.crop(box)).mean[0] > 12:
            raise ValueError("Desktop pixels changed at a target. Observe again before pressing.")


class DesktopMouse:
    def __init__(self, session):
        self.session = session
        self.screen = session.screen
        self.safety = session.safety
        self.identities = set()
        self.monitors = win.list_monitors()
        self.layout = ScreenEngine.layout_key(self.monitors)
        self.origin = None
        self.next_layout = 0.0
        self.reference = self.tf = None
        self.patches = set()
        self.distance = self.duration = self.vertices = 0
        self.completed = 0
        self.index = 0

    def _check_layout(self, force=False):
        self.safety.check()
        now = time.perf_counter()
        if force or now >= self.next_layout:
            if self.layout != self.screen.layout_key():
                raise ValueError("Display layout changed. Reobserve the desktop.")
            self.next_layout = now + 0.1

    def _allow(self, identity):
        hwnd, pid = identity
        if identity not in self.identities:
            target = win.resolve_window(hwnd=hwnd)
            if target["pid"] != pid or not target["enabled"] or not target["is_visible"]:
                raise ValueError("Desktop target is disabled, hidden or replaced.")
            win.check_integrity(target)
            dialogs.guard(hwnd)
            self.identities.add(identity)
        elif not win.user32.IsWindowEnabled(hwnd):
            raise ValueError("Desktop target is disabled. Inspect its dialog.")

    def _guard(self, point, pin=None, expected=None):
        self._check_layout()
        identity = hit(point)
        if (pin is not None and identity[0] != pin) or (expected and identity != expected):
            raise ValueError("Desktop target changed or target_hwnd does not match. Observe again.")
        self._allow(identity)
        return identity

    def _map(self, pair, space, base):
        if len(pair) != 2 or None in pair:
            raise ValueError("Use a complete [x,y] pair.")
        x, y = pair
        if space in ("image", "normalized"):
            if self.tf is None:
                raise ValueError("Image points require the current desktop screenshot_id.")
            if space == "normalized":
                if not (0 <= x <= 1 and 0 <= y <= 1):
                    raise ValueError("Normalized coordinates must lie within 0–1.")
                x, y = x * (self.tf["img_width"] - 1), y * (self.tf["img_height"] - 1)
            x, y = self.screen.project(self.tf, x, y)
        else:
            x, y = round(x), round(y)
            if space == "relative":
                x, y = x + base[0], y + base[1]
        if not any(
            b["left"] <= x < b["right"] and b["top"] <= y < b["bottom"]
            for b in (m["bounds"] for m in self.monitors)
        ):
            raise ValueError("Point outside the physical displays.")
        if self.tf and self.screen.image_point(self.tf, x, y) is None:
            raise ValueError("Point outside the supplied desktop screenshot.")
        return x, y

    def _step(self, i, s, space, cursor, buttons, keys):
        fields = s.model_fields_set - {"action"}
        action = s.action = s.action.strip().lower()
        s.button = s.button.lower()
        if action in ("key_down", "key_up", "wait", "release"):
            if action == "wait":
                if fields != {"duration_ms"} or s.duration_ms is None or not 0 <= s.duration_ms <= 6000:
                    raise ValueError("wait takes only duration_ms in 0–6000.")
                self.duration += s.duration_ms
            elif action == "release":
                if fields:
                    raise ValueError("release takes no other fields.")
                keys.clear()
                buttons.clear()
            else:
                if fields != {"key"} or (s.key or "").lower() not in MODIFIERS:
                    raise ValueError("key_down/up require key=ctrl, shift or alt.")
                vk = MODIFIERS[s.key.lower()]
                if (vk in keys) == (action == "key_down"):
                    raise ValueError("Unpaired or duplicate modifier.")
                (keys.add if action == "key_down" else keys.remove)(vk)
            return [Operation(i, s, [cursor])]
        if action not in ACTIONS | {"down", "up"}:
            raise ValueError("Unknown desktop mouse action.")
        if s.button not in BUTTONS:
            raise ValueError("Use left, middle, right, x1 or x2.")
        allowed = {"x", "y", "coord_space", "target_hwnd", "button"}
        if action != "down":
            allowed |= {"duration_ms", "modifiers"}
        if action == "click":
            allowed.add("click_count")
        if action == "scroll":
            allowed |= {"dx", "dy", "scroll_x", "scroll_y"}
        if action in ("move", "hover", "drag", "up"):
            allowed.add("path")
        if action in ("move", "hover", "drag", "up", "draw"):
            allowed.add("curve")
        if action == "drag":
            allowed |= {"x2", "y2", "drop_hwnd", "hold_before_ms"}
        if action == "draw":
            allowed -= {"x", "y"}
            allowed.add("strokes")
        if fields - allowed:
            raise ValueError(f"Unexpected field for {action}: {sorted(fields - allowed)[0]}.")
        if len(s.path or []) + sum(map(len, s.strokes or [])) > 8192 - self.vertices:
            raise ValueError("Split the path. Limit 8192 vertices per call.")
        space = s.coord_space or space

        def point(pair):
            return self._map(pair, space, cursor)

        xy = point([s.x, s.y]) if s.x is not None or s.y is not None else None
        path = [point(p) for p in s.path or []]
        if action in ("move", "hover", "up"):
            route = [cursor, *path] + ([xy] if xy else [])
            if len(route) < 2 and (action != "up" or s.duration_ms):
                raise ValueError("Moving requires x,y or path.")
            lines = [route]
        elif action == "drag":
            if s.x2 is not None or s.y2 is not None:
                path.append(point([s.x2, s.y2]))
            if not path:
                raise ValueError("drag requires x2,y2 or a path ending at the drop point.")
            lines = [[xy or cursor, *path]]
        elif action == "draw":
            if not s.strokes or len(s.strokes) > 128 or any(len(row) < 2 for row in s.strokes):
                raise ValueError("draw requires 1–128 strokes, each with two or more points.")
            lines = [[point(p) for p in row] for row in s.strokes]
        else:
            lines = [[xy or cursor]]

        g = None
        if action in ("down", "up"):
            if (s.button in buttons) == (action == "down"):
                raise ValueError("Unpaired or duplicate button event.")
            (buttons.add if action == "down" else buttons.remove)(s.button)
        if action != "down":
            # Space can activate a focused control. Allow it only as a bounded
            # drag in a specifically selected foreground canvas.
            modifiers = [m.strip().lower() for m in s.modifiers or []]
            pan = "space" in modifiers
            if pan and (modifiers != ["space"] or action != "drag" or keys or buttons
                        or not s.target_hwnd or s.drop_hwnd not in (None, s.target_hwnd)):
                raise ValueError("Use Space alone for a drag with a foreground target_hwnd.")
            g = Gesture.parse(
                "move" if action == "up" else action,
                "left" if action == "up" else s.button,
                s.click_count,
                [] if pan else modifiers,
                s.dx,
                s.dy,
                s.scroll_x,
                s.scroll_y,
                s.duration_ms,
                s.hold_before_ms,
            )
            if pan:
                g = replace(g, modifiers=(wc.VK_SPACE,))
            if g.kind not in ("move", "scroll") and g.button in buttons:
                raise ValueError("Button already down. Use move or up.")
            if keys.intersection(g.modifiers):
                raise ValueError("Modifier already down.")
            self.duration += (g.duration_ms * g.count + g.hold_before_ms) * len(lines)
        ops = []
        for line in lines:
            if s.curve == "cubic":
                line = cubic_path(line, 8192 - self.vertices)
            self.vertices += len(line)
            self.distance += sum(math.dist(a, b) for a, b in zip(line, line[1:]))
            if self.vertices > 8192 or self.distance > 128000 or self.duration > 30000:
                raise ValueError(
                    "Split long paths at a release. Maximum 8192 vertices, 128000 pixels and 30 s."
                )
            op = Operation(i, s, line, g)
            if action in ("move", "hover", "up"):
                if action == "up" or s.target_hwnd is not None:
                    op.drop = self._guard(line[-1], s.target_hwnd)
            else:
                if self.tf and self.screen.image_point(self.tf, *line[0]) is None:
                    raise ValueError("Current cursor outside screenshot. Supply x and y.")
                op.source = self._guard(line[0], s.target_hwnd)
                if self.tf:
                    self.patches.add(line[0])
                if action == "drag":
                    if wc.VK_SPACE in g.modifiers:
                        self._pan_guard(op.source)
                        for p in g.samples(line, precise=True, paced=False):
                            self._guard(p, expected=op.source)
                    drop = self._guard(line[-1], s.drop_hwnd)
                    if s.drop_hwnd is not None:
                        op.drop = drop
                        if self.tf:
                            self.patches.add(line[-1])
            ops.append(op)
        return ops

    def plan(self, steps, coord_space, screenshot_id, keep_down_ms, restore_cursor, visual=None):
        if not 1 <= len(steps) <= 128:
            raise ValueError("Use 1–128 desktop steps.")
        if screenshot_id is not None:
            self.tf, self.reference = self.screen.desktop_reference(screenshot_id)
            self.screen.check_layout(self.tf)
        space = coord_space or ("image" if self.tf else "screen")
        buttons = set(win.pointer_status()["held_buttons"])
        inherited = buttons.copy()
        keys = set()
        cursor = self.origin
        ops = []
        for i, fields in enumerate(steps):
            try:
                s = Step.model_validate(fields)
                part = self._step(i, s, space, cursor, buttons, keys)
                inherited.intersection_update(buttons)
                cursor = part[-1].points[-1]
                ops.extend(part)
            except ValidationError as exc:
                field = ".".join(map(str, exc.errors()[0]["loc"]))
                raise ValueError(f"Invalid desktop step {i} field {field}.") from None
            except ValueError as exc:
                raise ValueError(f"Desktop step {i}. {exc}") from None
        if self.duration > 30000:
            raise ValueError("Limit requested timing to 30000 ms.")
        if keys:
            raise ValueError("Unpaired modifier. Release keys within the same call.")
        if buttons and restore_cursor:
            raise ValueError("Cannot restore the cursor while a button remains held.")
        if buttons - inherited and not keep_down_ms:
            raise ValueError("Unpaired button. Add an up or request keep_down_ms for a bounded hold.")
        if keep_down_ms and (not buttons or not 100 <= keep_down_ms <= 30000):
            raise ValueError(
                "keep_down_ms requires a held button, 100–30000 ms and no cursor restoration."
            )
        if self.tf:
            check_patches(self.tf, self.reference, self.patches, visual)
        return ops, bool(buttons)

    def _keyboard_guard(self):
        self._check_layout()
        foreground = win.resolve_window()
        self._allow((foreground["hwnd"], foreground["pid"]))

    @staticmethod
    def _pan_guard(identity):
        win.check_target(*identity)
        if any(win.user32.GetAsyncKeyState(k) & 0x8000 for k in
               (wc.VK_CONTROL, wc.VK_SHIFT, wc.VK_MENU, wc.VK_LWIN, wc.VK_RWIN)):
            raise ValueError("Release keyboard modifiers before a Space drag.")

    def _perform(self, op):
        s, g, points = op.step, op.gesture, op.points
        start, end = points[0], points[-1]

        pan = g and wc.VK_SPACE in g.modifiers

        def guard(p):
            if pan:
                self._pan_guard(op.source)
                self._guard(p, expected=op.source)
                return
            expected = op.source if p == start else None
            if p == end and op.drop:
                expected = op.drop
            self._guard(p, expected=expected)

        def at_start():
            guard(start)
            if win.get_cursor_pos() != start:
                raise ValueError("Pointer moved before input. Reobserve.")

        if g and g.modifiers:
            self._keyboard_guard()
        if s.action == "release":
            win.release_all_modifiers_and_buttons()
        elif s.action == "wait":
            _wait(s.duration_ms / 1000, self._check_layout)
        elif s.action in ("key_down", "key_up"):
            win._key_event(MODIFIERS[s.key.lower()], s.action == "key_down", self._keyboard_guard)
        elif s.action == "down":
            guard(start)
            if win.get_cursor_pos() != start:
                win.move_mouse(*start, abort_check=lambda: guard(start))
            at_start()
            win.mouse_button_event(s.button, s.action, at_start)
        elif g.kind == "move":
            with modifiers_down(g.modifiers, self._keyboard_guard):
                if s.action == "up":
                    if len(points) > 1:
                        g._trace(points, guard, precise=True)
                    guard(end)
                    if win.get_cursor_pos() != end:
                        raise ValueError("Pointer missed the requested release point.")
                    win.mouse_button_event(s.button, "up")
                    return
                if len(points) == 2 and not g.duration_ms and not win.pointer_status()["held_buttons"]:
                    guard(end)
                    win.move_mouse(*end, abort_check=lambda: guard(end), precise=True)
                else:
                    for p in g.samples(points, precise=True):
                        win.move_mouse(*p, abort_check=lambda: guard(p), precise=True)
                guard(end)
                if win.get_cursor_pos() != end:
                    raise ValueError("Pointer missed the requested endpoint.")
        else:
            if pan:
                win.move_mouse(*start, abort_check=lambda: guard(start))
                at_start()
            g.perform(points, guard, precise=True)

    def run(self, steps, coord_space, screenshot_id, keep_down_ms, restore_cursor, visual=None):
        started = time.perf_counter()
        try:
            with self.safety.shared_input():
                # Bind relative motion to the position recorded by the shared watcher.
                self.origin = win.get_cursor_pos()
                retain_buttons = False
                try:
                    ops, held = self.plan(steps, coord_space, screenshot_id, keep_down_ms,
                                          restore_cursor, visual)
                    if visual and visual.before is None:
                        visual.before = visual.sample()
                    self.session.discard()
                    self.screen.invalidate()
                    self._check_layout(True)
                    error = self._dispatch(ops, keep_down_ms, restore_cursor, visual)
                    if error:
                        return error
                    # A steering call inherits the original watchdog deadline.
                    retain_buttons = held
                finally:
                    # Also release a previous split hold if its continuation was invalid.
                    if not retain_buttons:
                        win.release_all_modifiers_and_buttons()
        except HumanIntervention as stop:
            self.session.forget()
            return dict(stop.report(), completed=self.completed, stopped_at=self.index)
        self.safety.log("desktop_mouse", dict(steps=self.completed, vertices=self.vertices))
        result = dict(
            ok=True, completed=self.completed, elapsed_ms=round((time.perf_counter() - started) * 1000)
        )
        if visual:
            result["effect"] = visual.effect
        if restore_cursor:
            result["cursor_restored"] = win.get_cursor_pos() == self.origin
        return result

    def _dispatch(self, ops, keep_down_ms, restore_cursor, visual):
        try:
            for n, op in enumerate(ops):
                self.index = op.index
                self._perform(op)
                if n + 1 == len(ops) or ops[n + 1].index != op.index:
                    self.completed += 1
            if keep_down_ms:
                win.bound_button_hold(keep_down_ms)
            if visual and not visual.wait(self._check_layout):
                return dict(ok=False, completed=self.completed, effect=visual.effect,
                            reason="desktop_unstable" if visual.effect["changed"]
                            or visual.goal == "stable" else "no_desktop_change",
                            next="Inspect the result. Input was sent. Do not replay.")
            if restore_cursor:
                self._check_layout(True)
                win.move_mouse(*self.origin, abort_check=self.safety.check)
            return None
        except EmergencyStopError:
            raise
        except Exception as exc:
            self.safety.check()
            return dict(
                ok=False,
                reason="desktop_input_interrupted",
                error=str(exc),
                stopped_at=self.index,
                completed=self.completed,
                next="Inspect the desktop. Partial input may have reached an app. Do not replay.",
            )
