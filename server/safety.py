"""Emergency hotkeys, shared-cursor takeover and rolling JSONL action log."""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import json
import os
import threading
import time
from typing import Any

from win_core import (
    SharedCursor,
    VK_CONTROL,
    VK_ESCAPE,
    VK_F12,
    VK_MENU,
    release_all_modifiers_and_buttons,
    set_input_paused,
    user32,
)

LOG_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
    "antigravity-computer-use",
)
LOG_PATH = os.path.join(LOG_DIR, "actions.jsonl")
MAX_LOG_BYTES = 2 * 1024 * 1024


class EmergencyStopError(RuntimeError):
    """Raised when user emergency stop is latched."""


class HumanIntervention(EmergencyStopError):
    """Shared input yielded to the operator. Never replay the interrupted input."""

    def report(self):
        return {"ok": False, "paused": True, "reason": "human_intervention",
                "next": "Wait for the user to request control_state(action='resume'). "
                        "Observe again. Input may have been delivered. Do not replay."}


class SafetyManager:
    def __init__(self, start_watcher: bool = True) -> None:
        self._lock = threading.Lock()
        self._aborted = False
        self._abort_reason: str | None = None
        self._abort_time: float | None = None
        self._self_esc_until = 0.0
        self._recent_events: deque[dict[str, Any]] = deque(maxlen=200)
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._cursor = SharedCursor(self.trigger_abort)
        self._thread: threading.Thread | None = None
        os.makedirs(LOG_DIR, exist_ok=True)
        if start_watcher:
            self._thread = threading.Thread(target=self._watch_hotkeys, name="cu-safety-watcher", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop_event.set()
        self._wake.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)

    @contextmanager
    def shared_input(self):
        self.check()
        try:
            with self._cursor.watch():
                self._wake.set()
                self.check()
                yield
        finally:
            # A target guard, SendInput or even the final sample may have
            # observed the same interruption. The latched reason wins.
            self.check()

    def mark_self_esc(self) -> None:
        with self._lock:
            self._self_esc_until = time.monotonic() + 0.12

    def trigger_abort(self, reason: str, *, hotkey=False) -> None:
        with self._lock:
            if self._aborted and not (hotkey and self._abort_reason == "human_intervention"):
                return
            self._aborted = True
            set_input_paused(True)
            self._abort_reason = reason
            self._abort_time = time.time()
        release_all_modifiers_and_buttons()
        self._cursor.disarm_if_idle()
        self.log("emergency_stop", {"reason": reason})

    def resume(self) -> dict[str, Any]:
        with self._lock:
            self._aborted = False
            set_input_paused(False)
            self._abort_reason = None
            self._abort_time = None
        self.log("resume", {})
        return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "aborted": self._aborted,
                "reason": self._abort_reason,
                "abort_time": self._abort_time,
                "log_path": LOG_PATH,
                "kill_switches": ["double-tap Escape (<450ms)", "Ctrl+Alt+F12"],
            }

    def check(self) -> None:
        with self._lock:
            if self._aborted:
                reason = self._abort_reason or "Emergency stop active"
                error = HumanIntervention if reason == "human_intervention" else EmergencyStopError
                raise error(
                    f"Computer control paused: {reason}. "
                    "Do not retry actions until the user confirms resuming via control_state(action='resume')."
                )

    def log(self, action: str, details: dict[str, Any]) -> None:
        entry = {"ts": round(time.time(), 3), "action": action, **details}
        with self._lock:
            self._recent_events.append(entry)
            try:
                if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > MAX_LOG_BYTES:
                    backup = LOG_PATH + ".1"
                    if os.path.exists(backup):
                        os.remove(backup)
                    os.replace(LOG_PATH, backup)
                with open(LOG_PATH, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def recent_logs(self, limit: int = 25) -> list[dict[str, Any]]:
        n = max(1, min(200, int(limit)))
        with self._lock:
            return list(self._recent_events)[-n:]

    def _watch_hotkeys(self) -> None:
        esc_was_down = False
        last_esc_tap = 0.0
        while not self._stop_event.is_set():
            started = time.perf_counter()
            try:
                esc_down = bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
                now = time.monotonic()
                if esc_down and not esc_was_down:
                    with self._lock:
                        suppress = now < self._self_esc_until
                    if not suppress:
                        if (now - last_esc_tap) <= 0.45:
                            self.trigger_abort("Double-tap Escape detected", hotkey=True)
                            last_esc_tap = 0.0
                        else:
                            last_esc_tap = now
                esc_was_down = esc_down

                ctrl_down = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                alt_down = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                f12_down = bool(user32.GetAsyncKeyState(VK_F12) & 0x8000)
                if ctrl_down and alt_down and f12_down:
                    self.trigger_abort("Ctrl+Alt+F12 emergency stop detected", hotkey=True)
            except Exception:
                pass
            if self._cursor.expected is not None:
                try:
                    self._cursor.poll()
                except Exception:
                    self.trigger_abort("cursor_unavailable")
                time.sleep(max(0, started + .004 - time.perf_counter()))
            else:
                self._wake.wait(.025)
                self._wake.clear()
