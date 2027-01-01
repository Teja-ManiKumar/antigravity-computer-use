"""One-shot, window-only Windows Graphics Capture. No desktop fallback or files."""
from __future__ import annotations

import asyncio
import ctypes
import hashlib
from concurrent.futures import Future
from queue import Empty, Queue
import threading
from contextlib import ExitStack, closing
from typing import Any

from PIL import Image
from winrt import runtime
from winrt.windows.graphics.capture import Direct3D11CaptureFramePool, GraphicsCaptureSession
from winrt.windows.graphics.capture.interop import create_for_window
from winrt.windows.graphics.directx import DirectXPixelFormat
from winrt.windows.graphics.directx.direct3d11.interop import create_direct3d11_device
from winrt.windows.graphics.imaging import SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine

import win_core


async def _ocr(bitmap: SoftwareBitmap) -> dict:
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        languages = list(OcrEngine.available_recognizer_languages)
        if languages:
            engine = OcrEngine.try_create_from_language(languages[0])
    if engine is None:
        return {"error": "No Windows OCR language is installed."}
    if max(bitmap.pixel_width, bitmap.pixel_height) > OcrEngine.max_image_dimension:
        return {"error": "Window exceeds Windows OCR dimensions."}
    result = await engine.recognize_async(bitmap)
    lines = []
    for line in result.lines:
        words = list(line.words)
        boxes = [w.bounding_rect for w in words]
        if not boxes:
            continue
        left, top = min(b.x for b in boxes), min(b.y for b in boxes)
        right = max(b.x + b.width for b in boxes)
        bottom = max(b.y + b.height for b in boxes)
        lines.append({"text": line.text[:240], "x": int((left+right)/2), "y": int((top+bottom)/2),
                      "box": (left, top, right, bottom),
                      "words": [(word.text, (b.x,b.y,b.x+b.width,b.y+b.height))
                                for word,b in zip(words[:100],boxes)]})
        if len(lines) >= 100:
            break
    return {"language": engine.recognizer_language.language_tag, "lines": lines,
            "truncated": len(result.lines) > len(lines)}


async def _grab(item, ocr: bool, device, prior) -> tuple[Image.Image, dict | None]:
    size = item.size
    if min(size.width, size.height) <= 0 or size.width * size.height > 34_000_000:
        raise ValueError("Restore or resize this window before capture.")
    with ExitStack() as stack:
        pool = stack.enter_context(closing(Direct3D11CaptureFramePool.create_free_threaded(
            device, DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED, 1, size)))
        session = stack.enter_context(closing(pool.create_capture_session(item)))
        if hasattr(session, "is_cursor_capture_enabled"):
            session.is_cursor_capture_enabled = False
        session.start_capture()
        async with asyncio.timeout(2.5):
            while (frame := pool.try_get_next_frame()) is None:
                await asyncio.sleep(0.004)
            with closing(frame):
                bitmap = await SoftwareBitmap.create_copy_from_surface_async(frame.surface)
    with closing(bitmap):
        w, h = bitmap.pixel_width, bitmap.pixel_height
        pixels = bytearray(w * h * 4)
        bitmap.copy_to_buffer(pixels)
        img = Image.frombytes("RGB", (w, h), pixels, "raw", "BGRX")
        ocr_data = None
        if ocr:
            digest = img.info["digest"] = hashlib.sha256(img.tobytes()).digest()
            if prior == (img.size, digest):
                return img, None
            try:
                async with asyncio.timeout(4):
                    ocr_data = await _ocr(bitmap)
            except Exception as exc:
                ocr_data = {"error": f"Windows OCR unavailable ({type(exc).__name__})"}
        return img, ocr_data


class CaptureWorker:
    """One COM apartment and one D3D device per burst. Never retain a live capture."""
    def __init__(self):
        self._lock = threading.Lock()
        self._thread = None
        self._jobs = Queue()
        self._closed = False

    def capture(self, win, ocr, prior):
        job = Future()
        with self._lock:
            if self._closed:
                raise RuntimeError("Capture worker closed.")
            b = win["bounds"]
            identity = (win["hwnd"], win["pid"], win["class_name"], b["width"], b["height"])
            self._jobs.put((job, identity, ocr, prior))
            if not self._thread:
                self._thread = threading.Thread(target=self._run, name="cu-frame", daemon=True)
                self._thread.start()
        try:
            return job.result(timeout=9)
        except TimeoutError:
            job.cancel()
            raise

    def _run(self):
        # This thread owns the COM apartment, D3D device and most recent item.
        # Its local scope ends after an idle interval, a device error or shutdown.
        while True:
            self._serve()
            with self._lock:
                if self._closed or self._jobs.empty():
                    self._thread = None
                    return

    def _serve(self):
        request = self._jobs.get()
        if request is None:
            return
        try:
            with ExitStack() as stack:
                runtime.init_apartment(runtime.ApartmentType.MULTI_THREADED)
                stack.callback(runtime.uninit_apartment)
                if not GraphicsCaptureSession.is_supported():
                    raise RuntimeError("Window capture unavailable. Use UI Automation.")
                runner = stack.enter_context(asyncio.Runner())
                device = stack.enter_context(closing(create_direct3d11_device()))
                target = item = None
                try:
                    while request is not None:
                        job, identity, ocr, prior = request
                        if job.set_running_or_notify_cancel():
                            if identity != target:
                                item = create_for_window(identity[0])
                                target = identity
                            job.set_result(runner.run(_grab(item, ocr, device, prior)))
                        request = job = None
                        try:
                            request = self._jobs.get(timeout=12)
                        except Empty:
                            return
                finally:
                    item = None
        except Exception as exc:
            if request and not request[0].done():
                request[0].set_exception(exc)

    def close(self):
        with self._lock:
            self._closed = True
            thread = self._thread
            if thread:
                self._jobs.put(None)
        if thread:
            thread.join(timeout=3)


_worker = CaptureWorker()


def close_capture():
    _worker.close()


def capture_window(win: dict[str, Any], ocr: bool = False, prior=None) -> tuple[Image.Image, dict, dict | None]:
    """Keep WinRT off the MCP loop. Every request opens and closes a fresh session."""
    if win["is_minimized"] or win["is_cloaked"] or not win["is_visible"]:
        raise ValueError("Restore the target window before requesting its image.")
    img, data = _worker.capture(win, ocr, prior)
    # Respect whichever physical frame Windows supplied. Never guess an offset.
    bounds = win["bounds"]
    if img.size != (bounds["width"], bounds["height"]):
        raw = win_core.RECT()
        if not win_core.user32.GetWindowRect(win["hwnd"], ctypes.byref(raw)):
            raise ValueError("Target disappeared during capture.")
        if img.size != (raw.right - raw.left, raw.bottom - raw.top):
            raise ValueError(f"Window frame {img.size} does not match physical bounds. Refresh after resize.")
        bounds = dict(left=raw.left, top=raw.top, width=img.width, height=img.height)
    current = win_core.resolve_window(hwnd=win["hwnd"])
    if current["pid"] != win["pid"] or current["bounds"] != win["bounds"]:
        raise ValueError("Window moved during capture. Observe again.")
    return img, bounds, data
