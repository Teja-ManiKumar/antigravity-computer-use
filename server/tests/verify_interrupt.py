"""Check the emergency latch mid-gesture using a local watcher and private native pad."""
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import os
from unittest.mock import Mock, patch

from mouse_pad import MousePad
from window_pointer import WindowPointer
import win32gui
import win_core
from pointer import Gesture


def verify_priority():
    # Feed the real watcher synthetic key states, without sending desktop hotkeys.
    from safety import SafetyManager, HumanIntervention

    def wait_for(predicate):
        end = monotonic()+1
        while not predicate():
            assert monotonic()<end
            sleep(.003)

    positions = [(-100, 50)]
    pressed = set()
    def high_bit(vk):
        return 0x8000 if vk in pressed else 0
    with patch.object(win_core,"get_cursor_pos",side_effect=lambda:positions[0]), patch.object(
            win_core.user32,"GetAsyncKeyState",side_effect=high_bit):
        safety = SafetyManager()
        try:
            try:
                with safety.shared_input():
                    positions[0] = (-97,50)
                    sleep(.05)
                    assert not safety.status()["aborted"]
                    positions[0] = (-96,50)
                    wait_for(lambda:safety.status()["aborted"])
            except HumanIntervention:
                pass
            else:
                raise AssertionError("Unlatched movement")
            assert safety.status()["reason"]=="human_intervention"
            pressed.update([win_core.VK_CONTROL,win_core.VK_MENU,win_core.VK_F12])
            wait_for(lambda:"Ctrl+Alt+F12" in safety.status()["reason"])
            pressed.clear()
            sleep(.065)
            safety.resume()
            for _ in range(2):
                pressed.add(win_core.VK_ESCAPE)
                sleep(.065)
                pressed.clear()
                sleep(.065)
            assert "Double-tap Escape" in safety.status()["reason"]
            safety.trigger_abort("human_intervention")
            assert "Double-tap Escape" in safety.status()["reason"]
            print("PASS simulated 3/4 px boundary on negative coordinates and both hotkey priorities")
        finally:
            safety.close()
            safety.resume()


def verify_last_sample():
    """External motion during the button poll must not be overwritten by the next move."""
    from safety import SafetyManager, HumanIntervention
    current = [(150, 150)]
    armed = False

    def status(vk):
        if armed and vk == win_core._BUTTON_VKS["x2"]:
            current[0] = (310, 182)
        return 0

    def delivered(*args):
        current[0] = (152, 151)
        return 1

    safety = SafetyManager(start_watcher=False)
    try:
        with patch.object(win_core, "get_cursor_pos", side_effect=lambda: current[0]), \
             patch.object(win_core.user32, "GetAsyncKeyState", side_effect=status), \
             patch.object(win_core.user32, "SendInput", side_effect=delivered) as send:
            try:
                with safety.shared_input():
                    armed = True
                    win_core.move_mouse(152, 151)
            except HumanIntervention:
                pass
            send.assert_not_called()
            assert safety.status()["reason"] == "human_intervention"
            assert current[0] == (310, 182)
            print("PASS movement during button polling stopped the pending Windows input")
    finally:
        safety.close()
        safety.resume()


def main():
    with TemporaryDirectory(prefix="cu-stop-") as temp:
        os.environ["LOCALAPPDATA"] = temp
        from safety import SafetyManager, EmergencyStopError

        verify_priority()
        verify_last_sample()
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
