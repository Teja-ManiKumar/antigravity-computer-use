"""Check the emergency latch mid-gesture using a local watcher and private native pad."""
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import os
from unittest.mock import Mock

from mouse_pad import MousePad
from window_pointer import WindowPointer
import win32gui
import win_core
from pointer import Gesture


def main():
    with TemporaryDirectory(prefix="cu-stop-") as temp:
        os.environ["LOCALAPPDATA"] = temp
        from safety import SafetyManager, EmergencyStopError

        safety = SafetyManager(start_watcher=False)
        try:
            with MousePad() as pad:
                if win32gui.GetForegroundWindow() != pad.hwnd:
                    win_core.focus_window(pad.hwnd)

                def guard(point):
                    safety.check()
                    win_core.check_target(pad.hwnd, os.getpid(), point)

                def interrupt():
                    until = monotonic() + 1
                    while monotonic() < until:
                        if any(e[1] == "left+" for e in pad.events):
                            safety.trigger_abort("simulated watcher signal")
                            return
                        sleep(.004)

                point = win32gui.ClientToScreen(pad.hwnd, (130, 148))
                gesture = Gesture.parse("hold", "left", 1, ["ctrl"], 0, 0, 0, 0, 1500)
                guard(point)
                watcher = Thread(target=interrupt)
                watcher.start()
                try:
                    gesture.perform([point], guard)
                    raise AssertionError("Interrupted hold unexpectedly succeeded")
                except EmergencyStopError:
                    pass
                finally:
                    watcher.join(2)
                sleep(.08)
                clicks = [e for e in pad.events if e[1] in ("left+", "left-")]
                assert [e[1] for e in clicks] == ["left+", "left-"], clicks
                assert clicks[0][4] & 8
                assert not any(win_core.user32.GetAsyncKeyState(vk) & 0x8000 for vk in [1,17])
                elapsed = clicks[1][0] - clicks[0][0]
                assert elapsed < 500, elapsed
                print("PASS interrupted hold, released Ctrl and left button, down-to-up ms", round(elapsed,1))
                safety.resume()
                pad.events.clear()
                local = WindowPointer(win_core.describe_window(pad.hwnd), safety.check, Mock())
                watcher = Thread(target=interrupt)
                watcher.start()
                try:
                    local.perform(gesture, [point], local.target(point))
                    raise AssertionError("Independent hold ignored stop")
                except EmergencyStopError:
                    pass
                finally:
                    watcher.join(2)
                clicks = [e for e in pad.events if e[1] in ("left+", "left-")]
                assert [e[1] for e in clicks] == ["left+", "left-"], clicks
                elapsed = clicks[1][0] - clicks[0][0]
                assert elapsed < 500 and clicks[0][4] & 8 and not clicks[1][4] & 1
                print("PASS independent hold interrupted and released, down-to-up ms", round(elapsed,1))
        finally:
            safety.close()
            win_core.release_all_modifiers_and_buttons()


if __name__ == "__main__":
    main()
