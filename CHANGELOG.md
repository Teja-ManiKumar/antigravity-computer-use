# Changelog

All notable changes to this plugin are documented here.

## 0.11.0

- Steer a shared drag across multiple calls within its original hold deadline. Move along a timed path on release, including a modifier through mouse-up. Add cubic curves to draw, drag, move, hover and up. Hold Space through a foreground canvas drag with an explicit target.
- Request a small crop around the cursor and read standard Windows cursor shapes. Wait for change, stability or both in a measured desktop region. Reuse matching target checks and the last sampled frame. Optional status-only results omit images.
- Check cursor movement again immediately before Windows input. Preserve the emergency release path. Refresh hold time after screenshot capture and discard the image on detected takeover.
- Added public tool tests for steering, cubic drawing, Space drags, visual feedback and interruption. Extended OLE transfer and input race tests. Same 30 tools and dependencies.

## 0.10.0

- Added viewport_action for foreground system-mode windows with seven 3D navigation profiles, selection and an optional cropped response. All 30 tools share the existing server. No new runtime dependencies.
- Check the whole sampled path against one child window before pressing. Guard each sample during input. Reject stale viewport content and retain emergency release and human takeover.
- Wait for a changed, stable viewport and recheck the final frame. Exclude small hover badges from change evidence. Handle the observed unsaved title prefix after a Blender selection under the same process and window identity.
- Added verify_navigation.py for input, drift, ignored gestures and takeover. Added verify_viewport_frames.py for delayed restoration, interruption, animation and no change. Added an opt-in live Blender check. README distinguishes real app checks from event coverage.

## 0.9.0

- Added desktop_mouse for shared Windows input across applications, popups and non-client areas. Send up to 128 steps with freehand paths, multi-button holds, modifiers, waits, both wheel axes and separate strokes. The independent window pointer remains the default.
- Added physical, image, normalized and relative points, explicit target and drop handles, optional cursor restoration, compact status, cropped observations and a single optional final image. Recheck desktop image targets, monitor layout, elevation and window identity.
- Added held_buttons and hold_remaining_ms. A bounded hold can span calls. Abandoned holds release and pause the server, including legacy down events. Movement or a button mismatch yields the cursor to the user.
- Extended mouse_action with paths, strokes, relative and normalized motion, raw wheel deltas, drag dwell and cursor restoration. Existing tool names remain. There are 29 tools and no new runtime dependencies.
- Added verify_freeform.py and verify_drop.py covering actual Win32 messages, takeover, stale or changed targets, OLE transfer between processes, moving and resizing a window and navigating a popup.

## 0.8.0

- Added file_dialog_save and file_dialog_open. Both stage by default. A filename Edit uses verified keyboard entry and exact readback. Existing destinations and automatic overwrite confirmation are refused by the Save helper. Detected nested standard prompts require human review.
- Added ocr_find, click_text, hover_text and batch wait_for_text. Text is matched against the latest visible words after each step. Stale coordinate steps still stop. Added delivery warnings and opt-in system restore_cursor, subordinate to takeover.
- Added explicit post-dispatch timing through 10000 ms, wait_stable_ms, a conservative hover tint check and a shortcut path with direct focus protection. Invalid arguments preserve the state. Added value for set_value and ttl_s up to 300.
- Added modal handoff, expect_close, guarded close, wait_exit_ms, process exit reporting, process and PID filters, and executable launch options env, detach and return_state.
- Added root-space actions within the active crop, parent_bbox_in_root, pointer_image and image-pixel grids. Added save_to for new PNGs, include_image, observe_region, changed_bbox, changed_region_crop and capture_burst.
- The interface now has 28 tools. All original names remain. Added five Windows verification scripts and extended the tool, image and intervention checks. No dependency changes.

## 0.7.0

- System-mode actions and batches now yield to external mouse movement over three physical pixels or an unexpected sampled mouse-button state. The existing emergency latch releases server-held inputs and pauses further control. The independent pointer stays the default.
- Interrupted shared actions report ok=false, paused=true, reason="human_intervention" and guidance. Batches retain their step reports. Wait for the user's explicit request, use control_state(action="resume") and get a new observation. No automatic resume or replay.
- Guarded legacy shared mouse operations include presses that span calls. Emergency hotkeys take priority. Kept all 24 tools and the existing dependencies.
- Added verify_takeover.py for live Windows input, a manual test mode, and simulated hotkey priority and threshold checks in verify_interrupt.py.

## 0.6.0

- Added zoom(space="root") for fresh native crops in the original guarded image coordinates. Use the latest IDs. The returned screenshot.root preserves the source transform and reference IDs. Added layout and client origin checks, consistent pixel centers and sparse visual zoom hints with grounding=true. OCR stays opt-in.
- Added window_action(hold_before_ms=0) for a drag, including grouped down/move/up. Independent motion uses a four-pixel sampling interval before rounding and checks the receiving control at each sample. key_sequence accepts up to 32 chords within a 12-second requested timing budget. hold_key times the hold from the last key down. Motion, settling, hold and polling deadlines use a high-resolution counter.
- Added expect.region, expect.pixels (changed, unchanged, stable) and expect.value_equals to verify_window and window_batch. Scoped text uses local UIA centers and visible OCR. window_batch(recheck_ms=0) can poll unmet expectations without repeating input. Interrupted batches report a reason and guidance, including after the last action.
- Extended get_window_state(goal=...) with design, model, sketch and dimension. Setting goal pins the main window. session_info includes main_hwnd and up to four successful_state_ids. Clear and pause remove history.
- Extended the Windows checks with a dense, owner-drawn test surface, repeated property labels, interruption cases, long keyboard sequences and mixed-scale coordinate tests. Kept the same 24 tools and dependencies.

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
