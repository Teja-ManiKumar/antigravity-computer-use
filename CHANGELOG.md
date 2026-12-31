# Changelog

All notable changes to this plugin are documented here.

## 0.5.0

- Added native zoom from a window, desktop or monitor image, scout and focus views, optional target centers and normalized input. A guarded crop stays local to the original window even when covered.
- Added window_batch with up to 16 ordered steps, paired down/up gestures, per-step expectations, early stop and compact final state. Added verify_window for polling without repeating input.
- Added smooth wheel timing, hold_key and key_sequence. Added explicit system-mode touch for one or two contacts including a pressure field.
- Added session_info with bounded, clearable metadata and shell discovery through list_windows. Strengthened elevation and keyboard focus checks in legacy paths.
- Updated the skill, rules, design notes and Windows integration tests. Pydantic is now an explicit dependency at its existing locked version.

## 0.4.0

- Added `pointer_mode="independent"` as the default for `get_window_state` / `window_action`, delivering Win32 mouse messages directly to compatible client areas without moving the real cursor.
- Added multi-stroke `action="draw"` (up to 96 strokes, 4,096 vertices, 64,000 px travel per batch) and a layered arrow overlay that hides itself when covered.
- Kept `pointer_mode="system"` for apps requiring real cursor input, Alt chords, title bars, or drags across controls.
- Moved UI Automation into a lazy, replaceable worker subprocess (`uia_worker.py`) so a hung app times out cleanly and recovers on the next observation.
- Cached OCR results by frame digest (re-projecting native coordinates if `max_dim` changes).
- Added adaptive settle times for Chromium/Firefox/UWP/WinUI/Terminal classes, blinking-caret filtering, stationary-control motion tolerance, and 2 px drag rounding tolerance.
- Allowed typing into focused custom surfaces (`Custom`, `Pane`, `Text`, `Group`) when the exact `focused_element` ID is passed.

## 0.3.0

- Reused the D3D11 device, WinRT apartment, and window capture item across bursts (released after 12 idle seconds).
- Added full-frame SHA-256 deduplication (`unchanged_from`) so unchanged refreshes skip sending duplicate base64 images.
- Added `activate=true` on `get_window_state` to focus and observe in one call.
- Expanded pointer gestures (`pointer.py`): left/right/middle/`x1`/`x2` buttons, triple-click, hover, timed hold, polyline drag `path`, Ctrl/Shift/Alt modifiers, and horizontal/raw-unit scrolling.
- Switched pointer pulses to a separate per-pixel alpha layered window.

## 0.2.0

- Added `list_apps`, `get_window_state`, and `window_action` (20 tools total).
- Introduced single-use `state_id` tokens, compact diff updates (`updated` / `removed`), Windows Graphics Capture for covered windows, and optional local Windows OCR.
- Added foreground, PID, class, bounds, `WindowFromPoint` hit-test, and pixel-drift guards.
- Changed emergency release to touch only keys/buttons pressed by this server and added an `_input_paused` latch.
- Scrubbed typed text, clipboard contents, window titles, launch arguments, and key sequences from new audit log entries, and failed closed on password detection.

## 0.1.0

- Initial release with 17 Windows MCP tools: DPI-aware screenshots, UI Automation tree snapshots, `SendInput` mouse/Unicode keyboard/hotkeys, clipboard, window management, batch actions, click-through highlight overlay, and double-tap `Escape` / `Ctrl+Alt+F12` emergency stop.
