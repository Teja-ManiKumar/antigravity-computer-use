"""Window-bound pointer gestures with balanced button and modifier lifetimes."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import math
import time

import win_core as win


ACTIONS = frozenset(("click", "double_click", "right_click", "middle_click", "hover", "move",
                     "drag", "hold", "scroll", "draw"))
BUTTONS = {"left", "right", "middle", "x1", "x2"}
MODIFIERS = {"ctrl": 17, "control": 17, "shift": 16, "alt": 18}


def _wait(seconds, check):
    end = time.monotonic() + seconds
    while True:
        check()
        remaining = end - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(.016, remaining))


@contextmanager
def modifiers_down(keys, check):
    held = []
    try:
        for vk in keys:
            win._key_event(vk, True, check)
            held.append(vk)
        yield
    finally:
        win._release_keys(held)


@contextmanager
def button_down(button, check):
    win.mouse_button_event(button, "down", check)
    try:
        yield
    finally:
        win.mouse_button_event(button, "up")


@dataclass(frozen=True)
class Gesture:
    kind: str
    button: str
    count: int
    modifiers: tuple[int, ...]
    wheel: tuple[int, int]
    duration_ms: int

    @classmethod
    def parse(cls, action, button, click_count, modifiers, dx, dy, scroll_x, scroll_y, duration_ms):
        if action not in ACTIONS:
            raise ValueError("Unsupported pointer action.")
        kind = {"double_click": "click", "right_click": "click", "middle_click": "click",
                "hover": "move"}.get(action, action)
        aliases = {"right_click": "right", "middle_click": "middle"}
        button = button.lower()
        if action in aliases and button not in ("left", aliases[action]):
            raise ValueError("Conflicting mouse buttons.")
        button = aliases.get(action, button)
        if button not in BUTTONS or (button != "left" and kind in ("move", "scroll")):
            raise ValueError("Invalid button for pointer action.")
        if click_count != 1 and action != "click":
            raise ValueError("Set click_count only with click.")
        count = 2 if action == "double_click" else click_count
        if not 1 <= count <= 3:
            raise ValueError("Use one to three clicks.")
        if (dx or dy) and (scroll_x or scroll_y):
            raise ValueError("Choose wheel notches or raw wheel units.")
        wheel = (scroll_x or dx * 120, -scroll_y or dy * 120)
        if (kind == "scroll") != any(wheel) or max(map(abs, wheel)) > 12000:
            raise ValueError("Scroll requires a nonzero delta up to 12000 wheel units.")
        if duration_ms is None:
            duration_ms = {"drag": 36, "hold": 500}.get(kind, 0)
        if not 0 <= duration_ms <= 6000 or (kind == "hold" and duration_ms < 1):
            raise ValueError("Use a duration up to 6000 ms, positive for hold.")
        vks = [MODIFIERS.get(key.strip().lower()) for key in modifiers or []]
        if None in vks or len(vks) != len(set(vks)):
            raise ValueError("Modifiers must be unique Ctrl, Shift or Alt keys.")
        return cls(kind, button, count, tuple(vks), wheel, duration_ms)

    def wheel_frames(self, check):
        # Difference cumulative rounded positions, so both signed totals stay exact.
        count = min(120, max(1, math.ceil(self.duration_ms/16)), max(map(abs,self.wheel)))
        start = time.monotonic()
        previous = (0,0)
        for i in range(1,count+1):
            _wait(start + self.duration_ms*i/(1000*count) - time.monotonic(), check)
            current = tuple(round(d*i/count) for d in self.wheel)
            yield tuple(a-b for a,b in zip(current, previous))
            previous = current

    def perform(self, points, guard):
        """guard(point) validates the current target and its hit-test at physical pixels."""
        for point in points:
            guard(point)
        start = points[0]

        def check():
            guard(start)

        def at_start():
            check()
            if win.get_cursor_pos() != start:
                raise RuntimeError("Pointer moved before input. Observe again.")

        with modifiers_down(self.modifiers, check):
            win.move_mouse(*start, duration_ms=self.duration_ms if self.kind == "move" else 0,
                           abort_check=check)
            at_start()
            if self.kind == "move":
                return
            if self.kind == "scroll":
                _wait(.008, at_start)
                for pair in self.wheel_frames(at_start):
                    win.scroll_units(*pair, abort_check=at_start)
                return
            _wait(.008, at_start)
            if self.kind in ("drag", "draw"):
                with button_down(self.button, at_start):
                    _wait(.006, at_start)
                    self._trace(points, guard)
                return
            for i in range(self.count):
                if i:
                    _wait(.043, at_start)
                with button_down(self.button, at_start):
                    if self.kind == "hold":
                        _wait(self.duration_ms / 1000, at_start)
                    else:
                        time.sleep(.016)

    def samples(self, points):
        """Pace the polyline by distance and retain every supplied vertex."""
        lengths = [math.dist(p, q) for p, q in zip(points, points[1:])]
        total = sum(lengths) or 1
        deadline = time.monotonic()
        for a, b, length in zip(points, points[1:], lengths):
            ms = self.duration_ms * length / total
            spacing = 4 if self.kind == "draw" else 36
            steps = max(1, math.ceil(ms / 9), math.ceil(length / spacing))
            for i in range(1, steps + 1):
                deadline += ms / (1000 * steps)
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
                yield tuple(round(x + (y-x)*i/steps) for x, y in zip(a, b))

    def _trace(self, points, guard):
        last = points[0]
        for p in self.samples(points):
            guard(p)
            if win.get_cursor_pos() != last:
                raise RuntimeError("Pointer moved during drag. Check the target.")
            last = win.move_mouse(*p, abort_check=lambda: guard(p), precise=self.kind == "draw")
            if last != p:
                # Accept minor OS rounding only after rechecking the true destination.
                guard(last)
                if math.dist(last, p) > 2:
                    raise RuntimeError("Pointer missed a drag point. Check the target.")
        def at_end():
            guard(last)
            if win.get_cursor_pos() != last:
                raise RuntimeError("Pointer moved before drag release.")
        _wait(.006, at_end)
