---
name: computer-use
description: Operate Windows desktop apps with compact accessibility state, an independent mouse, guarded clicks, drag and drop within a window, painting and sketching, keyboard input or local OCR. Use for native UI testing and desktop workflows.
---

# Computer Use on Windows

Use the computer-use-win tools. Keep replies small and inspect the result of every meaningful action.

## Find one window

Use list_windows(query="Calculator", compact=true). Match a single title and process. Include minimized windows when needed. For a missing app, use list_apps(query="Calculator"), pass its exact command to launch_app and rediscover the window. Never pick the first ambiguous match.

An independent mouse can work inside a compatible visible window even when another window covers it. For shared mouse, keyboard or semantic control add activate=true to get_window_state. If focus changes during a gesture, observe again. Choose the intended child dialog separately using owner_hwnd. Stop at an elevation, authentication or other protected prompt.

## Observe once, then act

1. Call get_window_state(hwnd=...). Start with the compact text. The default adds a window image if UI Automation exposes no useful controls. Set include_screenshot=false to guarantee text only. Increase max_depth or max_elements if truncated.
2. Inspect accessibility.tree. Each row has an ID, role, name and available patterns. Prefer invoke, toggle, select, expand, collapse or set_value. Pass one state_id and element_id to window_action, for example window_action(state_id=latest, element_id="e12", action="invoke"). Use only real IDs from the response.
3. Each successful action normally returns the next observation. A tree replaces the prior tree. For updated lines, replace or insert by ID, drop removed IDs, retain other rows, and use the NEW state_id. If you lose track, request a fresh state. Check the actual value, selected item, dialog or image. Change flags alone cannot prove success.
4. For typing, focus the field and inspect the refreshed focused_element. Use action="type" with literal text, or action="hotkey" with keys=["ctrl","a"] or ["enter"]. These target the observed focus. On a custom input surface (Custom, Text, Group or Pane), pass the exact focused_element as element_id with type. Send control keys separately. Never put passwords, tokens or private keys into a tool. Do not use a batch for an uncertain sequence.

## Choose a view

Use the smallest useful view. For visual inspection use get_window_state with view="scout" (800 px maximum) or "focus" (up to 4096 px). Add grounding=true for UIA centers. Add ocr=true for recognized text and secondary candidates. Confidence is a heuristic. A label can be static. Confirm what a control does before using it.

Use zoom with the current state_id, screenshot_id and region=[left,top,width,height] in the returned image. Inspect the new native crop. Its (0,0) is the top left. Pass the crop IDs to window_action. To exit a crop, request a fresh window state. coord_space="normalized" maps each axis from 0 to 1 across the current image. Grid labels are physical screen coordinates. Never copy grid labels into image x,y.

For multi-monitor orientation use desktop_status, then screenshot(view="scout",monitor_index=...) when relevant. Omit monitor_index for the entire virtual desktop only when needed. A legacy screenshot zoom takes only screenshot_id and region. Select a window for guarded control. list_windows(shell=true,compact=true) discovers visible shell surfaces. The tray entry uses the taskbar HWND and gives the child region separately. Never assume a particular shell layout.

## Plan and verify

Use window_batch for short predictable sequences in one window. Pass the current state_id, the initial screenshot_id for pixel steps and steps containing window_action fields. Choose the mode in the observation. Example steps for a known edit are [{"action":"focus","element_id":"e5"},{"action":"type","text":"demo","expect":{"element_id":"e5","value_contains":"demo"}}]. Replace example IDs with real ones. Use single actions for decisions, external side effects, dialogs or uncertain focus changes.

A step can use expect with text, title_contains, element_id, focused_element or value_contains paired with element_id. Checks are conjunctive. Use verify_window(state_id=...,expect={"text":"Complete"},timeout_ms=2500) to wait for slow changes without repeating input. Always read the latest state ID. ok confirms dispatch and any requested checks. Review the actual result. If a batch stops, inspect the reports. Earlier steps may already have taken effect. Never replay the sequence.

For timed keys use hold_key with keys and duration_ms, or key_sequence with sequence=[["ctrl","a"],["right"]] and interval_ms. Keep one verified focus. For page scrolling use pageup or pagedown on the intended focused surface. Use scroll_into_view on a supported element. A positive duration_ms on scroll splits wheel deltas. Within a batch, down with x,y, optional move steps and a matching up form one bounded gesture. Put button, duration_ms and modifiers on down.

Touch requires an observed foreground window with pointer_mode="system". Use action="touch", screenshot_id, contacts=[[[x,y]]] for a tap, two points in one path for a swipe, or two equally sampled paths for a pinch. Pressure is optional. Never silently replace independent input with touch. A failed gesture may have partially completed.

Use session_info to recover the current state reference and recent window handles. Reobserve if the display or context is uncertain. Use the optional goal category on get_window_state for inspect, edit, draw, navigate or test. Clear session metadata and the current state with session_info(clear=true).

## Mouse and visual work

- Start with the independent mouse. Call get_window_state(hwnd=..., pointer_mode="independent"). Use window_action with the latest state_id, element_id and action="click" for a known control. Use invoke for quick semantic control when appropriate. No screenshot is needed for either.
- Independent mode sends events to a compatible window's client area. The colored arrow shows the exact target when visible. pointer_screen tracks this mouse. screenshot.cursor_screen reports the shared Windows cursor. The app may ignore messages, open a popup or take focus. Verify the effect. Never silently switch to shared control, especially when asked to leave the user's mouse alone.
- For a sketch, ask for get_window_state(hwnd=..., include_text=false, max_dim=1200). Inspect the drawing area, current tool, color, zoom and obstacles. Take coordinates from this image only. Use screenshot.id as screenshot_id. For a canvas, send window_action(state_id=..., screenshot_id=..., action="draw", strokes=[[[x1,y1],[x2,y2],[x3,y3]],[[x4,y4],[x5,y5]]]). Each list is a separate pen-down path. Batch adjacent strokes sharing a brush, up to 96 strokes, 4096 vertices and 64000 physical pixels of travel. duration_ms is per stroke. Recheck the returned picture before continuing.
- Use drag with image x,y to x2,y2 through optional path=[[x,y],[x,y]]. Use duration_ms=300 for a deliberate drag. For timed movement on the same control, use move and duration_ms. Use hold for a balanced press and release. Buttons are left, middle, right, x1 and x2. Click accepts click_count 1 to 3. Ctrl and Shift are supported as flags.
- For scroll use dy=-3 for three notches down, dx=1 for one right. Alternatively use scroll_y=360 down or scroll_x=120 right in raw units. Do not combine conventions.
- For apps requiring physical input, non-client areas, Alt or cross-control drags, use get_window_state(hwnd=..., pointer_mode="system", activate=true, include_screenshot=true) when shared input is authorized. This moves the user's Windows cursor. Check the app state before switching. Never repeat an uncertain action.
- Use include_screenshot=true for text plus image and ocr=true for Windows OCR. Reuse the indicated image on unchanged_from with the NEW IDs. compact_images=false on either tool requests full frames. A mode or compact_images override persists for the action chain. Increase settle_ms for slow animations. Inspect other windows separately for popups.

## Recovery and limits

A state is single-use, lasts up to 120 seconds, and is replaced by re-observation. Do not mix it with legacy tools. If input or refresh fails, inspect the current state before retrying. A refresh_error may mean input already succeeded. Avoid double submission. On a pause, stop until the user explicitly requests resumption.

Legacy ui_tree, find_ui_elements, element_action, mouse_action, keyboard_type, keyboard_hotkey, clipboard, wait_for and run_actions remain available. Use window_batch for new workflows. Keep run_actions for existing shared-input integrations. Set include_screenshot=false for text-only work. Raw screen input shares the user's pointer and has fewer safeguards. The legacy sensitive flag suppresses automatic typing screenshots. It cannot hide content from the model or from a later screenshot.
