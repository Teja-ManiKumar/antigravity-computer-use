---
name: computer-use
description: Operate Windows desktop apps with compact accessibility state, an independent mouse, guarded clicks, a freeform shared desktop mouse with cross-app drag and drop, painting and sketching, keyboard input or local OCR. Use for native UI testing and desktop workflows.
---

# Computer Use on Windows

Use the computer-use-win tools. Keep replies small and inspect the result of every meaningful action.

## Freeform desktop mouse

Use desktop_mouse directly for an authorized shared desktop task, including crossing apps, moving and resizing windows, navigating popups, drawing, and arbitrary held-button paths. No window selection or pointer_mode is needed. Use the independent window workflow when the user wants to keep using their cursor.

1. Call desktop_mouse() or limit the physical capture with region=[left,top,width,height]. Read screenshot.id, cursor_image, cursor_shape, foreground_hwnd and under_cursor_hwnd. Standard cursor shapes can indicate text, a hand, resizing, a crosshair or a forbidden drop. Treat custom and hidden as unknown. A status-only call uses include_screenshot=false.
2. Supply that screenshot_id once and use measured image points. For example, on a verified viewport, desktop_mouse(screenshot_id=id, steps=[{"action":"down","button":"middle","x":320,"y":210},{"action":"move","path":[[360,220],[405,180],[448,214]],"duration_ms":310},{"action":"up","button":"middle"}], include_screenshot=true). Replace all sample coordinates with points from the current image. Add key_down and key_up with key="shift", "ctrl" or "alt" for a held modifier. A wait step takes duration_ms.
3. Use drag with x,y, optional path, x2,y2 and optional target_hwnd and drop_hwnd to transfer between two visible apps. Use draw with strokes=[[[x,y],[x,y],...],...] for a sketch. For scrolling, scroll_y is positive down and scroll_x positive right in wheel units. Use 120 per notch. For a menu, right_click with include_screenshot=true, inspect the popup and click the item using the new screenshot_id. Confirm results visually. Input delivery alone cannot verify application behavior.
4. Skip intermediate images for predictable motion. Each relative offset is physical and measured from the cursor at the beginning of that step. Without screenshot_id the default is physical screen coordinates. Normalized points use the current desktop image. Never mix window and desktop IDs.
5. Finish with up in the same call. For a split drag set keep_down_ms=15000 with down. A later move keeps that hold without extending it. Use around_cursor=320 to see the area under the pointer. The returned image has its own screenshot.id and local pixels. Finish with up at the cursor or pass path, optional x,y endpoint, duration_ms and modifiers to up. Use release for all owned inputs. Check held_buttons and hold_remaining_ms. A timeout releases and pauses. Never auto-resume. Do not restore the cursor during a hold. Stop on partial failure and inspect before proceeding. Keep file dialogs on their verified helpers.

6. For a cubic curve use curve="cubic" and two controls followed by an endpoint per segment. A draw stroke includes its start. For drag use x,y for the start and put the triples in path. For move and up the start is the current cursor. Use linear waypoints for corners. Use a Space drag only on a verified canvas with that binding, modifiers=["space"] and the foreground target_hwnd. Space can activate a focused control.
7. For slow redraws set region=[left,top,width,height] in physical screen pixels with wait_for="change_and_stable". Inspect effect and the final crop. A timeout means the outcome needs inspection. Never repeat a delivered action on that basis. For a cheap check only, add include_screenshot=false. Do not infer the selected item or geometry from a change flag.

## Find one window

Use list_windows(query="Calculator", compact=true). Match a single title and process. Include minimized windows when needed. For a missing app, use list_apps(query="Calculator"), pass its exact command to launch_app and rediscover the window. Never pick the first ambiguous match.

An independent mouse can work inside a compatible visible window even when another window covers it. For shared mouse, keyboard or semantic control add activate=true to get_window_state. If focus changes during a gesture, observe again. Choose the intended child dialog separately using owner_hwnd. Stop at an elevation, authentication or other protected prompt.

## Who controls the mouse

Prefer pointer_mode="independent" for compatible background windows or when the user wants the real cursor left alone. For shared control confined to one window, start with get_window_state(hwnd=..., pointer_mode="system", activate=true). During shared actions or batches, external movement over three physical pixels or a sampled mouse button mismatch pauses control and releases server-held inputs. Human takeover is automatic. Resume is manual.

On reason="human_intervention", stop immediately. Tell the user that you yielded the mouse. Leave the pointer and focus where they are. Do not retry, switch to independent mode, dismiss a dialog, or resume on a timer. Check control_state(action="status") if needed. Only after the user explicitly says to continue, call control_state(action="resume"), select the intended window again and get a fresh observation. Check for partial effects before planning the next action. Historical IDs and earlier coordinates are invalid.

## Observe once, then act

1. Call get_window_state(hwnd=...). Start with the compact text. The default adds a window image if UI Automation exposes no useful controls. Set include_screenshot=false to guarantee text only. Increase max_depth or max_elements if truncated.
2. Inspect accessibility.tree. Each row has an ID, role, name and available patterns. Prefer invoke, toggle, select, expand, collapse or set_value. Pass one state_id and element_id to window_action, for example window_action(state_id=latest, element_id="e12", action="invoke"). Use only real IDs from the response.
3. Each successful action normally returns the next observation. A tree replaces the prior tree. For updated lines, replace or insert by ID, drop removed IDs, retain other rows, and use the NEW state_id. If you lose track, request a fresh state. Check the actual value, selected item, dialog or image. Change flags alone cannot prove success.
4. For typing, focus the field and inspect the refreshed focused_element. Use action="type" with literal text, or action="hotkey" with keys=["ctrl","a"] or ["enter"]. These target the observed focus. On a custom input surface (Custom, Text, Group or Pane), pass the exact focused_element as element_id with type. Send control keys separately. Never put passwords, tokens or private keys into a tool. Do not use a batch for an uncertain sequence.

## Choose a view

Use the smallest useful view. For visual inspection use get_window_state with view="scout" (800 px maximum) or "focus" (up to 4096 px). Add grounding=true for UIA centers. Add ocr=true for recognized text and secondary candidates. Confidence is a heuristic. A label can be static. Confirm what a control does before using it.

Use zoom with the current state_id, screenshot_id and region=[left,top,width,height] in the returned image. Inspect the new native crop. Its (0,0) is the top left. Pass the crop IDs to window_action. To exit a crop, request a fresh window state. coord_space="normalized" maps each axis from 0 to 1 across the current image. Grid labels default to screen pixels. Use grid_space="image" to read image coordinates.

For multi-monitor orientation use desktop_status, then screenshot(view="scout",monitor_index=...) when relevant. Omit monitor_index for the entire virtual desktop only when needed. A legacy screenshot zoom takes only screenshot_id and region. Select a window for guarded control. list_windows(shell=true,compact=true) discovers visible shell surfaces. The tray entry uses the taskbar HWND and gives the child region separately. Never assume a particular shell layout.

## File dialogs and close

Inspect get_window_state(hwnd=dialog, activate=true, include_text=true, max_depth=12, max_elements=400). Verify the process, parent and operation. For a standard English dialog, use file_dialog_save(state_id=latest, path=absolute_path) or file_dialog_open. Both type into a verified filename edit and stage by default. Read verified_edit_path, directory and file type. An authorized submit=true repeats validation. Use an explicit extension for Save. No automatic overwrite. If an existing destination is reported, choose a new name or yield. A set_value(text=...) or set_value(value=...) action on the recognized filename Edit uses keyboard entry and reports filename_verified. No helper proves a file was written by the application.

On modal_or_disabled, follow child_modal_hwnd into a fresh get_window_state. Keep the main HWND pinned. A nested standard prompt may require human review even if localized. For an intentional closing action set expect_close=true. For a direct WM_CLOSE use action="close", wait_exit_ms=1500. Inspect closed, exited and child_modal_hwnd separately. Never force an exit.

## OCR menus and fast observations

For an ImGui canvas use get_window_state(hwnd=target, include_text=false, ocr=true, view="focus", include_image=false). Confirm the menu with ocr_find(state_id=latest,text="View"). Its current image centers are zero-based. For duplicates use region=[x,y,w,h] or inspect match_index. Exact case-insensitive word spans are the default. Use offset_x or offset_y only when the nearby target is verified. hover_text and click_text use text, without x,y. One window_batch can use [{"action":"click_text","text":"View"},{"action":"wait_for_text","text":"Show Vortex Wake Lines","timeout_ms":2000},{"action":"click_text","text":"Show Vortex Wake Lines","settle_ms":250}]. Confirm actual effects separately. A separate menu HWND needs its own observation.

On delivery_warning inspect actual effects. Apps may poll the real pointer. Never infer a missed click from unchanged pixels alone. When shared input is authorized, use pointer_mode="system", activate=true and opt in to restore_cursor=true on a short pointer action. Restoration follows successful input and yields to human intervention. Never switch automatically.

Use wait_stable_ms=800 for a static GPU panel. A timeout stops the batch. For a known stationary menu label with a delayed highlight, ignore_hover_change=true only tolerates a small repeatable tint. A different label still requires reobservation. Use input_kind="shortcut" on a foreground hotkey, for example keys=["f2"] or ["ctrl","s"]. It checks live focus without crawling a tree. Text still needs include_text=true and verified editable focus.

For a panel click, use observe_region=[x,y,width,height] or changed_region_crop=true. Inspect changes.changed_bbox and image_region. The image_region offset is relative to the current screenshot. Add it to local panel coordinates before acting. An ordinary zoom supplies parent_bbox_in_root and supports coord_space="root" inside the crop. Use save_to with a new absolute local PNG and include_image=false to export without paying for image delivery. A capture_burst grid is only for inspection.

Filter list_windows by process, exclude_process or pid. launch_app supports executable-only env and detach. With return_state=true verify the PID match. A forwarded launch can return only a window candidate. Do not relaunch to recover a missing observation.

## Design and viewport work

For authorized shared navigation use get_window_state(hwnd=..., activate=true, pointer_mode="system", goal="model", include_text=false, include_screenshot=true). Confirm the active keymap. Choose blender, unreal, onshape, solidworks, fusion360, siemens_nx or solid_edge. Inspect the active tool, document and viewport first. Avoid property fields and gizmos.

Use viewport_action(state_id=latest, screenshot_id=current, profile="blender", action="orbit", region=[left,top,width,height], x=start_x, y=start_y, x2=end_x, y2=end_y). Use full-image pixels. Pan uses the same arguments. Zoom takes signed ticks (+up) without endpoints except Unreal, which uses Alt+right drag to the endpoint. Select sends one left click at x,y. Add the image_region offset to crop coordinates for the next full image action.

Check viewport.changed, viewport.stable, new IDs and the actual result. Independently confirm object identity, dimensions and selection before editing. Stop on an inconclusive result. Never automatically retry or resume a paused gesture. Use ordinary window_action for a verified custom binding.

1. Pin the intended main window with get_window_state(hwnd=..., goal="model", view="scout", grounding=true). Add ocr=true for labels when safe. For an empty tree, use include_text=false for the canvas. A visual target is an edge-rich region to zoom. Infer no command from its center. Inspect the tool, view and actual selectable surface.
2. On a ribbon, pass the current state_id, screenshot.id and region to zoom. Use the native crop to pick a target, act once and inspect the returned crop. For a different panel use zoom(space="root") with the newest IDs and a rectangle measured in the original image. screenshot.root records the original dimensions, screen origin and IDs. Older IDs never authorize actions. Default space="image" nests a crop. Reobserve after layout changes.
3. For a pan or orbit, confirm the app binding first. If it calls for Shift+middle, use one drag with button="middle", modifiers=["shift"], hold_before_ms=90, duration_ms=170 and measured x,y, path and x2,y2. hold_before_ms accepts 0–2000 and defaults to 0. For an outline with multiple paths use one draw. Stay within one client control. If a viewport ignores messages, stop and inspect before considering authorized shared input.
4. For dimensions prefer the actual UIA field and set_value if supported. Otherwise observe a safe keyboard focus with activate=true and include_text=true. Use a documented shortcut instead of guessing a small icon. In a known edit, use Ctrl+A then type the new literal value. Check the field with expect={"element_id":field,"value_equals":"10"}. Separate shortcuts that change focus or open a dialog.
5. Group deterministic steps only. A draw step can use expect={"region":[left,top,width,height],"pixels":"changed"} then a verify step with pixels="stable" in the same region. For a panel with repeated labels, scope text to its rectangle. View the resulting geometry and check meaningful values before continuing.

Image x,y starts at the encoded top-left. For each axis use origin + min(src-1, floor((i+0.5)*src/img)) for physical screen position. Width and height scale independently. Subtract screenshot.client_origin_screen for the top-level client position. The server converts to child client pixels. Never feed screen or client points into a guarded image action or multiply by DPI. Screen coordinates can be negative.

## Plan and verify

Use window_batch for short predictable sequences in one window. Pass the current state_id, the initial screenshot_id for pixel steps and steps containing window_action fields. Choose the mode in the observation. Example steps for a known edit are [{"action":"focus","element_id":"e5"},{"action":"type","text":"demo","expect":{"element_id":"e5","value_contains":"demo"}}]. Replace example IDs with real ones. Use single actions for decisions, external side effects, dialogs or uncertain focus changes.

A step can use expect with text, title_contains, element_id, focused_element or value_contains paired with element_id. Checks are conjunctive. value_equals is case-sensitive and requires an element_id and a value shorter than 160 characters. region uses integer current-image pixels. Scoped text checks use local UIA and OCR centers, excluding window and document text. title_contains always checks the whole title. pixels accepts changed or unchanged relative to the step input, or stable for two fresh samples at least 90 ms apart. Whole-image checks compare native pixels. Regional checks use a bounded grayscale preview and can miss small or color-only changes. Use window_batch(recheck_ms=800) to poll unmet checks without replaying input. The default is 0, maximum 5000 ms per step. Use verify_window(state_id=...,expect={"text":"Complete"},timeout_ms=2500) to wait for slow changes without repeating input. Always read the latest state ID. ok confirms dispatch and any requested checks. Review the actual result. If a batch stops, inspect the reports. Earlier steps may already have taken effect. Never replay the sequence.

For timed keys use hold_key with keys and duration_ms, or key_sequence with sequence=[["ctrl","a"],["right"]] and interval_ms. Use 1–32 chords of 1–6 unique keys, interval_ms of 0–500 and at most 12 seconds requested timing. hold_key lasts 1–5000 ms. Keep one verified focus. For page scrolling use pageup or pagedown on the intended focused surface. Use scroll_into_view on a supported element. A positive duration_ms on scroll splits wheel deltas. Within a batch, down with x,y, optional move steps and a matching up form one bounded gesture. Put button, duration_ms, optional drag hold_before_ms and modifiers on down.

Touch requires an observed foreground window with pointer_mode="system". Use action="touch", screenshot_id, contacts=[[[x,y]]] for a tap, two points in one path for a swipe, or two equally sampled paths for a pinch. Pressure is optional. Never silently replace independent input with touch. A failed gesture may have partially completed.

Use session_info to recover the current state reference and recent window handles. Reobserve if the display or context is uncertain. Use the optional goal category on get_window_state for inspect, edit, draw, navigate, test, design, model, sketch or dimension. Setting it pins main_hwnd. Omit goal when inspecting dialogs. Up to four successful_state_ids are references only. Use the live state_id. Clear session metadata and the current state with session_info(clear=true).

## Mouse and visual work

- Start with the independent mouse. Call get_window_state(hwnd=..., pointer_mode="independent"). Use window_action with the latest state_id, element_id and action="click" for a known control. Use invoke for quick semantic control when appropriate. No screenshot is needed for either.
- Independent mode sends events to a compatible window's client area. The colored arrow shows the exact target when visible. pointer_screen tracks this mouse. screenshot.cursor_screen reports the shared Windows cursor. The app may ignore messages, open a popup or take focus. Verify the effect. Never silently switch to shared control, especially when asked to leave the user's mouse alone.
- For a sketch, ask for get_window_state(hwnd=..., include_text=false, max_dim=1200). Inspect the drawing area, current tool, color, zoom and obstacles. Take coordinates from this image only. Use screenshot.id as screenshot_id. For a canvas, send window_action(state_id=..., screenshot_id=..., action="draw", strokes=[[[x1,y1],[x2,y2],[x3,y3]],[[x4,y4],[x5,y5]]]). Each list is a separate pen-down path. Batch adjacent strokes sharing a brush, up to 96 strokes, 4096 vertices and 64000 physical pixels of travel. duration_ms is per stroke. Recheck the returned picture before continuing.
- Use drag with image x,y to x2,y2 through optional path=[[x,y],[x,y]]. Use duration_ms=300 for a deliberate drag. For timed movement on the same control, use move and duration_ms. Use hold for a balanced press and release. Buttons are left, middle, right, x1 and x2. Click accepts click_count 1 to 3. Ctrl and Shift are supported as flags.
- For scroll use dy=-3 for three notches down, dx=1 for one right. Alternatively use scroll_y=360 down or scroll_x=120 right in raw units. Do not combine conventions.
- For apps requiring physical input, non-client areas, Alt or cross-control drags, use get_window_state(hwnd=..., pointer_mode="system", activate=true, include_screenshot=true) when shared input is authorized. This moves the user's Windows cursor. Check the app state before switching. Never repeat an uncertain action.
- Use include_screenshot=true for text plus image and ocr=true for Windows OCR. Reuse the indicated image on unchanged_from with the NEW IDs. compact_images=false on either tool requests full frames. A mode or compact_images override persists for the action chain. Increase settle_ms for slow animations. Inspect other windows separately for popups.

## Recovery and limits

On focus_changed, foreground_changed, modal_or_disabled, moved_or_resized or mapping_changed, read reason and next. Inspect dialog_hwnd if present. Confirm the intended target, return to main_hwnd when appropriate and get a fresh state. Never reuse coordinates from before the interruption. A state is single-use, lasts 120 seconds by default (ttl_s 1–300), and is replaced by re-observation. Do not mix it with legacy tools. If input or refresh fails, inspect the current state before retrying. A refresh_error may mean input already succeeded. Avoid double submission. On a pause, stop until the user explicitly requests resumption.

Legacy ui_tree, find_ui_elements, element_action, mouse_action, keyboard_type, keyboard_hotkey, clipboard, wait_for and run_actions remain available. Use window_batch for new workflows. Keep run_actions for existing shared-input integrations. Set include_screenshot=false for text-only work. Raw screen input shares the user's pointer and has fewer safeguards. The legacy sensitive flag suppresses automatic typing screenshots. It cannot hide content from the model or from a later screenshot.
