"""Bounded sequences of ordinary one-use window actions. No implicit replay."""
from __future__ import annotations

import inspect
import time
from typing import get_type_hints

from pydantic import ConfigDict, ValidationError, create_model

import win_core
from pointer import ACTIONS, _wait
from window_session import _same_window

SEMANTIC = {"invoke","toggle","select","expand","collapse","focus","set_value","scroll_into_view"}
KEYBOARD = {"type","hotkey","hold_key","key_sequence"}


def step_schema(action):
    """Reuse the typed MCP argument contract and reject unknown step parameters."""
    hints = get_type_hints(action)
    fields = {name:(hints[name], ... if p.default is p.empty else p.default)
              for name,p in inspect.signature(action).parameters.items()
              if name not in ("state_id","screenshot_id","pointer_mode","compact_images")}
    return create_model("WindowStep", __config__=ConfigDict(extra="forbid", strict=True), **fields)


def validate_expect(expect):
    fields = {"text","title_contains","element_id","value_contains","focused_element"}
    if not isinstance(expect,dict) or not expect or expect.keys()-fields or any(
            not isinstance(v,str) or not v.strip() or len(v)>240 for v in expect.values()):
        raise ValueError("Use a non-empty text, title_contains, element_id, focused_element or value_contains check.")
    if "value_contains" in expect and "element_id" not in expect:
        raise ValueError("value_contains requires element_id.")


def matches(obs, expect):
    def has(actual, wanted):
        return wanted.casefold() in str(actual or "").casefold()

    if "title_contains" in expect and not has(obs.window["title"], expect["title_contains"]):
        return False
    if "element_id" in expect:
        item = obs.elements.get(expect["element_id"].lstrip("#"))
        if not item or item["is_password"] or not has(item.get("value"),expect.get("value_contains","")):
            return False
    if "focused_element" in expect:
        item = obs.elements.get(expect["focused_element"].lstrip("#"))
        if not item or not item.get("focused") or item["is_password"]:
            return False
    if "text" in expect:
        parts = [item.get(k) for item in obs.elements.values() if not item["is_password"]
                 for k in ("value","name")]
        parts.extend(obs.tree[1])
        parts.extend(line["text"] for line in (obs.ocr or {}).get("lines",[]))
        return any(has(value,expect["text"]) for value in parts)
    return True


def group_buttons(steps):
    """Never keep a button down while waiting for the model or a new observation."""
    index = 0
    while index < len(steps):
        start = index
        step = dict(steps[index])
        index += 1
        if step.get("action") == "up":
            raise ValueError("Each up must be paired with down in the same batch.")
        if step.get("action") == "down":
            if step.keys()-{"action","x","y","button","duration_ms","modifiers","coord_space"} or not {"x","y"} <= step.keys():
                raise ValueError("Use down with image x,y and optional button, modifiers and duration_ms.")
            points = []
            while index < len(steps) and steps[index].get("action") == "move":
                move = steps[index]
                if set(move) != {"action","x","y"}:
                    raise ValueError("During a drag supply just action=move and x,y.")
                points.append([move["x"],move["y"]])
                index += 1
            if index >= len(steps) or steps[index].get("action") != "up":
                raise ValueError("Down must be paired with up in one batch.")
            up = steps[index]
            index += 1
            if (up.keys()-{"action","x","y","button","expect"} or ("x" in up) != ("y" in up)
                    or up.get("button",step.get("button","left")) != step.get("button","left")):
                raise ValueError("Up must release the same button and use both or neither coordinate.")
            if "x" in up:
                points.append([up["x"],up["y"]])
            if "expect" in up:
                step["expect"] = up["expect"]
            if points:
                step.update(action="drag",x2=points[-1][0],y2=points[-1][1],path=points[:-1])
            else:
                step.update(action="hold")
                step.setdefault("duration_ms",50)
        yield start,index-1,step


class WindowFlow:
    def __init__(self,session,action):
        self.session = session
        self.schema = step_schema(action)

    def _observe(self, obs):
        win = obs.window
        current = win_core.resolve_window(hwnd=win["hwnd"])
        if any(win[k] != current[k] for k in ("pid","class_name","hwnd")):
            self.session.discard()
            raise ValueError("Window replaced. Select the target again.")
        return self.session.observe(win["hwnd"], previous=obs, **obs.options)

    def _final(self, initial, data, image):
        """Only return deltas relative to something the caller actually received."""
        last = self.session.last
        a = data.get("accessibility")
        if a and "updated" in a:
            a["updated"] = "\n".join(row for eid,row in last.lines.items() if initial.lines.get(eid)!=row)
            a["removed"] = [eid for eid in initial.lines if eid not in last.lines]
            if last.tree[1] != initial.tree[1]:
                a.update(zip(("document_text","selected_text"),last.tree[1]))
        data["changes"] = {
            "title": initial.window["title"] != last.window["title"],
            "foreground": initial.window["is_foreground"] != last.window["is_foreground"],
            "accessibility": last.tree != initial.tree if last.elements and initial.elements else None,
            "pixels": last.frame_key != initial.frame_key if initial.frame_key and last.frame_key else None}
        if not last.transform:
            return data, None
        if "unchanged_from" in data["screenshot"] and image:
            data["screenshot"].pop("unchanged_from")
            for k in ("targets","ocr"):
                if k in image[1]:
                    data[k] = image[1][k]
        return data, image[0] if image else None

    def verify(self, state_id, expect, timeout_ms):
        initial = self.session.require(state_id)
        validate_expect(expect)
        if not 0 <= timeout_ms <= 10000:
            raise ValueError("timeout_ms must be 0–10000.")
        end = time.monotonic()+timeout_ms/1000
        image = None
        while True:
            data, raw = self._observe(self.session.last)
            if raw:
                image = raw,data
            data["matched"] = matches(self.session.last,expect)
            if data["matched"] or time.monotonic() >= end:
                return self._final(initial,data,image)
            _wait(min(.12,end-time.monotonic()), self.session.safety.check)

    def _prepare(self, initial, steps, screenshot_id):
        if not 1 <= len(steps) <= 16:
            raise ValueError("Use 1–16 steps.")
        if screenshot_id is not None and (not initial.transform or screenshot_id != initial.transform["id"]):
            raise ValueError("Stale screenshot_id. Observe again.")
        prepared = []
        for i,end,step in group_buttons(steps):
            expect = step.pop("expect",None)
            if expect is not None:
                validate_expect(expect)
            if step == {"action":"verify"} and expect:
                prepared.append((i,end,step,expect,False))
                continue
            try:
                args = self.schema.model_validate(step).model_dump()
            except ValidationError:
                raise ValueError(f"Invalid arguments at step {i}. Check window_action fields.") from None
            op = args["action"].strip().lower()
            args["action"] = op
            if op not in ACTIONS | SEMANTIC | KEYBOARD | {"touch"}:
                raise ValueError(f"Unsupported action at step {i}.")
            if op == "touch" and initial.options["pointer_mode"] != "system":
                raise ValueError("Touch requires an initial system-mode observation.")
            if (op in ("type","set_value")) != (args["text"] is not None):
                raise ValueError(f"Invalid text parameter at step {i}.")
            if (op in ("hold_key","hotkey")) != (args["keys"] is not None):
                raise ValueError(f"Invalid keys at step {i}.")
            if (op == "key_sequence") != (args["sequence"] is not None):
                raise ValueError(f"Invalid sequence at step {i}.")
            if (op == "draw") != (args["strokes"] is not None) or (op == "touch") != (args["contacts"] is not None):
                raise ValueError(f"Invalid stroke/contact arguments at step {i}.")
            eid = args["element_id"]
            if eid is not None and eid.lstrip("#") not in initial.elements:
                raise ValueError(f"Unknown initial element at step {i}.")
            pixels = (op in ACTIONS or op == "touch") and eid is None
            if pixels and not screenshot_id:
                raise ValueError("Image steps require the starting screenshot_id.")
            if pixels:
                tf = initial.transform
                pairs = [p for line in (args["strokes"] or args["contacts"] or []) for p in line]
                if op not in ("draw","touch"):
                    pairs.append((args["x"],args["y"]))
                if op == "drag":
                    pairs.extend(args["path"] or [])
                    pairs.append((args["x2"],args["y2"]))
                for p in pairs:
                    if len(p) != 2 or None in p:
                        raise ValueError(f"Invalid point at step {i}.")
                    if args["coord_space"]=="normalized":
                        if not all(0 <= v <= 1 for v in p):
                            raise ValueError(f"Normalized point outside image at step {i}.")
                    else:
                        self.session.screen.project(tf,*p)
            if op in SEMANTIC and not eid:
                raise ValueError(f"Step {i} requires an element_id.")
            prepared.append((i,end,args,expect,pixels))
        return prepared

    def batch(self, state_id, steps, screenshot_id):
        s = self.session
        initial = s.require(state_id)
        prepared = self._prepare(initial,steps,screenshot_id)
        reports = []
        image = None
        data = {}
        expected_focus = initial.focus
        started = time.monotonic()
        for index,end,args,expect,pixels in prepared:
            op = args["action"]
            item = {"step":index,"action":op,"ok":False}
            if end != index:
                item["through"] = end
            reports.append(item)
            s.safety.check()
            try:
                obs = s.require(state_id)
                if time.monotonic()-started > 20:
                    raise TimeoutError("Batch deadline reached.")
                if not _same_window(obs.window,initial.window) or (
                        obs.window["is_foreground"] != initial.window["is_foreground"]):
                    raise ValueError("Target changed. Reobserve.")
                if op == "verify":
                    data,raw = self._observe(obs)
                else:
                    if op in KEYBOARD and (not expected_focus or obs.focus != expected_focus):
                        raise ValueError("Unexpected keyboard focus.")
                    if pixels and (not obs.transform or obs.frame_key != initial.frame_key):
                        raise ValueError("Image changed. Reobserve before further pixel input.")
                    eid = (args.get("element_id") or "").lstrip("#")
                    if eid:
                        was,now = initial.elements[eid],obs.elements.get(eid)
                        if not now or any(was.get(k) != now.get(k) for k in
                                          ("rect","automation_id","type","name","is_password")):
                            raise ValueError("Element changed.")
                    data,raw = s.act(state_id=state_id,screenshot_id=obs.transform["id"] if pixels else None,**args)
                    item["dispatched"] = True
                    if data.get("refresh_error") or not s.last:
                        raise RuntimeError("Refresh failed.")
                    if op == "focus":
                        if not s.last.elements.get(eid,{}).get("focused"):
                            raise ValueError("Focus not acquired.")
                        expected_focus = s.last.focus
                state_id = data["state_id"]
                if raw:
                    image = raw,data
                if expect is not None:
                    item["matched"] = matches(s.last,expect)
                    if not item["matched"]:
                        item["error"] = "Expectation failed. Inspect the returned state."
                        break
                item["ok"] = True
            except Exception as exc:
                s.safety.check()
                s.discard()
                item["error"] = type(exc).__name__
                if isinstance(exc, ValueError) and str(exc) in {
                        "Unexpected keyboard focus.", "Target changed. Reobserve.", "Element changed.",
                        "Image changed. Reobserve before further pixel input.", "Focus not acquired."}:
                    item["reason"] = str(exc)
                return {"ok":False,"steps":reports,"next":"Reobserve. Input may have been delivered. Do not replay."},None
        s.safety.check()
        data.pop("result",None)
        data.update(ok=reports[-1]["ok"],steps=reports)
        return self._final(initial,data,image)
