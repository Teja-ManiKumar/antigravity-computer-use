"""Lazy, replaceable UIA process. IPC is a private pair of pipes, no listener or files."""
from __future__ import annotations

import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Lock, Thread
import time

import win_core

METHODS = {"snapshot_tree", "get_element_meta", "find_elements", "act", "focus_token", "observed_token", "filename_matches"}


def _worker(parent_pid, first_id):
    import win32api
    import win32con
    import win32event

    parent = win32api.OpenProcess(win32con.SYNCHRONIZE, False, parent_pid)

    def stop_with_parent():
        win32event.WaitForSingleObject(parent, win32event.INFINITE)
        os._exit(0)

    Thread(target=stop_with_parent, daemon=True).start()
    channel = sys.stdout
    sys.stdout = sys.stderr  # provider diagnostics must never become protocol messages
    from uia_engine import UIAEngine
    engine = UIAEngine()
    engine._counter = first_id

    def reply(*items):
        print(json.dumps(items, separators=(",", ":")), file=channel, flush=True)

    def guard():
        reply("guard")
        if sys.stdin.readline().strip() != "continue":
            raise RuntimeError("Action cancelled.")

    try:
        for line in sys.stdin:
            method, args, options = json.loads(line)
            if method not in METHODS:
                break
            try:
                if method == "act":
                    options["abort_check"] = guard
                result = getattr(engine, method)(*args, **options)
                reply("ok", result)
            except Exception as exc:
                reply("error", type(exc).__name__, str(exc))
    finally:
        engine.close()


def _reader(pipe, messages):
    try:
        for line in pipe:
            messages.put(json.loads(line))
    finally:
        messages.put(["closed"])


class UIAWorker:
    def __init__(self, timeout=12):
        self.timeout = timeout
        self._lock = Lock()
        self._child = None
        self._epoch = 0

    def _start(self):
        # As in multiprocessing on Windows, launch the actual interpreter, avoiding
        # a venv redirector that could survive or detach on forced termination.
        env = os.environ.copy()
        exe = sys.executable
        if sys.prefix != sys.base_prefix:
            env["__PYVENV_LAUNCHER__"] = exe
            exe = sys._base_executable
        cmd = [exe, "-B", "-u", str(Path(__file__).resolve()), str(os.getpid()), str(self._epoch << 40)]
        self._epoch += 1
        self._child = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                       encoding="ascii", env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        self._messages = Queue()
        self._reader = Thread(target=_reader, args=(self._child.stdout, self._messages), daemon=True)
        self._reader.start()

    def _stop(self, force=False):
        proc = self._child
        if proc is None:
            return
        self._child = None
        if force and proc.poll() is None:
            proc.kill()
        proc.stdin.close()
        try:
            proc.wait(timeout=.8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        self._reader.join(timeout=1)
        proc.stdout.close()

    def close(self):
        with self._lock:
            self._stop()

    def _call(self, method, *args, abort_check=None, **options):
        with self._lock:
            if abort_check:
                abort_check()
            if not self._child:
                self._start()
            deadline = time.monotonic() + self.timeout
            try:
                payload = json.dumps((method, args, options))
                while True:
                    self._child.stdin.write(payload + "\n")
                    self._child.stdin.flush()
                    message = self._messages.get(timeout=max(0, deadline - time.monotonic()))
                    if message[0] == "closed":
                        raise RuntimeError("UI Automation worker exited. Reobserve before retrying.")
                    if message[0] != "guard":
                        break
                    if abort_check:
                        abort_check()
                    payload = "continue"
            except Empty:
                self._stop(force=True)
                raise TimeoutError("UI Automation timed out. Worker discarded. Inspect the app before retrying.") from None
            except BaseException:
                self._stop(force=True)
                raise
            if message[0] == "error":
                if message[1] == "TimeoutError":
                    self._stop(force=True)
                error = {"ValueError": ValueError, "TimeoutError": TimeoutError,
                         "PermissionError": PermissionError}.get(message[1], RuntimeError)
                raise error(message[2])
            return message[1]

    def snapshot_tree(self, *args, **options):
        if options.get("previous_ids") is not None:
            options["previous_ids"] = list(options["previous_ids"])
        return self._call("snapshot_tree", *args, **options)

    def get_element_meta(self, eid):
        return self._call("get_element_meta", eid)

    def find_elements(self, *args, **options):
        return self._call("find_elements", *args, **options)

    def filename_matches(self, hwnd, rid, text):
        return self._call("filename_matches", hwnd, rid, text)

    def observed_token(self, eid):
        return tuple(self._call("observed_token", eid))

    def focus_token(self, hwnd):
        return tuple(self._call("focus_token", hwnd))

    def act(self, element_id, action, text=None, clear=True, abort_check=None, **options):
        result = self._call("act", element_id, action, text=text, abort_check=abort_check, **options)
        if "_filename" in result:
            hwnd, pid, rid = result["_filename"]

            def check_edit():
                if abort_check:
                    abort_check()
                win_core.check_target(hwnd, pid)
                if self.focus_token(hwnd) != tuple(rid):
                    raise ValueError("Filename focus changed. Inspect the dialog without submitting.")
                win_core.check_target(hwnd, pid)
                if abort_check:
                    abort_check()

            win_core.press_hotkey(["ctrl", "a"], abort_check=check_edit)
            count = win_core.type_unicode_text(text, abort_check=check_edit, chunk_size=24)
            # Wait for the edit to process real key events and autocomplete.
            for _ in range(8):
                time.sleep(.045)
                check_edit()
                if self.filename_matches(hwnd, rid, text):
                    return {"element_id":element_id, "action":"set_value", "via":"focused_unicode",
                            "chars":count, "filename_verified":True, "submitted":False}
            raise RuntimeError("Filename readback mismatch. Do not submit. Inspect the edit and directory.")
        if "_physical" not in result:
            return result
        # Keep all physical key and button lifetimes under the MCP server's stop latch.
        op, hwnd, pid, rid, x, y = result["_physical"]

        def checked():
            if abort_check:
                abort_check()
            win_core.check_target(hwnd, pid, (x, y))

        def focused():
            checked()
            if not rid or self.focus_token(hwnd) != tuple(rid):
                raise ValueError("Focused control changed. Observe again.")
            checked()

        win_core.mouse_click(x, y, button="right" if op == "right_click" else "left",
                             clicks=2 if op == "double_click" else 1, abort_check=checked)
        result = {"element_id": element_id, "action": op, "via": "mouse", "clicked_at": [x, y]}
        if op == "type":
            time.sleep(.05)
            focused()
            if clear:
                win_core.press_hotkey(["ctrl", "a"], abort_check=focused)
                win_core.press_hotkey(["backspace"], abort_check=focused)
            count = win_core.type_unicode_text(text, abort_check=focused, chunk_size=24)
            result.update(via="mouse_unicode", chars=count)
        return result


if __name__ == "__main__":
    _worker(int(sys.argv[1]), int(sys.argv[2]))
