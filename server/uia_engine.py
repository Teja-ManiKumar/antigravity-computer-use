"""Single-threaded STA Windows UI Automation engine with compact #eN element cache."""

from __future__ import annotations

import concurrent.futures
import threading
import time
from typing import Any

import uiautomation as auto

import dialogs
import win_core
from win_core import focus_window

INTERACTIVE_TYPES = {
    "ButtonControl",
    "CheckBoxControl",
    "ComboBoxControl",
    "DataItemControl",
    "DocumentControl",
    "EditControl",
    "HyperlinkControl",
    "ListItemControl",
    "MenuItemControl",
    "RadioButtonControl",
    "SliderControl",
    "SpinnerControl",
    "SplitButtonControl",
    "SplitButtonControl",
    "TabItemControl",
    "TreeItemControl",
}

TEXT_TYPES = {"TextControl", "TitleBarControl", "StatusBarControl", "ToolTipControl", "HeaderItemControl"}


def _safe_rect(ctrl: Any) -> dict[str, int] | None:
    try:
        r = ctrl.BoundingRectangle
        w = int(r.right - r.left)
        h = int(r.bottom - r.top)
        if w <= 0 or h <= 0:
            return None
        return {
            "left": int(r.left),
            "top": int(r.top),
            "right": int(r.right),
            "bottom": int(r.bottom),
            "width": w,
            "height": h,
            "cx": int(r.left + w // 2),
            "cy": int(r.top + h // 2),
        }
    except Exception:
        return None


def _is_password(ctrl: Any) -> bool:
    try:
        return bool(ctrl.IsPassword)
    except Exception:
        return True  # Do not read values if the provider cannot establish sensitivity.


def _rid(ctrl: Any) -> tuple:
    try:
        return tuple(ctrl.GetRuntimeId())
    except Exception:
        return ()


def _selection(ctrl: Any) -> bool:
    try:
        return bool(ctrl.GetSelectionItemPattern().IsSelected)
    except Exception:
        return False


def _document(ctrl: Any) -> dict:
    if _is_password(ctrl):
        return {}
    result = {}
    try:
        tp = ctrl.GetTextPattern()
        if tp:
            result["document_text"] = tp.DocumentRange.GetText(2500)
            selected = tp.GetSelection()
            if selected:
                result["selected_text"] = selected[0].GetText(800)
    except Exception:
        pass
    return {k: v for k, v in result.items() if v}


def _supported_patterns(ctrl: Any) -> list[str]:
    patterns: list[str] = []
    checks = (
        ("invoke", "GetInvokePattern"),
        ("value", "GetValuePattern"),
        ("toggle", "GetTogglePattern"),
        ("expand_collapse", "GetExpandCollapsePattern"),
        ("select", "GetSelectionItemPattern"),
        ("scroll_item", "GetScrollItemPattern"),
    )
    for label, method in checks:
        try:
            getter = getattr(ctrl, method, None)
            if getter is not None and getter() is not None:
                patterns.append(label)
        except Exception:
            pass
    return patterns


def _read_value(ctrl: Any) -> str | None:
    if _is_password(ctrl):
        return "[REDACTED_PASSWORD]"
    try:
        vp = ctrl.GetValuePattern()
        if vp is not None:
            val = vp.Value
            if val:
                return str(val)[:160]
    except Exception:
        pass
    try:
        if ctrl.ControlTypeName == "ToggleControl" or ctrl.ControlTypeName in ("CheckBoxControl", "RadioButtonControl"):
            tp = ctrl.GetTogglePattern()
            if tp is not None:
                return f"toggle={tp.ToggleState}"
    except Exception:
        pass
    return None


def _serialize_ctrl(ctrl: Any, el_id: str, depth: int, include_patterns: bool = True) -> dict[str, Any]:
    rect = _safe_rect(ctrl)
    ctype = ""
    name = ""
    aid = ""
    cls = ""
    enabled = True
    try:
        ctype = ctrl.ControlTypeName or ""
        name = (ctrl.Name or "").replace("\r", " ").replace("\n", " ").strip()[:160]
        aid = (ctrl.AutomationId or "").replace("\r", " ").replace("\n", " ")[:100]
        cls = (ctrl.ClassName or "")[:80]
        enabled = bool(ctrl.IsEnabled)
    except Exception:
        pass
    info: dict[str, Any] = {
        "id": el_id,
        "depth": depth,
        "type": ctype.removesuffix("Control"),
        "name": "[password]" if _is_password(ctrl) else name,
        "automation_id": aid,
        "class_name": cls,
        "enabled": enabled,
        "is_password": _is_password(ctrl),
        "rect": rect,
    }
    val = _read_value(ctrl)
    if val is not None:
        info["value"] = val
    if include_patterns:
        info["patterns"] = _supported_patterns(ctrl)
    return info


class UIAEngine:
    """Runs all COM/UIA operations on a single dedicated STA worker thread."""

    def __init__(self) -> None:
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="cu-uia")
        self._local = threading.local()
        self._counter = 0
        # Only touched on the STA worker thread!
        self._elements: dict[str, tuple] = {}
        self._active_hwnd = None
        self._initialized = False

    def _ensure_init(self) -> None:
        if not self._initialized:
            auto.InitializeUIAutomationInCurrentThread()
            auto.SetGlobalSearchTimeout(1.5)
            self._initialized = True

    def _submit(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        cancelled = threading.Event()
        deadline = time.monotonic() + 12
        def _runner() -> Any:
            self._ensure_init()
            self._local.cancelled = cancelled
            self._local.deadline = deadline
            self._check_time()
            return fn(*args, **kwargs)

        future = self._executor.submit(_runner)
        try:
            return future.result(timeout=12.0)
        except TimeoutError as exc:
            cancelled.set()
            future.cancel()
            raise TimeoutError("UI Automation timed out. Outcome unknown. Reobserve before retrying.") from exc

    def _check_time(self) -> None:
        if self._local.cancelled.is_set() or time.monotonic() > self._local.deadline:
            raise TimeoutError("Expired UIA request.")

    def _begin(self, hwnd: int, reset: bool) -> None:
        if reset or self._active_hwnd != hwnd:
            self._elements.clear()
        self._active_hwnd = hwnd
        current = win_core.resolve_window(hwnd=hwnd)
        if not current["enabled"]:
            raise ValueError("Disabled owner. Inspect the owned dialog separately.")
        self._pid = current["pid"]
        self._file_candidate = current["class_name"] == "#32770"

    def filename_matches(self, hwnd, rid, text):
        def read():
            ctrl = auto.GetFocusedControl()
            return bool(ctrl and not _is_password(ctrl) and _rid(ctrl) == tuple(rid)
                        and ctrl.GetTopLevelControl().NativeWindowHandle == hwnd
                        and ctrl.GetValuePattern().Value == text)
        return self._submit(read)

    def observed_token(self, eid: str) -> tuple:
        return self._submit(lambda: self._elements[eid][4])

    def focus_token(self, hwnd: int) -> tuple:
        def _read():
            ctrl = auto.GetFocusedControl()
            if ctrl is None or _is_password(ctrl) or ctrl.GetTopLevelControl().NativeWindowHandle != hwnd:
                return ()
            return _rid(ctrl)
        return self._submit(_read)

    def _register(self, ctrl: Any, hwnd: int, depth: int, reuse=None) -> dict[str, Any]:
        rid = _rid(ctrl)
        el_id = reuse.pop(rid, None) if reuse and rid else None
        if not el_id:
            self._counter += 1
            el_id = f"e{self._counter}"
        meta = _serialize_ctrl(ctrl, el_id, depth)
        if self._file_candidate and meta["type"]=="Edit" and not meta["is_password"] and not meta["automation_id"].startswith("System."):
            parent = ctrl
            for _ in range(5):
                if parent.AutomationId == "FileNameControlHost":
                    meta["filename_edit"] = True
                    break
                parent = parent.GetParentControl()
                if parent is None or parent.NativeWindowHandle == hwnd:
                    break
        self._elements[el_id] = (ctrl, hwnd, meta, self._pid, rid)
        # Bound cache size to avoid retaining thousands of stale COM proxies.
        if len(self._elements) > 1500:
            oldest = next(iter(self._elements))
            self._elements.pop(oldest, None)
        return meta

    def snapshot_tree(
        self,
        hwnd: int,
        max_depth: int = 5,
        max_elements: int = 120,
        interactive_only: bool = True,
        include_text: bool = True,
        clear_cache: bool = True,
        previous_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        def _work() -> dict[str, Any]:
            reuse = {entry[4]: eid for eid, entry in self._elements.items()
                     if previous_ids and eid in previous_ids and entry[1] == hwnd and entry[4]}
            self._begin(hwnd, clear_cache)
            root = auto.ControlFromHandle(int(hwnd))
            if root is None:
                raise ValueError(f"UIA could not attach to HWND {hwnd}")
            items: list[dict[str, Any]] = []
            lines: list[str] = []
            cap = max(1, min(400, int(max_elements)))
            dcap = max(1, min(12, int(max_depth)))

            focus = None
            selected = []
            document = {}
            visited = 0
            budget = time.monotonic() + 4.0
            def full():
                return len(items) >= cap or visited >= 1500 or time.monotonic() > budget

            focus_ctrl = None
            focus_rid = ()
            try:
                candidate = auto.GetFocusedControl()
                if (candidate is not None and candidate.GetTopLevelControl().NativeWindowHandle == hwnd
                        and not candidate.IsOffscreen and win_core.user32.GetForegroundWindow() == hwnd):
                    focus_ctrl = candidate
                    focus_rid = _rid(candidate)
            except Exception:
                pass

            def _walk(node: Any, depth: int, only: bool = False) -> None:
                nonlocal visited, focus, document
                if full() or depth > dcap:
                    return
                visited += 1
                try:
                    focused = bool(focus_rid and not focus and node.HasKeyboardFocus and _rid(node) == focus_rid)
                except Exception:
                    focused = False
                try:
                    ctype = node.ControlTypeName or ""
                    offscreen = bool(node.IsOffscreen)
                    name = (node.Name or "").strip()
                    aid = (node.AutomationId or "").strip()
                except Exception:
                    return

                keep = False
                if depth == 0:
                    keep = True
                elif not interactive_only:
                    keep = bool(name or aid or ctype in INTERACTIVE_TYPES)
                elif ctype in INTERACTIVE_TYPES:
                    keep = True
                elif include_text and ctype in TEXT_TYPES and name:
                    keep = True

                if (keep or focused) and not offscreen:
                    rect = _safe_rect(node)
                    if rect is not None or depth == 0:
                        meta = self._register(node, int(hwnd), depth, reuse)
                        items.append(meta)
                        if focused:
                            focus = meta["id"]
                            meta["focused"] = True
                        if "select" in meta.get("patterns", []) and _selection(node):
                            selected.append(meta["id"])
                            meta["selected"] = True
                        if include_text and (focused or (ctype == "DocumentControl" and not document)):
                            document = _document(node) or document
                            if focused and ctype == "EditControl" and not meta["is_password"] and not document:
                                document = {"document_text": meta.get("value", "")}
                        indent = "  " * min(depth, 6)
                        parts = [f"#{meta['id']} {meta['type']}"]
                        if meta["name"]:
                            parts.append(f'"{meta["name"]}"')
                        if meta["automation_id"]:
                            parts.append(f"aid={meta['automation_id']}")
                        if meta.get("filename_edit"):
                            parts.append("[filename]")
                        if meta.get("value") is not None:
                            parts.append(f'val="{str(meta["value"]).replace(chr(10), " ").replace(chr(13), " ")}"')
                        if focused:
                            parts.append("[focus]")
                        if meta.get("selected"):
                            parts.append("[selected]")
                        if meta["patterns"]:
                            parts.append("{" + ",".join(meta["patterns"]) + "}")
                        if not meta["enabled"]:
                            parts.append("[disabled]")
                        if rect and previous_ids is None:
                            parts.append(f"@({rect['cx']},{rect['cy']})")
                        lines.append(indent + " ".join(parts))

                if not only and depth < dcap and not full():
                    try:
                        child = node.GetFirstChildControl()
                        while child is not None and not full():
                            _walk(child, depth + 1)
                            child = child.GetNextSiblingControl()
                    except Exception:
                        pass

            _walk(root, 0)
            limited = full()
            if not focus and focus_ctrl is not None and focus_rid and time.monotonic() < budget:
                if len(items) >= cap:
                    evicted = items.pop()["id"]
                    self._elements.pop(evicted, None)
                    if evicted in selected:
                        selected.remove(evicted)
                    lines.pop()
                visited = 0
                _walk(focus_ctrl, 0, only=True)
            return {
                "hwnd": int(hwnd),
                "count": len(items),
                "truncated": limited,
                "focused_element": focus,
                "selected_elements": selected,
                **document,
                "tree": "\n".join(lines),
                "elements": items,
            }

        return self._submit(_work)

    def find_elements(
        self,
        hwnd: int,
        query: str = "",
        control_type: str | None = None,
        automation_id: str | None = None,
        max_results: int = 20,
        max_depth: int = 10,
    ) -> list[dict[str, Any]]:
        def _work() -> list[dict[str, Any]]:
            root = auto.ControlFromHandle(int(hwnd))
            if root is None:
                raise ValueError(f"UIA could not attach to HWND {hwnd}")
            self._begin(hwnd, False)
            q = (query or "").strip().lower()
            ct_q = (control_type or "").strip().lower().removesuffix("control")
            aid_q = (automation_id or "").strip().lower()
            results: list[dict[str, Any]] = []
            visited = 0
            limit_visit = 1500
            deadline = time.monotonic() + 5
            cap = max(1, min(100, int(max_results)))
            dcap = max(1, min(15, int(max_depth)))

            def _walk(node: Any, depth: int) -> None:
                nonlocal visited
                if time.monotonic() >= deadline:
                    visited = limit_visit
                    return
                if len(results) >= cap or visited >= limit_visit or depth > dcap:
                    return
                visited += 1
                try:
                    ctype = (node.ControlTypeName or "").removesuffix("Control")
                    name = node.Name or ""
                    aid = node.AutomationId or ""
                    offscreen = bool(node.IsOffscreen)
                except Exception:
                    return

                ct_ok = not ct_q or ct_q == ctype.lower()
                aid_ok = not aid_q or aid_q in aid.lower()
                q_ok = not q or q in name.lower() or q in aid.lower()
                if depth > 0 and not offscreen and ct_ok and aid_ok and q_ok and (q or ct_q or aid_q):
                    if _safe_rect(node) is not None:
                        results.append(self._register(node, int(hwnd), depth))

                if depth < dcap and len(results) < cap and visited < limit_visit:
                    try:
                        child = node.GetFirstChildControl()
                        while child is not None and len(results) < cap and visited < limit_visit:
                            _walk(child, depth + 1)
                            child = child.GetNextSiblingControl()
                    except Exception:
                        pass

            _walk(root, 0)
            return results

        return self._submit(_work)

    def get_element_meta(self, element_id: str) -> dict[str, Any]:
        eid = element_id.lstrip("#").strip()

        def _work() -> dict[str, Any]:
            if eid not in self._elements:
                raise ValueError(f"Unknown element_id {element_id!r}. Call ui_tree or find_ui_elements first.")
            ctrl, hwnd, meta, pid, rid = self._elements[eid]
            rect = _safe_rect(ctrl)
            return {**meta, "hwnd": hwnd, "rect": rect}

        return self._submit(_work)

    def act(
        self,
        element_id: str,
        action: str,
        text: str | None = None,
        clear: bool = True,
        abort_check: Any = None,
        strict: bool = False,
        point_only=False,
    ) -> dict[str, Any]:
        eid = element_id.lstrip("#").strip()
        act = action.strip().lower()

        def _work() -> dict[str, Any]:
            if abort_check is not None:
                abort_check()
            if eid not in self._elements:
                raise ValueError(f"Unknown element_id {element_id!r}. Call ui_tree or find_ui_elements first.")
            ctrl, hwnd, meta, pid, rid = self._elements[eid]
            def apply_pattern(method, *args):
                check()
                if not method(*args, waitTime=0):
                    raise RuntimeError(f"UI Automation {act} failed. Verify before retrying.")

            def check():
                self._check_time()
                if abort_check:
                    abort_check()
                if strict and not point_only:
                    win_core.check_target(hwnd, pid)
            live = win_core.resolve_window(hwnd=hwnd)
            dialogs.guard(hwnd)
            if live["pid"] != pid or (rid and rid != _rid(ctrl)):
                raise ValueError("Stale element. Observe again.")
            if not live["enabled"] or not ctrl.IsEnabled or (act != "scroll_into_view" and ctrl.IsOffscreen):
                raise ValueError("Element disabled or offscreen.")
            if strict:
                required = {"invoke": "invoke", "set_value": "value", "toggle": "toggle",
                            "select": "select", "expand": "expand_collapse",
                            "collapse": "expand_collapse", "scroll_into_view": "scroll_item"}
                if act in required and required[act] not in meta.get("patterns", []):
                    raise ValueError(f"Element does not support {act}. Choose an advertised action.")
                if not rid or _safe_rect(ctrl) != meta["rect"] or ctrl.GetTopLevelControl().NativeWindowHandle != hwnd:
                    raise ValueError("Element moved or changed. Observe again.")
                current = _serialize_ctrl(ctrl, eid, 0, False)
                if any(current.get(k) != meta.get(k) for k in ("name", "automation_id", "type", "value", "is_password")):
                    raise ValueError("Element changed. Observe again.")
            if (meta["is_password"] or _is_password(ctrl)) and act in ("set_value", "type"):
                raise ValueError("Manual input required in a password control.")
            check()

            if point_only:
                if not strict or not meta["rect"] or meta["is_password"]:
                    raise ValueError("Element has no usable pointer target.")
                return meta["rect"]

            # Scroll into view first if supported and offscreen or requested.
            if act == "scroll_into_view":
                sip = ctrl.GetScrollItemPattern()
                if sip is None:
                    raise RuntimeError(f"Element #{eid} does not support ScrollItemPattern.")
                apply_pattern(sip.ScrollIntoView)
                time.sleep(0.08)
                return {"element_id": eid, "action": act, "rect": _safe_rect(ctrl)}

            if act == "focus":
                if not strict:
                    focus_window(hwnd)
                check()
                if not ctrl.SetFocus():
                    raise RuntimeError("UI Automation focus failed. Observe again.")
                return {"element_id": eid, "action": act, "rect": _safe_rect(ctrl)}

            if act == "invoke":
                ip = getattr(ctrl, "GetInvokePattern", lambda: None)()
                if ip is not None:
                    apply_pattern(ip.Invoke)
                    return {"element_id": eid, "action": "invoke", "via": "uia_pattern", "rect": _safe_rect(ctrl)}
                # Fallback to physical click below.
                act_eff = "click"
            elif act == "toggle":
                tp = getattr(ctrl, "GetTogglePattern", lambda: None)()
                if tp is not None:
                    apply_pattern(tp.Toggle)
                    return {"element_id": eid, "action": "toggle", "via": "uia_pattern", "state": int(tp.ToggleState)}
                act_eff = "click"
            elif act == "expand":
                ep = ctrl.GetExpandCollapsePattern()
                if ep is None:
                    raise RuntimeError(f"Element #{eid} does not support ExpandCollapsePattern.")
                apply_pattern(ep.Expand)
                return {"element_id": eid, "action": "expand", "via": "uia_pattern"}
            elif act == "collapse":
                ep = ctrl.GetExpandCollapsePattern()
                if ep is None:
                    raise RuntimeError(f"Element #{eid} does not support ExpandCollapsePattern.")
                apply_pattern(ep.Collapse)
                return {"element_id": eid, "action": "collapse", "via": "uia_pattern"}
            elif act == "select":
                sp = getattr(ctrl, "GetSelectionItemPattern", lambda: None)()
                if sp is not None:
                    apply_pattern(sp.Select)
                    return {"element_id": eid, "action": "select", "via": "uia_pattern"}
                act_eff = "click"
            elif act == "set_value":
                if text is None:
                    raise ValueError("text is required for set_value")
                if dialogs.file_edit(live, meta):
                    if not text or any(ord(ch) < 32 for ch in text):
                        raise ValueError("Filename requires nonempty literal text without control characters.")
                    if meta["type"] != "Edit" or not rid:
                        raise ValueError("Select the filename Edit (aid=1001), not its container.")
                    check()
                    win_core.check_target(hwnd, pid)
                    if not ctrl.SetFocus():
                        raise RuntimeError("Could not focus the filename edit.")
                    return {"_filename": (hwnd, pid, rid)}
                vp = getattr(ctrl, "GetValuePattern", lambda: None)()
                if vp is not None and not vp.IsReadOnly:
                    apply_pattern(vp.SetValue, text)
                    return {"element_id": eid, "action": "set_value", "via": "uia_pattern", "chars": len(text)}
                if vp is not None or strict:
                    raise ValueError("No writable ValuePattern. Focus an editable control and type explicitly.")
                act_eff = "type"
            else:
                act_eff = act

            if strict and act_eff != act:
                raise ValueError("Unsupported pattern. Choose an explicit click from a new state.")
            if not strict:
                check()
                focus_window(hwnd)
            rect = _safe_rect(ctrl)
            if not rect:
                raise RuntimeError(f"Element #{eid} has no visible bounding rectangle.")
            cx, cy = rect["cx"], rect["cy"]

            if act_eff == "type" and (text is None or meta["type"] not in ("Edit", "Document", "ComboBox")):
                raise ValueError("Provide text and an editable control.")
            if act_eff in ("click", "double_click", "right_click", "type"):
                check()
                return {"_physical": (act_eff, hwnd, pid, rid, cx, cy)}
            raise ValueError(f"Unsupported element action: {action!r}")

        return self._submit(_work)

    def close(self) -> None:
        def release():
            self._elements.clear()
            if self._initialized:
                auto.UninitializeUIAutomationInCurrentThread()
                self._initialized = False
        try:
            self._executor.submit(release).result(timeout=1)
        except (RuntimeError, TimeoutError):
            pass
        finally:
            self._executor.shutdown(wait=False, cancel_futures=True)
