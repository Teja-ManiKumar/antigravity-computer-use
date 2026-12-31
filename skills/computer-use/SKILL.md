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

Legacy ui_tree, find_ui_elements, element_action, mouse_action, keyboard_type, keyboard_hotkey, clipboard, wait_for and run_actions remain available. Prefer a short run_actions batch only for known, safe sequences. Set include_screenshot=false for text-only work. Raw screen input shares the user's pointer and has fewer safeguards. The legacy sensitive flag suppresses automatic typing screenshots. It cannot hide content from the model or from a later screenshot.
