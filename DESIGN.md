# Window control design

## Coordinates and observations

The server uses physical pixels with per-monitor DPI awareness. A monitor can start left of or above the primary display. ScreenEngine records the source origin, physical source dimensions and actual encoded dimensions. Each axis maps an image pixel center independently to the source. Normalized input scales 0 and 1 to the first and last image pixels. No extra DPI multiplier is applied. Grid labels use physical screen pixels. Wheel units are independent of image scale.

A zoom rectangle uses left, top, width and height in the current image. Outer edges round outwards to retain the requested area. The server recaptures the source at native resolution with a 12-megapixel limit. A guarded crop uses Windows Graphics Capture for the same window, retains the full control tree and filters image targets and OCR centers to the crop. It checks the crop again before a press. Desktop zoom checks the display layout. A fresh get_window_state exits zoom. Full-desktop capture can include unrelated windows.

OCR cache keys use the native frame size and RGB digest. Visual checks use the displayed source area before decorations. An unchanged image gets a fresh reference. A visible cursor marker is part of the image comparison. Grounding ranks enabled UIA controls with patterns above other visible centers, then text-only OCR suggestions. These labels express evidence quality, never a measured probability of action success.

## Batches and checks

A window_batch starts with one live state and at most 16 steps. The schema follows window_action. The initial mode stays fixed. Preflight checks field types, element membership, point ranges and button pairing. Runtime checks still validate the current window, foreground requirements, focus, target, stop latch and action-specific arguments. A down, optional moves and up compile to a single hold or drag. Reports use zero-based step and optional inclusive through indices. No press spans a model turn.

Each gesture gets a fresh local observation. Further image steps require the original pixels. Group ink into one draw request when strokes change the canvas. Semantic steps use IDs retained across snapshots and validate the element again. A 20-second budget stops the next step from starting. It cannot undo an already dispatched action. There are no automatic retries or rollback. A false expectation stops the batch and returns the latest view. When the target is uncertain the state is discarded. Only the final view is transmitted. Text changes refer to the initial state. If the last refresh is compact, any intermediate frame the caller needs is included.

verify_window refreshes at least once and can poll for up to 10 seconds. A slow provider may take longer to return. Checks use case-insensitive substring matching for text, title and value, and exact control IDs. Use separate steps for decisions. No private strings are stored in the session history. The current observation can contain sensitive text or pixels and expires for input after 120 seconds.

## Input and recovery

Independent input sends local mouse messages to a compatible client control. It can work while covered. Shared input requires a foreground target and checks the hit location. Smooth wheel delivery differences cumulative integer samples so the final horizontal and vertical sums match the request. Chords and button lifetimes release on failure. Typing requires a verified non-password focus.

Synthetic touch is a shared system operation only. It accepts one or two synchronized contact paths with up to 128 points each and pressure from 1 to 1024. The server preflights the paths and checks target ownership before each injected frame. It sends an update before release and attempts cancellation at the last accepted positions on interruption. It retries only an unaccepted ERROR_NOT_READY frame. There is no fallback click. See [Windows touch injection](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-injecttouchinput). Apps decide how to interpret touch and pressure. Stylus tilt and hardware pen emulation are outside this implementation.

For a manual check, use Calculator with an explicit shared cursor, inspect the result and close only the instance you opened. Use verify_ink.py for a disposable canvas. On a second display use verify_zoom.py and confirm the returned native origins. Use verify_interrupt.py to check the latch on a private pad. Stop on any unexpected foreground change, protected prompt or operator interruption.
