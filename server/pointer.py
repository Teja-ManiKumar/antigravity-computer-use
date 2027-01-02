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
    # The Windows Python 3.12 monotonic clock can tick in 15.625 ms increments.
    # Use the high-resolution counter for input and settle deadlines.
    end = time.perf_counter() + seconds
    while True:
        check()
        remaining = end - time.perf_counter()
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
    hold_before_ms: int = 0

    @classmethod
    def parse(cls, action, button, click_count, modifiers, dx, dy, scroll_x, scroll_y, duration_ms, hold_before_ms=0):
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
        if not 0 <= hold_before_ms <= 2000 or (hold_before_ms and kind != "drag"):
            raise ValueError("hold_before_ms requires drag and must be 0–2000.")
        return cls(kind, button, count, tuple(vks), wheel, duration_ms, hold_before_ms)

    def wheel_frames(self, check):
        # Difference cumulative rounded positions, so both signed totals stay exact.
        count = min(120, max(1, math.ceil(self.duration_ms/16)), max(map(abs,self.wheel)))
        start = time.perf_counter()
        previous = (0,0)
        for i in range(1,count+1):
            _wait(start + self.duration_ms*i/(1000*count) - time.perf_counter(), check)
            current = tuple(round(d*i/count) for d in self.wheel)
            yield tuple(a-b for a,b in zip(current, previous))
            previous = current

    def perform(self, points, guard, *, precise=False):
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
                    _wait(max(.006, self.hold_before_ms / 1000), at_start)
                    self._trace(points, guard, precise=precise)
                return
            for i in range(self.count):
                if i:
                    _wait(.043, at_start)
                with button_down(self.button, at_start):
                    if self.kind == "hold" or (precise and self.duration_ms):
                        _wait(self.duration_ms / 1000, at_start)
                    else:
                        time.sleep(.016)

    def samples(self, points, *, independent=False, precise=False, paced=True):
        """Pace the polyline by distance and retain every supplied vertex."""
        lengths = [math.dist(p, q) for p, q in zip(points, points[1:])]
        total = sum(lengths) or 1
        deadline = time.perf_counter()
        for a, b, length in zip(points, points[1:], lengths):
            ms = self.duration_ms * length / total
            spacing = 4 if precise or independent or self.kind == "draw" else 36
            steps = max(1, math.ceil(ms / 9), math.ceil(length / spacing))
            for i in range(1, steps + 1):
                deadline += ms / (1000 * steps)
                remaining = deadline - time.perf_counter()
                if paced and remaining > 0:
                    time.sleep(remaining)
                yield tuple(round(x + (y-x)*i/steps) for x, y in zip(a, b))

    def _trace(self, points, guard, *, precise=False):
        last = points[0]
        for p in self.samples(points, precise=precise):
            guard(p)
            if win.get_cursor_pos() != last:
                raise RuntimeError("Pointer moved during drag. Check the target.")
            last = win.move_mouse(*p, abort_check=lambda: guard(p), precise=precise or self.kind == "draw")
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
