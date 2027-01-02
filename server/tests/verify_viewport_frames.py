"""Exercise delayed, animated and interrupted viewport frames without touching the desktop."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PIL import Image

from mouse_pad import ROOT
import navigation as nav
from safety import HumanIntervention
from screen_engine import ScreenEngine


def run(case):
    # Known 320 x 200 captured window. The renderer receives exactly one dispatch.
    window = dict(hwnd=42, pid=31, process="blender.exe", is_foreground=True, enabled=True,
                  class_name="GHOST_WindowClass", bounds={}, title="Test")
    tf = dict(id="frame", img_width=320, img_height=200, src_width=320, src_height=200,
              origin_x=0, origin_y=0, layout="qa", client_origin_screen=[0,0])
    initial = Image.new("L",(320,200),40)
    moved = initial.copy()
    moved.paste(182,(24,42,162,182))
    obs = SimpleNamespace(window=window, options=dict(pointer_mode="system"), preview=initial, transform=tf)
    current = SimpleNamespace(window=window.copy(), preview=moved, transform=tf)
    events = []
    frames = []
    cursor = [(26,23)]

    def dispatch(*args,**kwargs):
        events.append("input")
        cursor[0]=(240,140)
        return {"cursor":list(cursor[0])}

    def sample(*args):
        frames.append(1)
        i=len(frames)
        if case=="takeover" and i==3:
            cursor[0]=(104,92)
            raise HumanIntervention("test")
        if case=="animated":
            return moved if i%2==0 else initial
        if case=="ignored":
            current.preview=initial
            return initial
        if i==1:
            return initial
        if i==2:
            return initial
        return moved

    def restore(x,y,**kwargs):
        events.append(("restore",len(frames)))
        cursor[0]=(x,y)
        return cursor[0]

    session=Mock()
    session.require.return_value=obs
    session.last=current
    session.safety.shared_input.return_value=nullcontext()
    session._dispatch.side_effect=dispatch
    session.observe.return_value=({"state_id":"next","screenshot":tf},None)
    with (patch.object(nav,"win") as win, patch.object(nav,"gui") as gui,
          patch.object(nav,"dialogs"), patch.object(nav,"sample",side_effect=sample),
          patch.object(ScreenEngine,"check_layout")):
        gui.GetClientRect.return_value=(0,0,320,200)
        gui.ScreenToClient.side_effect=lambda hwnd,p:p
        gui.WindowFromPoint.return_value=42
        win.user32.GetAncestor.return_value=42
        win.get_cursor_pos.side_effect=lambda:cursor[0]
        win.pointer_status.return_value=dict(held_buttons=[])
        win.move_mouse.side_effect=restore
        result,_=nav.navigate(session,"start","frame","blender","orbit",[0,0,320,200],
                              155,90,240,140,None,0,160,650,True)
    assert events.count("input")==1,events
    if case=="late":
        assert result["ok"] and events==["input",("restore",4)],(events,result)
    elif case=="takeover":
        assert result["paused"] and cursor[0]==(104,92) and events==["input"],(events,result)
    else:
        expected="no_viewport_change" if case=="ignored" else "viewport_unstable"
        assert not result["ok"] and result["reason"]==expected,result
        if case=="animated":
            assert events==["input"],events
    print("PASS",case,"single gesture, events",events)


if __name__=="__main__":
    for case in ("late","takeover","animated","ignored"):
        run(case)
