"""Win32 dialog identity and ownership checks. Never infer permission from a title."""
from pathlib import Path

import win32gui as gui
import win32con as wc


def child_modal(win):
    hwnd = win["hwnd"]
    foreground = gui.GetForegroundWindow()
    if foreground and gui.GetWindow(foreground, wc.GW_OWNER) == hwnd:
        return foreground
    if not win["enabled"]:
        import win_core
        owned = [w["hwnd"] for w in win_core.list_windows(include_untitled=True)
                 if w["owner_hwnd"] == hwnd and w["enabled"]]
        if len(owned) == 1:
            return owned[0]
    return None


def file_edit(dialog, meta):
    return (dialog["class_name"] == "#32770" and meta["type"] in ("Edit", "ComboBox")
            and (meta.get("filename_edit") or meta["automation_id"] in {"1001", "FileNameControlHost", "1148", "1152"}))


def confirmation(hwnd):
    # Native Save As confirmation uses an owned dialog. Fail closed even when
    # the title is localized or the prompt does not expose a native Yes button.
    if not hwnd or gui.GetClassName(hwnd) != "#32770":
        return False
    owner = gui.GetWindow(hwnd, wc.GW_OWNER)
    # DirectUI buttons can all have native ID 0. Do not guess a choice
    # by ID, language or order. Treat nested standard dialogs conservatively.
    return bool(owner and gui.GetClassName(owner) == "#32770")


def guard(hwnd):
    if confirmation(hwnd):
        raise ValueError("Possible file overwrite confirmation. Leave it to the user. Do not confirm or retry.")


def handoff(win, child):
    return dict(ok=False, reason="modal_or_disabled", dialog_hwnd=child, child_modal_hwnd=child,
                parent_hwnd=win["hwnd"], overwrite_confirmation=bool(child and confirmation(child)),
                next="Inspect child_modal_hwnd with get_window_state. Leave overwrite prompts to the user. Do not replay.")


def controls(obs, saving):
    if not obs.window["is_foreground"] or obs.window["class_name"] != "#32770":
        raise ValueError("Observe the foreground Windows file dialog with activate=true and include_text=true.")
    fields, buttons = [], []
    for m in obs.elements.values():
        if not m["enabled"] or m["is_password"]:
            continue
        if m["type"] == "Edit" and file_edit(obs.window, m):
            fields.append(m["id"])
        if (m["automation_id"] == "1" and m["type"] in ("Button","SplitButton") and "invoke" in m["patterns"]
                and m["name"].replace("&","").strip().casefold() == ("save" if saving else "open")):
            buttons.append(m["id"])
    if len(fields)!=1 or len(buttons)!=1:
        raise ValueError("Need one filename Edit and an unambiguous Save or Open button. Inspect the dialog with max_elements=400, max_depth=12.")
    return fields[0], buttons[0]


def file_action(session, schema, state_id, path, saving, submit):
    wanted = Path(path)
    if (not wanted.is_absolute() or wanted.is_reserved() or path.startswith("\\\\")
            or str(wanted) != path or ".." in wanted.parts or not wanted.name
            or wanted.name.endswith((" ", ".")) or any(ch in '<>:"|?*' or ord(ch)<32 for ch in path[3:])
            or not wanted.parent.is_dir()):
        raise ValueError("Use a literal absolute local file path in an existing directory.")
    if saving and submit and not wanted.suffix:
        raise ValueError("Supply an explicit file extension before submitting Save.")
    if not saving and not wanted.is_file():
        raise ValueError("Open requires an existing local file.")
    obs = session.require(state_id)
    field, button = controls(obs, saving)
    if saving and submit and (wanted.exists() or wanted.is_symlink()):
        return dict(ok=False, submitted=False, overwrite_required=True, state_id=obs.token,
                    next="Choose a new filename or leave replacement to the user."), None

    def act(snapshot, action, eid, **kwargs):
        step = schema(action=action, element_id=eid, **kwargs).model_dump()
        session.preflight(snapshot,step)
        return session.act_observed(snapshot, screenshot_id=None, **step)

    data,image = act(obs,"set_value",field,text=path)
    if not session.last or not data.get("result",{}).get("filename_verified"):
        data.update(ok=False,submitted=False)
        return data,image
    refreshed = session.last
    new_field, new_button = controls(refreshed, saving)
    if (new_field != field or new_button != button or not refreshed.focus or
            not refreshed.elements[field].get("focused") or
            not session.uia.filename_matches(obs.window["hwnd"],refreshed.focus,path)):
        session.discard()
        raise ValueError("Filename or dialog changed after typing. Inspect without submitting.")
    if submit:
        if saving and (wanted.exists() or wanted.is_symlink()):
            data.update(ok=False, submitted=False, overwrite_required=True)
            return data,image
        data,image = act(refreshed,"invoke",button,expect_close=True,settle_ms=160)
        # The intermediate state was never sent to the caller.
        if "accessibility" in data and session.last:
            snap = data["accessibility"]
            snap.pop("updated",None)
            snap.pop("removed",None)
            snap["tree"] = "\n".join(session.last.lines.values())
    data.update(verified_edit_path=path,submitted=submit)
    return data,image
