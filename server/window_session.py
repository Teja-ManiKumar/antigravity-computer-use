"""One-use observations and guarded actions for the Antigravity MCP server."""
from __future__ import annotations

import hashlib
import math
import secrets
import time
from dataclasses import dataclass, replace
from typing import Any

from PIL import Image, ImageChops, ImageStat
import dialogs
import labels
from delivery import changed_bbox
import win_core
from window_capture import capture_window
from safety import HumanIntervention
from pointer import Gesture, ACTIONS, _wait
from window_pointer import WindowPointer, check_window


@dataclass
class Observation:
    token: str
    issued: float
    window: dict
    options: dict
    elements: dict
    focus: tuple
    transform: dict | None
    preview: Image.Image | None
    tree: tuple
    lines: dict
    frame_key: tuple | None
    ocr: dict | None
    ocr_key: tuple | None
    visible_ocr: list


def signature(items: dict) -> tuple:
    return tuple(tuple(m.get(k) for k in ("type", "name", "automation_id", "value", "focused",
                                          "selected", "enabled")) for m in items.values())


def _preview(img):
    # No image files. Keep only a bounded grayscale reference for drift checks.
    img = img.convert("L")
    img.thumbnail((1024, 1024), Image.Resampling.BILINEAR)
    return img


def _same_window(win, original):
    return all(win[k] == original[k] for k in ("hwnd", "pid", "class_name", "bounds", "title"))


def _changed(delta):
    if ImageStat.Stat(delta).mean[0] <= 12:
        return False
    # Ignore a thin blinking insertion caret, not general changes under the press.
    box = delta.point(lambda v: 255 if v > 24 else 0).getbbox()
    return not (box and box[2] - box[0] <= 2 and box[3] - box[1] >= 8)


def _stable_control(reference, first, second, point):
    """Keep a stationary, distinctive control usable over a moving background."""
    x, y = point
    if min(x, y, reference.width - x - 1, reference.height - y - 1) < 5:
        return False
    center = (x-5, y-5, x+6, y+6)
    low, high = reference.crop(center).getextrema()
    if high - low < 64:
        return False
    old = ImageChops.difference(reference, first)
    new = ImageChops.difference(reference, second)
    if max(d.crop(center).getextrema()[1] for d in (old, new)) > 12:
        return False
    motion = ImageChops.difference(first, second)
    stationary = motion.point(lambda value: 255 if value <= 12 else 0)
    fraction = stationary.histogram()[255] / (reference.width * reference.height)
    # Require both real motion outside the click and substantial stationary evidence.
    if not .20 <= fraction <= .85:
        return False
    return ImageChops.multiply(new, stationary).getextrema()[1] <= 24


def _hover_tint(reference, first, current):
    # Only a repeatable, bounded tint over the same high-contrast glyphs.
    # A moved edge, new tooltip or featureless patch is not evidence of a hover.
    if ImageChops.difference(first, current).getextrema()[1] > 3:
        return False
    if ImageChops.difference(reference, current).getextrema()[1] > 42:
        return False
    def mask(im):
        lo, hi = im.getextrema()
        if hi-lo < 80:
            return None
        return im.point(lambda v: 255 if v > (lo+hi)/2 else 0)
    old, new = mask(reference), mask(current)
    if old is None or new is None or min(old.histogram()[::255]) < 12:
        return False
    return ImageChops.difference(old, new).getbbox() is None


def _settle_ms(win, gesture):
    cls = win["class_name"].lower()
    if cls.startswith(("glfw", "chrome_widgetwin", "mozillawindow", "applicationframewindow",
                       "windows.ui.", "winuidesktop", "cascadia_hosting")):
        return 100
    if gesture and gesture.kind == "move":
        return 24
    return 34 if gesture else 55


def _density_hints(preview, tf, known):
    """Rank edge-rich tiles on undecorated pixels. These are zoom suggestions only."""
    w,h = preview.size
    if min(w,h) < 24:
        return []
    nx,ny = min(18,max(1,w//48)),min(14,max(1,h//40))
    base = preview.crop((0,0,w-1,h-1))
    scores = {}
    for offset in ((1,0,w,h-1),(0,1,w-1,h)):
        edges = ImageChops.difference(base,preview.crop(offset))
        tiles = edges.resize((nx,ny),Image.Resampling.BILINEAR)
        for i,score in enumerate(tiles.tobytes()):
            scores[i] = scores.get(i,0)+score
    iw,ih = tf["img_width"],tf["img_height"]
    hints = []
    for i in sorted(scores,key=scores.get,reverse=True):
        if scores[i] < 10 or len(hints) == 6:
            break
        row,col = divmod(i,nx)
        l,r = col*iw//nx,(col+1)*iw//nx
        t,b = row*ih//ny,(row+1)*ih//ny
        x,y = (l+r)//2,(t+b)//2
        if any(abs(x-p["x"]) < r-l and abs(y-p["y"]) < b-t for p in known+hints):
            continue
        if tf["origin_y"] + (y+.5)*tf["src_height"]/ih < tf["client_origin_screen"][1]:
            continue
        hints.append(dict(source="visual",confidence="low",region=[l,t,r-l,b-t],x=x,y=y))
    return hints


def validate_chords(action, keys, sequence, interval_ms, duration_ms):
    chords = sequence if action == "key_sequence" else [keys]
    if not 1 <= len(chords) <= 32 or not 0 <= interval_ms <= 500:
        raise ValueError("Use 1–32 chords with 0–500 ms between them.")
    hold = (duration_ms if duration_ms is not None else 400) if action == "hold_key" else 20
    if not 1 <= hold <= 5000:
        raise ValueError("Use hold_key duration_ms of 1–5000.")
    total = (len(chords)-1)*interval_ms
    for chord in chords:
        if not 1 <= len(chord) <= 6 or len({win_core.resolve_vk(k) for k in chord}) != len(chord):
            raise ValueError("Use up to six unique keys per chord.")
        total += hold + 15*(len(chord)-1)
    if total > 12000:
        raise ValueError("Split keyboard sequences longer than 12 seconds.")
    return chords,hold


class WindowSession:
    def __init__(self, screen, uia, safety, overlay):
        self.screen = screen
        self.uia = uia
        self.safety = safety
        self.overlay = overlay
        self.last: Observation | None = None
        self.local_pointer = None
        self.recent = []
        self.main_hwnd = None
        self.successful = []
        self.goal = None

    def forget(self):
        self.discard()
        self.local_pointer = None
        self.goal = None
        self.recent.clear()
        self.main_hwnd = None
        self.successful.clear()
        self.screen.invalidate()

    def remember(self, data):
        # Only IDs visible to the caller. No hidden batch or polling states.
        if (self.last and data.get("state_id") == self.last.token
                and data.get("ok",True) and data.get("matched",True)
                and not data.get("capture_error") and not data.get("refresh_error")):
            self.successful = [self.last.token] + self.successful[:3]

    def info(self):
        if self.safety.status()["aborted"]:
            self.forget()
        obs = self.last
        if obs and time.monotonic()-obs.issued > obs.options.get("ttl_s",120):
            self.discard()
            obs = None
        return {"state_id": obs.token if obs else None, "goal": self.goal,
                "main_hwnd": self.main_hwnd, "successful_state_ids": list(self.successful),
                "recent": [{"hwnd":h,"pid":p} for h,p in self.recent]}


    def discard(self):
        self.last = None

    def require(self, state_id):
        self.safety.check()
        obs = self.last
        if not obs or obs.token != state_id or time.monotonic() - obs.issued > obs.options.get("ttl_s",120):
            raise ValueError("Stale or expired state_id. Call get_window_state again.")
        return obs

    def zoom(self, state_id, screenshot_id, region, grid=False, show_cursor=False, space="image", grid_space="screen"):
        obs = self.require(state_id)
        if not obs.transform or obs.transform["id"] != screenshot_id:
            raise ValueError("Stale screenshot_id. Observe again.")
        if not _same_window(win_core.resolve_window(hwnd=obs.window["hwnd"]), obs.window):
            raise ValueError("Window changed. Observe again.")
        self.screen.check_layout(obs.transform)
        tf = obs.transform
        root = tf.get("root") or dict(state_id=obs.token, **{k:tf[k] for k in
            ("id","origin_x","origin_y","src_width","src_height","img_width","img_height")})
        area = self.screen.crop_box(root if space == "root" else tf, region)
        bbox = region if space=="root" or "root" not in tf else self.screen.root_box(root, area)
        options = dict(obs.options, area=area, root=root, parent_bbox=bbox, grid=grid,
                       grid_space=grid_space, show_cursor=show_cursor, include_screenshot=True)
        return self.observe(obs.window["hwnd"], previous=obs, force_image=True, **options)

    def _targets(self, elements, tf, rows, preview):
        targets = []
        for m in elements.values():
            r = m.get("rect")
            if not r or m["is_password"] or not m["enabled"] or m["type"] in ("Window","TitleBar","Pane"):
                continue
            point = self.screen.image_point(tf,r["cx"],r["cy"])
            if point:
                targets.append(dict(source="uia",element_id=m["id"],role=m["type"],x=point[0],y=point[1],
                                    confidence="high" if m.get("patterns") else "medium"))
        targets.sort(key=lambda t: t["confidence"] != "high")
        labels = [dict(source="ocr",confidence="low",x=r["x"],y=r["y"],text=r["text"][:64])
                  for r in rows[:16]]
        hints = []
        if len(targets) < 8 and not any(m["is_password"] for m in elements.values()):
            hints = _density_hints(preview,tf,targets+labels)
        return targets[:40-len(labels)-len(hints)] + labels + hints

    def observe(self, hwnd: int, previous: Observation | None = None, force_image=False, wait_stable_ms=0, **options):
        self.safety.check()
        cached = previous or self.last
        omit_pixels = options.pop("omit_pixels",False)
        force_image = force_image or options.pop("partial_image",False)
        if options.pop("force_output",False):
            force_image = True
            options["include_screenshot"] = True
        self.discard()
        self.screen.invalidate()
        options.setdefault("pointer_mode", "independent")
        if not options["include_text"] and options["include_screenshot"] is False:
            raise ValueError("Request accessibility text, a screenshot, or both.")
        if options["ocr"] and options["include_screenshot"] is False:
            raise ValueError("OCR requires include_screenshot=true.")
        started = time.monotonic()
        win = win_core.resolve_window(hwnd=hwnd)
        if not win["is_visible"] or win["is_minimized"] or win["is_cloaked"]:
            raise ValueError("Restore the window first.")
        if win_core.user32.GetAncestor(hwnd, 2) != hwnd:
            raise ValueError("Select a top-level window from list_windows.")
        data: dict[str, Any] = {"window": {k: win[k] for k in
            ("hwnd", "title", "pid", "process", "is_foreground", "enabled", "elevated")}}
        data["pointer_mode"] = options["pointer_mode"]
        if not win["enabled"]:
            return {**data, **dialogs.handoff(win, dialogs.child_modal(win))}, None
        if dialogs.confirmation(hwnd):
            data.update(overwrite_confirmation=True, next="Do not confirm a replacement. Leave this prompt to the user.")
        if self.local_pointer and _same_window(win, self.local_pointer[0]) and data["pointer_mode"] == "independent":
            data["pointer_screen"] = list(self.local_pointer[1])
        else:
            self.local_pointer = None
        lines = {}
        rows = []
        ocr = ocr_key = None
        image = preview = tf = frame_key = None
        document_info = ()
        elements, focus = {}, ()
        if options["include_text"]:
            try:
                snap = self.uia.snapshot_tree(hwnd, max_depth=options["max_depth"],
                                              max_elements=options["max_elements"],
                                              previous_ids=set(previous.elements) if previous else set())
                elements = {item["id"]: item for item in snap.pop("elements")}
                if snap["focused_element"] and win["is_foreground"]:
                    focus = self.uia.observed_token(snap["focused_element"])
                lines = dict(zip(elements, snap["tree"].split("\n")))
                snap.pop("hwnd")
                if previous and previous.lines and lines:
                    edits = [line for eid, line in lines.items() if previous.lines.get(eid) != line]
                    removed = [eid for eid in previous.lines if eid not in lines]
                    if len(edits) + len(removed) < len(lines) * .7:
                        snap.pop("tree")
                        snap["updated"] = "\n".join(edits)
                        snap["removed"] = removed
                if not snap["selected_elements"]:
                    snap.pop("selected_elements")
                document_info = (snap.get("document_text"), snap.get("selected_text"))
                if previous and previous.tree[1] == document_info and "updated" in snap:
                    snap.pop("document_text", None)
                    snap.pop("selected_text", None)
                if snap.get("document_text") == elements.get(snap["focused_element"], {}).get("value"):
                    snap.pop("document_text", None)
                data["accessibility"] = snap
            except Exception as exc:
                if options["include_screenshot"] is False:
                    raise
                elements, lines, focus = {}, {}, ()
                data["accessibility_error"] = str(exc)
        need_image = options.get("grounding") or options["include_screenshot"]
        if need_image is None:
            need_image = options["ocr"] or not any(
                m["type"] not in ("Window", "TitleBar", "Pane") and
                m["name"].lower() not in ("system", "minimize", "maximize", "restore", "close")
                for m in elements.values())
        if need_image:
            layout = self.screen.layout_key()
            if options.get("area") and previous:
                if win["bounds"] != previous.window["bounds"]:
                    raise ValueError("Window moved or resized. Observe again.")
                self.screen.check_layout(previous.transform)
            try:
                prior = None
                if (options["ocr"] and cached and cached.ocr and "error" not in cached.ocr
                        and cached.ocr_key and _same_window(win, cached.window)):
                    prior = cached.ocr_key
                if wait_stable_ms:
                    deadline = time.perf_counter() + wait_stable_ms / 1000
                    first, box, _ = capture_window(win)
                    last_sample = self.screen.native_crop(first, box, options.get("area"))[0]
                    data["stability_samples"] = 1
                    while True:
                        _wait(.09, self.safety.check)
                        img, box, ocr = capture_window(win, options["ocr"], prior)
                        sample = self.screen.native_crop(img, box, options.get("area"))[0]
                        if last_sample.size != sample.size:
                            raise ValueError("Window frame changed during stability check.")
                        data["stability_samples"] += 1
                        diff = ImageChops.difference(last_sample, sample)
                        data["stable"] = all(high <= 3 for _, high in diff.getextrema())
                        if data["stable"] or time.perf_counter() >= deadline:
                            break
                        last_sample = sample
                else:
                    img, box, ocr = capture_window(win, options["ocr"], prior)
                ocr_key = (img.size, img.info["digest"]) if options["ocr"] else None
                if prior and prior == ocr_key:
                    ocr = cached.ocr
                    data["ocr_reused"] = True
                origin = box["left"],box["top"]
                root = options.get("root")
                if root and (*origin,*img.size) != tuple(root[k] for k in ("origin_x","origin_y","src_width","src_height")):
                    raise ValueError("Source frame changed. Observe again.")
                img,box = self.screen.native_crop(img,box,options.get("area"))
                digest = ocr_key[1] if ocr_key and not options.get("area") else hashlib.sha256(img.tobytes()).digest()
                marker = win_core.get_cursor_pos() if options.get("show_cursor") else None
                frame_key = (box["left"],box["top"],img.size,digest,marker)
                if (not force_image and previous and previous.transform and previous.frame_key == frame_key
                        and options["compact_images"] and previous.transform["layout"] == layout):
                    prev = previous.transform
                    preview = previous.preview
                    tf = dict(prev, id=secrets.token_urlsafe(9), cursor_screen=list(win_core.get_cursor_pos()),
                              unchanged_from=prev.get("unchanged_from", prev["id"]))
                else:
                    preview = _preview(img)
                    raw, fmt, tf = self.screen.encode(img, box["left"], box["top"],
                            max_dim=0 if options.get("area") else min(4096, max(320, options["max_dim"])),
                            grid=options.get("grid",False),show_cursor=options.get("show_cursor",False),
                            window=win, remember=False, grid_space=options.get("grid_space","screen"),
                            encode_pixels=not omit_pixels)
                    image = (raw, fmt)
                if root:
                    tf["root"] = root
                    tf["parent_bbox_in_root"] = options["parent_bbox"]
                data["screenshot"] = tf
                if data["pointer_mode"] == "system":
                    data["pointer_screen"] = tf["cursor_screen"]
                if data.get("pointer_screen"):
                    data["pointer_image"] = self.screen.image_point(tf,*data["pointer_screen"])
                if ocr is not None:
                    protected = [m["rect"] for m in elements.values() if m["is_password"] and m.get("rect")]
                    allowed = []
                    for line in ocr.get("lines", []):
                        l,t,r,b = line["box"]
                        l,r = origin[0]+l,origin[0]+r
                        t,b = origin[1]+t,origin[1]+b
                        if any(l < m["right"] and r > m["left"] and b > m["top"] and t < m["bottom"]
                               for m in protected):
                            continue
                        allowed.append(line)
                        if root and (l < box["left"] or t < box["top"] or
                                     r > box["left"]+img.width or b > box["top"]+img.height):
                            continue
                        p = self.screen.image_point(tf, origin[0]+line["x"], origin[1]+line["y"])
                        if p:
                            words = []
                            for word, (a,b,c,d) in line.get("words", ()):
                                start = self.screen.image_point(tf, origin[0]+int(a), origin[1]+int(b))
                                end = self.screen.image_point(tf, origin[0]+math.ceil(c)-1, origin[1]+math.ceil(d)-1)
                                if start and end:
                                    words.append((word, (*start, *end)))
                            rows.append(dict(text=line["text"], x=p[0], y=p[1], words=words))
                    if protected:
                        ocr = dict(ocr, lines=allowed)
                    if image:
                        data["ocr"] = dict(ocr, lines=[dict(text=r["text"],x=r["x"],y=r["y"]) for r in rows])
                if options.get("grounding") and image:
                    data["targets"] = self._targets(elements, tf, rows, preview)
            except Exception as exc:
                if wait_stable_ms or options.get("area") or not data.get("accessibility"):
                    raise
                data["capture_error"] = str(exc) or type(exc).__name__
            if tf and (tf["layout"] != layout or self.screen.layout_key() != layout):
                raise ValueError("Display layout changed during capture. Observe again.")
        current = win_core.resolve_window(hwnd=hwnd)
        if not _same_window(current, win) or current["is_foreground"] != win["is_foreground"]:
            raise RuntimeError("Window changed during observation. Observe again.")
        self.safety.check()
        identity = (win["hwnd"],win["pid"])
        self.recent = [identity] + [i for i in self.recent if i != identity][:7]
        if options.get("goal") is not None:
            self.goal = options.pop("goal")
            self.main_hwnd = hwnd
        elif self.main_hwnd is None:
            self.main_hwnd = hwnd
        self.last = Observation(secrets.token_urlsafe(12), time.monotonic(), win, options,
                                elements, focus, tf, preview, (signature(elements), document_info), lines, frame_key, ocr, ocr_key, rows)
        data.update(state_id=self.last.token, expires_in_s=options.get("ttl_s",120),
                    elapsed_ms=round((time.monotonic()-started)*1000))
        return data, image

    def _check(self, obs, independent=False):
        self.safety.check()
        win = obs.window
        if independent:
            check_window(win)
            if win["is_foreground"] and win_core.user32.GetForegroundWindow() != win["hwnd"]:
                raise RuntimeError("Target no longer active. Observe again before background input.")
        else:
            win_core.check_target(win["hwnd"], win["pid"])
        if win_core.get_window_bounds(win["hwnd"]) != win["bounds"]:
            raise ValueError("Target moved or resized. Observe again.")

    def _check_pixels(self, obs, paths):
        tf = obs.transform
        earlier = None
        for attempt in range(2):
            img, box, _ = capture_window(obs.window)
            img,box = self.screen.native_crop(img, box, obs.options.get("area"))
            if (box["left"], box["top"], *img.size) != (
                    tf["origin_x"], tf["origin_y"], tf["src_width"], tf["src_height"]):
                raise ValueError("Window frame changed. Observe again.")
            new = _preview(img)
            if not obs.preview or new.size != obs.preview.size:
                raise ValueError("Window image size changed. Observe again.")
            for px, py in {p for points in paths for p in (points[0], points[-1])}:
                ix = int((px - box["left"] + .5) * new.width / img.width)
                iy = int((py - box["top"] + .5) * new.height / img.height)
                crop = (max(0, ix-18), max(0, iy-14), min(new.width, ix+19), min(new.height, iy+15))
                current = new.crop(crop)
                reference = obs.preview.crop(crop)
                if _changed(ImageChops.difference(current, reference)):
                    if (earlier is not None and obs.options.get("hover_guard")
                            and _hover_tint(reference, earlier.crop(crop), current)):
                        continue
                    if earlier is not None and _stable_control(reference, earlier.crop(crop), current,
                                                                (ix-crop[0], iy-crop[1])):
                        continue
                    break
            else:
                return
            if not attempt:
                earlier = new
                self.safety.check()
                time.sleep(.045)
        raise ValueError("Content at this point changed. Observe again or target an accessible element.")

    def _dispatch(self, obs, gesture, paths, via, *, viewport_child=None):
        win = obs.window
        independent = obs.options["pointer_mode"] == "independent"
        local = WindowPointer(win, lambda: self._check(obs, True), self.overlay) if independent else None
        def guard(point):
            self._check(obs)
            win_core.check_target(win["hwnd"], win["pid"], point)
            if viewport_child and win_core.user32.WindowFromPoint(win_core.POINT(*point)) != viewport_child:
                raise RuntimeError("Viewport control changed. Observe again.")

        # Reject invalid batches before the first press. Keep each stroke on its starting control.
        targets = []
        for points in paths:
            target = None
            for p in points:
                if local:
                    self.safety.check()
                    child = local.target(p)
                    if target is not None and target != child:
                        raise ValueError("Independent drag must stay within one control.")
                    target = child
                else:
                    guard(p)
            targets.append(target)
        self.discard()
        if via == "image" and (gesture.kind != "move" or obs.options.get("ocr")):
            self._check_pixels(obs, paths)
        self.screen.check_layout(obs.transform)
        for points, target in zip(paths, targets):
            if local:
                previous = self.local_pointer
                self.local_pointer = None
                local.perform(gesture, points, target, previous[1] if previous and previous[2] == target else None)
                self.local_pointer = win, points[-1], target
            else:
                gesture.perform(points, guard, precise=bool(viewport_child))
        end = paths[-1][-1]
        if not local and not viewport_child:
            self.overlay.flash_point(*end, label=gesture.kind, duration_ms=280)
        result = {"action": gesture.kind, "via": "mouse" if via == "element" else via,
                  "cursor": list(end if local else win_core.get_cursor_pos())}
        if local:
            result["delivery"] = "window_messages"
        if gesture.kind == "draw":
            result["strokes"] = len(paths)
        return result

    def _pointer(self, obs, gesture, screenshot_id, x, y, x2, y2, path, strokes):
        tf = obs.transform
        if not tf or not screenshot_id or tf["id"] != screenshot_id:
            raise ValueError("Provide the screenshot_id from this state.")
        if gesture.kind == "draw":
            if any(v is not None for v in (x, y, x2, y2, path)):
                raise ValueError("Use strokes alone with draw.")
            if (not strokes or len(strokes) > 96 or sum(map(len, strokes)) > 4096
                    or any(len(line) < 2 or any(len(p) != 2 for p in line) for line in strokes)):
                raise ValueError("Use 1–96 strokes, each with at least two [x,y] pairs, up to 4096 points.")
            paths = [[self.screen.project(tf, *p) for p in line] for line in strokes]
            length = sum(math.dist(a, b) for line in paths for a, b in zip(line, line[1:]))
            if length > 64000 or gesture.duration_ms * len(paths) > 12000:
                raise ValueError("Split long drawings into smaller batches.")
            return self._dispatch(obs, gesture, paths, "image")
        if x is None or y is None:
            raise ValueError("Use image pixels x and y.")
        points = [self.screen.project(tf, x, y)]
        if gesture.kind == "drag":
            if x2 is None or y2 is None:
                raise ValueError("Drag requires x2 and y2.")
            if path:
                if len(path) > 128 or any(len(pair) != 2 for pair in path):
                    raise ValueError("Use up to 128 intermediate [x,y] waypoints.")
                points.extend(self.screen.project(tf, *pair) for pair in path)
            points.append(self.screen.project(tf, x2, y2))
            if sum(math.dist(a,b) for a,b in zip(points,points[1:])) > 64000:
                raise ValueError("Split long drags into smaller gestures.")
        elif x2 is not None or y2 is not None or path:
            raise ValueError("Only drag takes x2, y2 and path.")
        return self._dispatch(obs, gesture, [points], "image")

    def preflight(self, obs, args):
        action = args["action"] = args["action"].strip().lower()
        alias = args.pop("value", None)
        if alias is not None:
            if action != "set_value" or args["text"] is not None:
                raise ValueError("Use value only for set_value, instead of text. Supply just one.")
            args["text"] = alias
        if (action in ("type","set_value","click_text","hover_text")) != (args["text"] is not None):
            raise ValueError(f"{action} requires text." if args["text"] is None else f"{action} does not accept text.")
        if (action in ("hotkey","hold_key")) != (args["keys"] is not None):
            raise ValueError("keys is required only for hotkey and hold_key.")
        if (action == "key_sequence") != (args["sequence"] is not None):
            raise ValueError("sequence is required only for key_sequence.")
        if (action == "draw") != (args["strokes"] is not None) or (action == "touch") != (args["contacts"] is not None):
            raise ValueError("draw requires strokes and touch requires contacts. Omit these on other actions.")
        if action != "touch" and args["pressure"] is not None:
            raise ValueError("pressure requires action=touch.")
        if action != "drag" and any(args[k] is not None for k in ("path","x2","y2")):
            raise ValueError("Only drag takes x2, y2 and path.")
        if action == "set_value" and not args["element_id"]:
            raise ValueError("set_value requires an element_id and text or value.")
        if action not in ACTIONS | labels.ACTIONS and (
                args["button"]!="left" or args["click_count"]!=1 or any(args[k] for k in
                ("modifiers","dx","dy","scroll_x","scroll_y","hold_before_ms"))):
            raise ValueError("Mouse arguments require a pointer action.")
        if action not in ACTIONS and (args["x"] is not None or args["y"] is not None):
            raise ValueError("x and y require a pointer action.")
        if args["element_id"] and (action in ("draw","drag","touch","close","hotkey","key_sequence","hold_key")
                                    or args["x"] is not None or args["y"] is not None):
            raise ValueError("Do not combine element_id with coordinates or an incompatible action.")
        if action == "touch":
            paths = args["contacts"]
            if (not 1 <= len(paths) <= 2 or not 1 <= len(paths[0]) <= 128
                    or any(len(line)!=len(paths[0]) for line in paths)
                    or (args["pressure"] is not None and not 1 <= args["pressure"] <= 1024)
                    or (args["duration_ms"] is not None and not 1 <= args["duration_ms"] <= 5000)):
                raise ValueError("Use 1–2 equal touch paths, 1–128 points, pressure 1–1024 and duration_ms 1–5000.")
        if action == "draw":
            paths = args["strokes"]
            if (not 1 <= len(paths) <= 96 or any(len(line)<2 for line in paths)
                    or sum(map(len,paths))>4096 or args["x"] is not None or args["y"] is not None):
                raise ValueError("Use strokes alone, 1–96 paths with at least 2 points and at most 4096 points total.")
        if not 0 <= args["wait_exit_ms"] <= 10000 or (action != "close" and args["wait_exit_ms"] != 100):
            raise ValueError("wait_exit_ms requires close and must be 0–10000.")
        if args["settle_ms"] is not None and not 0 <= args["settle_ms"] <= 10000:
            raise ValueError("settle_ms must be 0–10000 after input.")
        if not 0 <= args["wait_stable_ms"] <= 5000:
            raise ValueError("wait_stable_ms must be 0–5000.")
        if action in labels.ACTIONS:
            labels.validate(obs, args["text"], args["region"], args["match_index"])
            if any(args[k] is not None for k in ("element_id","x","y","x2","y2","path","strokes","contacts")) or args["coord_space"] != "image":
                raise ValueError("Text targets take text and optional region and offsets, without coordinates or element_id.")
        elif args["region"] is not None or args["match_index"] is not None or args["offset_x"] or args["offset_y"] or not args["exact"]:
            raise ValueError("Use text options only with click_text or hover_text.")
        mode = args.get("pointer_mode") or obs.options["pointer_mode"]
        if args["restore_cursor"] and (mode != "system" or action not in ACTIONS | labels.ACTIONS):
            raise ValueError("restore_cursor requires a system pointer action.")
        if args["ignore_hover_change"] and action not in ("click_text","click","double_click","right_click","middle_click"):
            raise ValueError("ignore_hover_change requires a click.")
        if args["input_kind"] == "shortcut":
            chord = tuple(k.casefold() for k in (args["keys"] or ()))
            if action != "hotkey" or chord not in {
                    ("f2",),("f3",),("f5",),("esc",),("escape",),("alt","f4"),
                    ("ctrl","s"),("ctrl","shift","s"),("ctrl","k"),("ctrl","o"),
                    ("left",),("right",),("up",),("down",)}:
                raise ValueError("Unsupported shortcut. Use an allowed app hotkey or observe a focused control.")
        if action == "type" and (not args["text"] or any(ord(c)<32 for c in args["text"])):
            raise ValueError("type requires literal text without control characters.")
        if action in ("hold_key","hotkey","key_sequence"):
            validate_chords(action, args["keys"], args["sequence"], args["interval_ms"], args["duration_ms"])
        if action in ACTIONS | labels.ACTIONS:
            op = {"click_text":"click", "hover_text":"hover"}.get(action,action)
            g = Gesture.parse(op, args["button"], args["click_count"], args["modifiers"], args["dx"], args["dy"],
                              args["scroll_x"], args["scroll_y"], args["duration_ms"], args["hold_before_ms"])
            if mode == "independent" and 18 in g.modifiers:
                raise ValueError("Alt requires system mode.")

    def act(self, *, state_id, **options):
        obs = self.require(state_id)
        self.preflight(obs, options)
        mode = options.get("pointer_mode") or obs.options["pointer_mode"]
        if mode == "system":
            try:
                with self.safety.shared_input():
                    return self.act_observed(obs, **options)
            except HumanIntervention as stop:
                self.forget()
                return stop.report(), None
        return self.act_observed(obs, **options)

    def act_observed(self, obs, *, action, element_id, screenshot_id, x, y, x2, y2, button, dx, dy,
            duration_ms, text, keys, settle_ms, modifiers, click_count, scroll_x, scroll_y, path,
            strokes=None, pointer_mode=None, compact_images=None, coord_space="image",
            sequence=None, interval_ms=40, contacts=None, pressure=None, hold_before_ms=0, expect_close=False, wait_exit_ms=100,
            wait_stable_ms=0, ignore_hover_change=False, restore_cursor=False, input_kind="text",
            region=None, exact=True, match_index=None, offset_x=0, offset_y=0):
        started = time.perf_counter()
        obs = replace(obs, options=dict(obs.options))
        # The caller owns the shared input scope for the entire action or batch.
        if wait_stable_ms:
            obs.options["include_screenshot"] = True
        if ignore_hover_change:
            obs.options["hover_guard"] = True
        win = obs.window
        action = action.strip().lower()
        requested = action
        if action in labels.ACTIONS:
            if screenshot_id is not None and screenshot_id != obs.transform["id"]:
                raise ValueError("Stale screenshot_id. Observe again.")
            x,y = labels.target(obs,text,region,exact,match_index,offset_x,offset_y)
            screenshot_id = obs.transform["id"]
            action = "click" if action == "click_text" else "hover"
            text = None
        if pointer_mode is not None:
            if pointer_mode not in ("independent", "system") or action not in ACTIONS:
                raise ValueError("Choose independent or system mode for a pointer action.")
            obs.options["pointer_mode"] = pointer_mode
        if action == "touch":
            if obs.options["pointer_mode"] != "system":
                raise ValueError("Touch needs pointer_mode=system in the observed foreground window.")
            if (not contacts or len(contacts)>2 or any(not 1 <= len(line) <= 128
                    or any(len(p)!=2 for p in line) for line in contacts)):
                raise ValueError("Use one or two touch paths with 1–128 image points each.")
        elif contacts is not None or pressure is not None:
            raise ValueError("Contacts and pressure require a touch action.")
        if compact_images is not None:
            obs.options["compact_images"] = compact_images
        if (strokes is not None) != (action == "draw"):
            raise ValueError("Only draw requires strokes.")
        independent = action in ACTIONS and obs.options["pointer_mode"] == "independent"
        if not independent and not win["is_foreground"]:
            raise ValueError("Target was in background. Call focus_window then get_window_state.")
        try:
            dialogs.guard(win["hwnd"])
            win_core.check_integrity(win)
            if not _same_window(win_core.resolve_window(hwnd=win["hwnd"]), win):
                raise ValueError("Target changed since observation. Observe again.")
            self.screen.check_layout(obs.transform)
            self._check(obs, independent)
        except Exception:
            self.discard()
            raise
        if coord_space == "root":
            if not obs.transform or screenshot_id != obs.transform["id"]:
                raise ValueError("Root points require the current screenshot_id.")
            def root_pair(p):
                if len(p)!=2 or None in p:
                    raise ValueError("Use both x and y in root space.")
                return self.screen.root_point(obs.transform,*p)
            if x is not None or y is not None:
                x,y = root_pair((x,y))
            if x2 is not None or y2 is not None:
                x2,y2 = root_pair((x2,y2))
            path = [root_pair(p) for p in path] if path else path
            strokes = [[root_pair(p) for p in line] for line in strokes] if strokes else strokes
            contacts = [[root_pair(p) for p in line] for line in contacts] if contacts else contacts
        if coord_space == "normalized":
            tf = obs.transform
            if not tf or not screenshot_id:
                raise ValueError("Normalized coordinates require an observed image.")
            def scale(v, axis):
                if v is None:
                    return None
                if not 0 <= v <= 1:
                    raise ValueError("Normalized coordinates must be between 0 and 1.")
                return v * (tf["img_"+axis]-1)
            def pairs(line):
                return [[scale(a,"width"),scale(b,"height")] for a,b in line]
            x,x2 = scale(x,"width"),scale(x2,"width")
            y,y2 = scale(y,"height"),scale(y2,"height")
            path = pairs(path) if path else path
            strokes = [pairs(line) for line in strokes] if strokes else strokes
            contacts = [pairs(line) for line in contacts] if contacts else contacts
        pointing = any(v is not None for v in (screenshot_id, x, y, x2, y2, path))
        gesture = None
        if action in ACTIONS:
            gesture = Gesture.parse(action, button, click_count, modifiers, dx, dy, scroll_x, scroll_y, duration_ms, hold_before_ms)
        elif hold_before_ms or button != "left" or dx or dy or modifiers or scroll_x or scroll_y or click_count != 1:
            raise ValueError("Mouse arguments require a pointer action.")
        origin = win_core.get_cursor_pos() if restore_cursor else None
        if element_id is not None and action != "type":
            if pointing or action not in (ACTIONS - {"drag","draw"}) | {
                    "invoke", "toggle", "select", "expand", "collapse", "set_value", "focus", "scroll_into_view"}:
                raise ValueError("Choose one element action without image coordinates.")
            eid = element_id.lstrip("#")
            if eid not in obs.elements:
                raise ValueError("Element does not belong to this observation.")
            if action == "set_value" and dialogs.file_edit(win, obs.elements[eid]):
                if not text or any(ord(ch)<32 for ch in text):
                    raise ValueError("Filename requires nonempty literal text without control characters.")
            self.discard()
            rect = obs.elements[eid]["rect"]
            if gesture:
                rect = self.uia.act(eid, action, strict=True, point_only=True,
                                    abort_check=lambda: self._check(obs, independent))
                result = self._dispatch(obs, gesture, [[(rect["cx"], rect["cy"])]], "element")
                result["element_id"] = eid
            else:
                result = self.uia.act(eid, action, text=text, strict=True, abort_check=lambda: self._check(obs))
            if rect and not gesture:
                self.overlay.flash_rect(rect["left"], rect["top"], rect["width"], rect["height"],
                                        label=f"{action} #{eid}", duration_ms=340)
        elif input_kind == "shortcut" and not pointing:
            self.discard()
            # Query just the focused control. Recheck before each key down.
            focus = self.uia.focus_token(win["hwnd"])
            if not focus or (obs.focus and obs.focus != focus):
                raise ValueError("Cannot verify an unchanged unprotected shortcut target.")
            def check_shortcut():
                self._check(obs)
                if self.uia.focus_token(win["hwnd"]) != focus:
                    raise ValueError("Focused control changed. Observe again.")
                self._check(obs)
            win_core.press_hotkey(keys, on_self_esc=self.safety.mark_self_esc, abort_check=check_shortcut)
            result = {"action":action, "via":"shortcut"}
        elif action in ("type", "hotkey", "hold_key", "key_sequence") and not pointing:
            focused = next((m for m in obs.elements.values() if m.get("focused")), None)
            if not obs.focus or not focused or focused["is_password"]:
                raise ValueError("First observe an unprotected focused control with include_text=true.")
            def check_focus():
                self._check(obs)
                if self.uia.focus_token(win["hwnd"]) != obs.focus:
                    raise ValueError("Focused control changed. Observe again.")
                self._check(obs)
            check_focus()
            if action == "type":
                if element_id is not None and element_id.lstrip("#") != focused["id"]:
                    raise ValueError("Provide the current focused_element ID.")
                if not focused["enabled"] or (focused["type"] not in ("Edit", "Document", "ComboBox")
                        and not (element_id and focused["type"] in ("Custom", "Pane", "Text", "Group"))):
                    raise ValueError("Focus an editor. For a custom input surface pass its focused_element ID.")
                if not text or any(ord(ch) < 32 for ch in text):
                    raise ValueError("Use literal text. Send Enter, Tab and other controls as separate hotkeys.")
                self.discard()
                count = win_core.type_unicode_text(text, abort_check=check_focus, chunk_size=24)
                result = {"action": action, "chars": count}
            else:
                chords,hold = validate_chords(action, keys, sequence, interval_ms, duration_ms)
                self.discard()
                for i, chord in enumerate(chords):
                    if i:
                        _wait(interval_ms / 1000, lambda: self._check(obs))
                    win_core.press_hotkey(chord, on_self_esc=self.safety.mark_self_esc,
                                          abort_check=check_focus, hold_ms=hold)
                result = {"action":action,"chords":len(chords)}
        elif action == "close" and not pointing:
            self.discard()
            result = win_core.request_close(win,wait_exit_ms,self.safety.check)
            self.safety.log("window_action",{"op":"close","hwnd":win["hwnd"]})
            if settle_ms:
                _wait(settle_ms/1000,self.safety.check)
            return dict(result=result, ok=bool(result.get("closed")), **{
                k:v for k,v in result.items() if k not in ("ok","still_exists")}), None
        elif action == "touch":
            import touch
            if not obs.transform or screenshot_id != obs.transform["id"] or any(
                    v is not None for v in (x,y,x2,y2,path)):
                raise ValueError("Use the current screenshot_id and contacts alone for touch.")
            paths = [[self.screen.project(obs.transform,*p) for p in line] for line in contacts]
            def guard(point):
                self._check(obs)
                win_core.check_target(win["hwnd"],win["pid"],point)
            for line in paths:
                for p in line:
                    guard(p)
            if (not 1 <= (pressure if pressure is not None else 512) <= 1024
                    or not 1 <= (duration_ms if duration_ms is not None else 250) <= 5000
                    or any(len(line)!=len(paths[0]) for line in paths)):
                raise ValueError("Use equal touch paths with pressure 1–1024 and duration_ms 1–5000.")
            self.discard()
            self._check_pixels(obs,paths)
            default = 55 if len(paths[0])==1 else 250
            result = touch.perform(paths,duration_ms if duration_ms is not None else default,
                                   pressure if pressure is not None else 512,guard)
        elif gesture:
            result = self._pointer(obs, gesture, screenshot_id, x, y, x2, y2, path, strokes)
        else:
            raise ValueError("Unsupported action or incompatible target. Observe again.")
        if "cursor" in result:
            result["pointer_screen"] = result["cursor"]
            result["pointer_image"] = self.screen.image_point(obs.transform,*result["cursor"]) if obs.transform else None
        if requested in labels.ACTIONS:
            result.update(action=requested, via="ocr", target_image=[x,y])
        obs.options.pop("hover_guard",None)
        if origin is not None:
            self.safety.check()
            if obs.transform and obs.transform["layout"] != self.screen.layout_key():
                raise ValueError("Display changed after input. Cursor restoration cancelled.")
            # move_mouse samples the guarded cursor under the send lock.
            result["cursor_restored"] = win_core.move_mouse(*origin, abort_check=self.safety.check) == origin
        dispatched = time.perf_counter()
        self.safety.log("window_action", {"op": action, "hwnd": win["hwnd"]})
        if settle_ms is None:
            settle_ms = _settle_ms(win, gesture)
        _wait(settle_ms / 1000, self.safety.check)
        slept = int((time.perf_counter()-dispatched)*1000)
        self.safety.check()
        try:
            if expect_close:
                end = time.perf_counter()+1.2
                while win_core.user32.IsWindow(win["hwnd"]) and time.perf_counter()<end:
                    if dialogs.child_modal(win):
                        break
                    _wait(.035, self.safety.check)
                if not win_core.user32.IsWindow(win["hwnd"]):
                    return dict(result=result, ok=True, closed=True, hwnd=win["hwnd"]), None
            current = win_core.resolve_window(hwnd=win["hwnd"])
            if current["pid"] != win["pid"] or current["class_name"] != win["class_name"]:
                raise RuntimeError("Window identity changed.")
            child = dialogs.child_modal(current)
            if child or not current["enabled"]:
                return dict(result=result, **dialogs.handoff(current, child)), None
            data, image = self.observe(win["hwnd"], previous=obs, wait_stable_ms=wait_stable_ms, **obs.options)
            if not self.last:
                return dict(data, result=result), None
            data["settle_elapsed_ms"] = slept
            data["observation_ms"] = data["elapsed_ms"]
            data["elapsed_ms"] = round((time.perf_counter()-started)*1000)
            if data.get("stable") is False:
                data.update(ok=False, reason="stability_timeout", next="Inspect the latest frame. Do not replay.")
            if expect_close:
                data.update(ok=False, closed=False, next="Close not observed. Inspect the window before continuing.")
        except Exception as exc:
            self.discard()
            return {"result": result, "verified": False, "refresh_error": str(exc),
                    "next": "Input dispatched. Inspect windows before retrying."}, None
        self.safety.check()
        data["result"] = result
        data["changes"] = {
            "title": win["title"] != self.last.window["title"],
            "foreground": self.last.window["is_foreground"] != win["is_foreground"],
            "accessibility": self.last.tree != obs.tree if obs.elements and self.last.elements else None,
            "pixels": None,
        }
        if obs.frame_key and self.last.frame_key:
            data["changes"]["pixels"] = obs.frame_key != self.last.frame_key
            if data["changes"]["pixels"]:
                data["changes"]["changed_bbox"] = changed_bbox(obs,self.last)
            if (independent and obs.frame_key[:-1] == self.last.frame_key[:-1]
                    and not any(data["changes"].get(k) for k in ("title","accessibility","foreground"))):
                data["delivery_warning"] = "no_observed_effect"
                data["next"] = "Verify the result. Some apps poll the physical cursor. Never replay or switch modes automatically."
            elif independent and win["class_name"].casefold().startswith("glfw"):
                data["delivery_warning"] = "may_require_physical_cursor"
        return data, image
