"""Bounded sequences of ordinary one-use window actions. No implicit replay."""
from __future__ import annotations

import inspect
import math
from PIL import ImageChops
import time
from typing import get_type_hints

from pydantic import ConfigDict, ValidationError, create_model

import labels
from delivery import changed_bbox
import win_core
from pointer import ACTIONS, _wait
from safety import HumanIntervention
from screen_engine import ScreenEngine

SEMANTIC = {"invoke","toggle","select","expand","collapse","focus","set_value","scroll_into_view"}
KEYBOARD = {"type","hotkey","hold_key","key_sequence"}


def step_schema(action):
    """Reuse the typed MCP argument contract and reject unknown step parameters."""
    hints = get_type_hints(action)
    fields = {name:(hints[name], ... if p.default is p.empty else p.default)
              for name,p in inspect.signature(action).parameters.items()
              if name not in ("state_id","screenshot_id","pointer_mode","compact_images","observe_region","changed_region_crop","include_image","save_to")}
    return create_model("WindowStep", __config__=ConfigDict(extra="forbid", strict=True), **fields)


def validate_expect(expect, obs):
    fields = {"text","title_contains","element_id","value_contains","value_equals","focused_element","pixels"}
    if (not isinstance(expect,dict) or not fields.intersection(expect) or expect.keys()-fields-{"region"}
            or any(not isinstance(v,str) or not v.strip() or len(v)>240
                   for k,v in expect.items() if k != "region")):
        raise ValueError("Use nonempty verification fields with an optional image region.")
    if {"value_equals","value_contains"}.intersection(expect) and "element_id" not in expect:
        raise ValueError("A value check requires element_id.")
    if len(expect.get("value_equals","")) >= 160:
        raise ValueError("Exact values must be shorter than the UIA snapshot limit of 160 characters.")
    if "pixels" in expect and expect["pixels"] not in {"changed","unchanged","stable"}:
        raise ValueError("Use pixels=changed, unchanged or stable.")
    if ("region" in expect or "pixels" in expect) and not obs.transform:
        raise ValueError("Observe with a screenshot for visual or regional checks.")
    if "region" in expect:
        region = expect["region"]
        if not isinstance(region,list) or not all(type(n) is int for n in region):
            raise ValueError("Use integer image pixels for region.")
        ScreenEngine.crop_box(obs.transform,region)
        if not fields.intersection(expect)-{"title_contains"}:
            raise ValueError("A window title cannot be scoped to an image region.")


def same_view(before, after):
    keys = ("layout","origin_x","origin_y","img_width","img_height","src_width","src_height","client_origin_screen")
    return (before and before.transform and after.transform and
            all(before.transform[k] == after.transform[k] for k in keys))


def pixels_match(before, after, mode, region):
    if not same_view(before,after):
        return False
    if region is None:
        # The final key component is the optional cursor annotation.
        changed = before.frame_key[:-1] != after.frame_key[:-1]
    else:
        x,y,w,h = region
        tf = after.transform
        sx,sy = after.preview.width/tf["img_width"],after.preview.height/tf["img_height"]
        rect = (int(x*sx),int(y*sy),math.ceil((x+w)*sx),math.ceil((y+h)*sy))
        delta = ImageChops.difference(before.preview.crop(rect),after.preview.crop(rect))
        changed = delta.getextrema()[1] > 12
    return changed == (mode=="changed")


def matches(obs, expect, baseline, prior=None):
    def has(actual, wanted):
        return wanted.casefold() in str(actual or "").casefold()

    region = expect.get("region")
    scoped = region is not None or obs.options.get("area") is not None
    if scoped and not same_view(baseline,obs):
        return False

    def inside(x,y):
        if region is None:
            return True
        l,t,w,h = region
        return l <= x < l+w and t <= y < t+h

    def eligible(item):
        if not item or item["is_password"]:
            return False
        if not scoped:
            return True
        r = item.get("rect")
        if not r or item["type"] in ("Window","TitleBar","Document","Pane"):
            return False
        point = ScreenEngine.image_point(obs.transform,r["cx"],r["cy"])
        return point and inside(*point)

    if "_ocr" in expect:
        return bool(labels.find(obs, **expect["_ocr"]))
    if "pixels" in expect:
        mode = expect["pixels"]
        if not pixels_match(prior if mode=="stable" else baseline,obs,mode,region):
            return False
    if "title_contains" in expect and not has(obs.window["title"], expect["title_contains"]):
        return False
    if "element_id" in expect:
        item = obs.elements.get(expect["element_id"].lstrip("#"))
        if not eligible(item) or not has(item.get("value"),expect.get("value_contains","")):
            return False
        if "value_equals" in expect and item.get("value") != expect["value_equals"]:
            return False
    if "focused_element" in expect:
        item = obs.elements.get(expect["focused_element"].lstrip("#"))
        if not eligible(item) or not item.get("focused"):
            return False
    if "text" in expect:
        parts = [item.get(k) for item in obs.elements.values() if eligible(item) for k in ("value","name")]
        if not scoped:
            parts.extend(obs.tree[1])
        parts.extend(line["text"] for line in obs.visible_ocr if inside(line["x"],line["y"]))
        return any(has(value,expect["text"]) for value in parts)
    return True


class InterruptedTarget(ValueError):
    def __init__(self, reason, guidance, dialog=None):
        super().__init__(reason)
        self.recovery = {"reason":reason,"next":guidance + " Inspect before continuing. Do not replay."}
        if dialog:
            self.recovery.update(dialog_hwnd=dialog, child_modal_hwnd=dialog)


def check_target(initial, current, check_title=True):
    win = initial.window
    if any(current[k] != win[k] for k in ("pid","class_name","hwnd")):
        raise InterruptedTarget("replaced","Select the intended window again.")
    if not current["enabled"] or (win["is_foreground"] and not current["is_foreground"]):
        fg = win_core.user32.GetForegroundWindow()
        dialog = fg if fg and win_core.user32.GetWindow(fg,win_core.GW_OWNER)==win["hwnd"] else None
        if dialog or not current["enabled"]:
            raise InterruptedTarget("modal_or_disabled","Inspect the owned dialog or disabled owner separately.",dialog)
    if current["is_foreground"] != win["is_foreground"]:
        raise InterruptedTarget("foreground_changed","Confirm the intended window and observe its focus again.")
    if current["bounds"] != win["bounds"]:
        raise InterruptedTarget("moved_or_resized","Obtain a fresh scout and discard old coordinates.")
    if check_title and win["title"] != current["title"]:
        raise InterruptedTarget("title_changed","Confirm the document and observe again.")
    try:
        ScreenEngine.check_layout(initial.transform)
    except ValueError:
        raise InterruptedTarget("mapping_changed","Refresh the display layout and get a new scout.") from None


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
            if step.keys()-{"action","x","y","button","duration_ms","hold_before_ms","modifiers","coord_space"} or not {"x","y"} <= step.keys():
                raise ValueError("Use down with image x,y and optional button, modifiers, hold_before_ms and duration_ms.")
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

    def _live(self, initial, check_title):
        try:
            current = win_core.resolve_window(hwnd=initial.window["hwnd"])
        except Exception:
            raise InterruptedTarget("window_unavailable","Rediscover the intended window.") from None
        check_target(initial,current,check_title)

    def _observe(self, obs):
        self._live(obs,False)
        return self.session.observe(obs.window["hwnd"], previous=obs, **obs.options)

    def _assess(self, baseline, expect, data, raw, image, timeout, *, batch=False, deadline=None):
        """Observe only. Do not invoke an input path on any retry."""
        s = self.session
        end = time.perf_counter()+timeout/1000
        prior = None
        retries = 0
        while True:
            s.safety.check()
            current = s.last
            check_target(baseline,current.window,batch)
            if raw:
                image = raw,data
            if not batch and baseline.focus and current.focus != baseline.focus and "focused_element" not in expect:
                raise InterruptedTarget("focus_changed","Confirm the focused control and observe again.")
            matched = not expect or matches(current,expect,baseline,prior)
            now = time.perf_counter()
            second = prior is None and expect and expect.get("pixels") == "stable"
            if matched or (not second and now >= end) or (deadline and now >= deadline):
                return data,image,matched,retries
            wait = .09 if second else min(.12,end-now)
            _wait(wait,s.safety.check)
            prior = current
            data,raw = self._observe(current)
            retries += 1

    def _failure(self, initial, exc, batch):
        self.session.safety.check()
        self.session.discard()
        if str(exc) == "Focused control changed. Observe again.":
            exc = InterruptedTarget("focus_changed","Inspect focused_element before further keys.")
        if not isinstance(exc,InterruptedTarget):
            try:
                self._live(initial,batch)
            except InterruptedTarget as drift:
                exc = drift
        if isinstance(exc,InterruptedTarget):
            return exc.recovery
        if str(exc) == "Image changed. Reobserve before further pixel input.":
            return {"reason":"image_changed","next":"Inspect a fresh image and choose new coordinates. Do not replay."}
        return {"reason":"observation_or_input_failed",
                "next":"Reobserve. Input may have been delivered. Do not replay."}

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
        if data["changes"]["pixels"]:
            data["changes"]["changed_bbox"] = changed_bbox(initial,last)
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
        validate_expect(expect,initial)
        if not 0 <= timeout_ms <= 10000:
            raise ValueError("timeout_ms must be 0–10000.")
        try:
            data,raw = self._observe(initial)
            data,image,matched,retries = self._assess(initial,expect,data,raw,None,timeout_ms)
        except Exception as exc:
            return {"matched":False,**self._failure(initial,exc,False)},None
        data["matched"] = matched
        if retries:
            data["rechecks"] = retries
        return self._final(initial,data,image)

    def _prepare(self, initial, steps, screenshot_id):
        if not 1 <= len(steps) <= 16:
            raise ValueError("Use 1–16 steps.")
        if screenshot_id is not None and (not initial.transform or screenshot_id != initial.transform["id"]):
            raise ValueError("Stale screenshot_id. Observe again.")
        prepared = []
        for i,end,step in group_buttons(steps):
            expect = step.pop("expect",None)
            if expect is not None:
                validate_expect(expect,initial)
            if step.get("action") == "wait_for_text":
                timeout = step.pop("timeout_ms", 1500)
                if (expect is not None or step.keys()-{"action","text","region","exact","match_index"}
                        or type(timeout) is not int or not 0 <= timeout <= 5000):
                    raise ValueError("wait_for_text takes text, region, exact, match_index and timeout_ms 0–5000.")
                try:
                    spec = self.schema.model_validate(step).model_dump()
                except ValidationError:
                    raise ValueError(f"Invalid wait_for_text fields at step {i}.") from None
                labels.validate(initial,spec["text"],spec["region"],spec["match_index"])
                query = {k:spec[k] for k in ("text","region","exact","match_index")}
                prepared.append((i,end,{"action":"wait_for_text","timeout_ms":timeout},{"_ocr":query},False))
                continue
            if step == {"action":"verify"} and expect:
                prepared.append((i,end,step,expect,False))
                continue
            try:
                args = self.schema.model_validate(step).model_dump()
            except ValidationError as exc:
                field = ".".join(map(str,exc.errors()[0]["loc"]))
                raise ValueError(f"Invalid field {field} at step {i}. Check window_action parameters.") from None
            op = args["action"].strip().lower()
            args["action"] = op
            if op not in ACTIONS | labels.ACTIONS | SEMANTIC | KEYBOARD | {"touch","close"}:
                raise ValueError(f"Unsupported action at step {i}.")
            try:
                self.session.preflight(initial,args)
            except ValueError as exc:
                raise ValueError(f"Step {i} failed validation. {exc}") from None
            if op == "touch" and initial.options["pointer_mode"] != "system":
                raise ValueError("Touch requires an initial system-mode observation.")
            eid = args["element_id"]
            if op=="close" and end != len(steps)-1:
                raise ValueError("close must be the final step.")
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
                        if args["coord_space"] == "root":
                            self.session.screen.root_point(tf,*p)
                        else:
                            self.session.screen.project(tf,*p)
            if op in SEMANTIC and not eid:
                raise ValueError(f"Step {i} requires an element_id.")
            prepared.append((i,end,args,expect,pixels))
        return prepared

    def batch(self, state_id, steps, screenshot_id, recheck_ms=0):
        if not 0 <= recheck_ms <= 5000:
            raise ValueError("Use recheck_ms between 0 and 5000.")
        s = self.session
        initial = s.require(state_id)
        prepared = self._prepare(initial,steps,screenshot_id)
        reports = []
        if initial.options["pointer_mode"] == "system" and any(
                args["action"] not in ("verify","wait_for_text") for _,_,args,_,_ in prepared):
            try:
                with s.safety.shared_input():
                    return self._run(initial,prepared,reports,recheck_ms)
            except HumanIntervention as stop:
                s.forget()
                if reports and not reports[-1]["ok"]:
                    reports[-1]["reason"] = "human_intervention"
                return {**stop.report(),"steps":reports},None
        return self._run(initial,prepared,reports,recheck_ms)

    def _run(self, initial, prepared, reports, recheck_ms):
        s = self.session
        state_id = initial.token
        image = None
        data = {}
        expected_focus = initial.focus
        started = time.perf_counter()
        for index,end,args,expect,pixels in prepared:
            op = args["action"]
            item = {"step":index,"action":op,"ok":False}
            if end != index:
                item["through"] = end
            reports.append(item)
            s.safety.check()
            try:
                obs = s.require(state_id)
                if time.perf_counter()-started > 20:
                    raise TimeoutError("Batch deadline reached.")
                self._live(initial,True)
                eid = (args.get("element_id") or "").lstrip("#")
                if op in ("verify","wait_for_text"):
                    data,raw = self._observe(obs)
                else:
                    if op in KEYBOARD and args.get("input_kind") != "shortcut" and (not expected_focus or obs.focus != expected_focus):
                        raise InterruptedTarget("focus_changed","Inspect focused_element before further keys.")
                    if pixels and (not obs.transform or obs.frame_key != initial.frame_key):
                        raise ValueError("Image changed. Reobserve before further pixel input.")
                    if eid:
                        was,now = initial.elements[eid],obs.elements.get(eid)
                        if not now or any(was.get(k) != now.get(k) for k in
                                          ("rect","automation_id","type","name","is_password")):
                            raise ValueError("Element changed.")
                    data,raw = s.act_observed(s.require(state_id),
                                              screenshot_id=obs.transform["id"] if pixels else None,**args)
                    item["dispatched"] = True
                    if data.get("result",{}).get("pointer_image") is not None:
                        item["pointer_image"] = data["result"]["pointer_image"]
                    if "delivery_warning" in data:
                        item["delivery_warning"] = data["delivery_warning"]
                    if "stable" in data:
                        item["stable"] = data["stable"]
                        if not data["stable"]:
                            item["reason"] = "stability_timeout"
                            data.update(steps=reports, ok=False, reason=item["reason"])
                            return self._final(initial,data,(raw,data) if raw else image)
                    if data.get("closed") or data.get("reason") == "modal_or_disabled" or data.get("closed") is False:
                        item["ok"] = bool(data.get("closed")) and not expect
                        data.update(steps=reports, ok=item["ok"] and end == prepared[-1][1])
                        return data, None
                    if data.get("refresh_error") or not s.last:
                        raise RuntimeError("Refresh failed.")
                    if op == "focus":
                        if not s.last.elements.get(eid,{}).get("focused"):
                            raise ValueError("Focus not acquired.")
                        expected_focus = s.last.focus
                data,image,matched,retries = self._assess(obs,expect,data,raw,image,args.get("timeout_ms",recheck_ms),
                                                          batch=True,deadline=started+20)
                if retries:
                    item["rechecks"] = retries
                # Some semantic controls take focus when invoked. Only an explicit
                # focus action or a successful focus assertion may redirect later keys.
                confirmed = matched and expect and expect.get("focused_element")
                target_focused = eid and s.last.elements.get(eid,{}).get("focused")
                if obs.focus and s.last.focus != obs.focus and not (target_focused or confirmed):
                    raise InterruptedTarget("focus_changed","Inspect focused_element before continuing.")
                if confirmed:
                    expected_focus = s.last.focus
                state_id = data["state_id"]
                if expect is not None:
                    item["matched"] = matched
                    if not item["matched"]:
                        item["error"] = "Expectation failed. Inspect the returned state."
                        break
                item["ok"] = True
            except Exception as exc:
                recovery = self._failure(initial,exc,True)
                item["error"] = type(exc).__name__
                if op in labels.ACTIONS and isinstance(exc,ValueError) and str(exc).startswith(("OCR text","Ambiguous OCR")):
                    item["error"] = str(exc)
                    recovery.update(reason="ocr_target_unavailable",next="Observe with ocr=true and use ocr_find. Do not replay earlier steps.")
                if isinstance(exc, ValueError) and str(exc) in {
                        "Element changed.",
                        "Image changed. Reobserve before further pixel input.", "Focus not acquired."}:
                    item["reason"] = str(exc)
                return {"ok":False,"steps":reports,**recovery},None
        s.safety.check()
        data.pop("result",None)
        data.update(ok=reports[-1]["ok"],steps=reports)
        return self._final(initial,data,image)
