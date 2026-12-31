"""DPI-aware multi-monitor screenshot capture, cursor/grid overlay, and image->screen mapping."""

from __future__ import annotations

import hashlib
import io
import win32gui as gui
import os
import secrets
import math
import threading
from typing import Any

import mss
from PIL import Image, ImageDraw, ImageFont

from win_core import get_cursor_pos, get_virtual_screen, list_monitors


def _load_font(size: int = 12) -> Any:
    for path in (r"C:\Windows\Fonts\consola.ttf", r"C:\Windows\Fonts\segoeui.ttf"):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                pass
    return ImageFont.load_default()


class ScreenEngine:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_transform: dict[str, Any] | None = None

    @staticmethod
    def layout_key(monitors=None):
        displays = list_monitors() if monitors is None else monitors
        if not displays:
            raise ValueError("Display layout unavailable. Observe again.")
        layout = [(m["device"],m["dpi"],m["bounds"]) for m in displays]
        return hashlib.sha256(repr(layout).encode()).hexdigest()[:16]

    @staticmethod
    def check_layout(tf):
        if tf and tf["layout"] != ScreenEngine.layout_key():
            raise ValueError("Display layout or DPI changed. Observe again.")
        if tf and tf["hwnd"] and list(gui.ClientToScreen(tf["hwnd"],(0,0))) != tf["client_origin_screen"]:
            raise ValueError("Window client origin changed. Observe again.")

    def last_transform(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._last_transform) if self._last_transform else None

    def invalidate(self) -> None:
        with self._lock:
            self._last_transform = None

    def map_point(self, x: int | float, y: int | float, coord_space: str = "screen",
                  screenshot_id: str | None = None) -> tuple[int, int]:
        space = (coord_space or "screen").strip().lower()
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("Coordinates must be finite.")
        if space == "screen":
            if screenshot_id is not None:
                raise ValueError("screenshot_id requires image coordinates.")
            return int(round(x)), int(round(y))
        if space != "image":
            raise ValueError(f"Unsupported coord_space: {coord_space!r} (expected 'screen' or 'image')")
        with self._lock:
            tf = self._last_transform
        if not tf:
            raise ValueError("No prior screenshot captured yet; call screenshot first or use coord_space='screen'.")
        if screenshot_id is not None and screenshot_id != tf["id"]:
            raise ValueError("Stale screenshot_id. Observe again.")
        self.check_layout(tf)
        return self.project(tf, x, y)

    @staticmethod
    def project(tf: dict, x: float, y: float) -> tuple[int, int]:
        if not (0 <= x < tf["img_width"] and 0 <= y < tf["img_height"]):
            raise ValueError("Point outside the observed image.")
        def axis(v, src, dest):
            return min(src - 1, int((v + .5) * src / dest))
        return (tf["origin_x"] + axis(x, tf["src_width"], tf["img_width"]),
                tf["origin_y"] + axis(y, tf["src_height"], tf["img_height"]))

    @staticmethod
    def crop_box(tf, region):
        """Half-open image edges map outwards to a native screen rectangle."""
        if len(region) != 4:
            raise ValueError("Use region=[left,top,width,height] in image pixels.")
        x,y,w,h = region
        iw,ih = tf["img_width"],tf["img_height"]
        sw,sh = tf["src_width"],tf["src_height"]
        if min(x,y) < 0 or min(w,h) < 1 or x+w > iw or y+h > ih:
            raise ValueError("Region outside the observed image.")
        l,t = x*sw//iw, y*sh//ih
        r,b = math.ceil((x+w)*sw/iw), math.ceil((y+h)*sh/ih)
        if (r-l)*(b-t) > 12_000_000:
            raise ValueError("Choose a smaller zoom region (12 megapixel maximum).")
        return tf["origin_x"]+l,tf["origin_y"]+t,r-l,b-t

    @staticmethod
    def native_crop(img, box, region):
        if not region:
            return img, box
        x,y,w,h = region
        l,t = x-box["left"],y-box["top"]
        if min(l,t) < 0 or l+w > img.width or t+h > img.height:
            raise ValueError("Zoom area no longer fits the frame. Observe again.")
        return img.crop((l,t,l+w,t+h)),dict(left=x, top=y, width=w, height=h)

    @staticmethod
    def image_point(tf, x, y):
        dx,dy = x-tf["origin_x"],y-tf["origin_y"]
        if 0 <= dx < tf["src_width"] and 0 <= dy < tf["src_height"]:
            return (int((int(dx)+.5)*tf["img_width"]/tf["src_width"]),
                    int((int(dy)+.5)*tf["img_height"]/tf["src_height"]))
        return None

    def zoom(self, screenshot_id, region, grid, show_cursor):
        tf = self.last_transform()
        if not tf or screenshot_id != tf["id"]:
            raise ValueError("Stale screenshot_id. Capture again.")
        self.check_layout(tf)
        crop = self.crop_box(tf, region)
        if tf["hwnd"]:
            from win_core import resolve_window
            from window_capture import capture_window
            win = resolve_window(hwnd=tf["hwnd"])
            if win["pid"] != tf["pid"] or win["bounds"] != tf["bounds"]:
                raise ValueError("Window changed. Observe again.")
            img,box,_ = capture_window(win)
            img,box = self.native_crop(img,box,crop)
            return self.encode(img,*crop[:2],max_dim=0,grid=grid,show_cursor=show_cursor,window=win)
        return self.capture(region=dict(zip(("left","top","width","height"),crop)),
                            max_dim=0, grid=grid, show_cursor=show_cursor)

    def capture(
        self,
        region: dict[str, int] | None = None,
        monitor_index: int | None = None,
        max_dim: int = 1600,
        fmt: str = "png",
        quality: int = 85,
        show_cursor: bool = True,
        grid: bool = False,
        grid_step: int = 200,
        save_path: str | None = None,
    ) -> tuple[bytes, str, dict[str, Any]]:
        if region is not None and monitor_index is not None:
            raise ValueError("Choose a region or monitor, not both.")
        if region is not None:
            if min(region["width"], region["height"]) <= 0:
                raise ValueError("Region dimensions must be positive.")
            left = int(region["left"])
            top = int(region["top"])
            width = max(1, int(region["width"]))
            height = max(1, int(region["height"]))
        elif monitor_index is not None:
            monitors = list_monitors()
            matched = [m for m in monitors if m["index"] == int(monitor_index)]
            if not matched:
                raise ValueError(f"Monitor index {monitor_index} not found (available: {[m['index'] for m in monitors]})")
            b = matched[0]["bounds"]
            left, top, width, height = b["left"], b["top"], b["width"], b["height"]
        else:
            vs = get_virtual_screen()
            left, top, width, height = vs["left"], vs["top"], vs["width"], vs["height"]

        # Clamp capture box to virtual screen bounds so mss doesn't fail on overhanging maximized windows.
        vs = get_virtual_screen()
        r_right = min(vs["right"], left + width)
        r_bottom = min(vs["bottom"], top + height)
        left = max(vs["left"], left)
        top = max(vs["top"], top)
        width, height = r_right - left, r_bottom - top
        if min(width, height) <= 0:
            raise ValueError("Capture box does not intersect the desktop.")

        with mss.mss() as sct:
            shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

        return self.encode(img, left, top, max_dim, fmt, quality, show_cursor, grid, grid_step, save_path)

    def encode(self, img: Image.Image, left: int, top: int, max_dim: int = 1600, fmt: str = "png",
               quality: int = 85, show_cursor: bool = False, grid: bool = False,
               grid_step: int = 200, save_path: str | None = None,
               window: dict | None = None, remember: bool = True) -> tuple[bytes, str, dict]:
        cursor_x, cursor_y = get_cursor_pos()
        src_w, src_h = img.size
        scale = 1.0
        if max_dim and max_dim > 0 and max(src_w, src_h) > max_dim:
            scale = max_dim / float(max(src_w, src_h))
            new_w = max(1, int(round(src_w * scale)))
            new_h = max(1, int(round(src_h * scale)))
            img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

        img_w, img_h = img.size
        draw = ImageDraw.Draw(img, "RGBA")

        if grid:
            step = max(50, int(grid_step))
            font = _load_font(12)
            first_x = ((left // step) + 1) * step if left % step else left
            for sx in range(first_x, left + src_w, step):
                ix = int((sx - left + .5) * img_w / src_w)
                draw.line([(ix, 0), (ix, img_h)], fill=(0, 180, 255, 85), width=1)
                draw.rectangle([ix + 1, 1, ix + 44, 16], fill=(0, 0, 0, 155))
                draw.text((ix + 3, 2), str(sx), fill=(255, 255, 255, 240), font=font)
            first_y = ((top // step) + 1) * step if top % step else top
            for sy in range(first_y, top + src_h, step):
                iy = int((sy - top + .5) * img_h / src_h)
                draw.line([(0, iy), (img_w, iy)], fill=(0, 180, 255, 85), width=1)
                draw.rectangle([1, iy + 1, 44, iy + 16], fill=(0, 0, 0, 155))
                draw.text((3, iy + 2), str(sy), fill=(255, 255, 255, 240), font=font)

        if show_cursor and left <= cursor_x < left + src_w and top <= cursor_y < top + src_h:
            cx = int((cursor_x - left + .5) * img_w / src_w)
            cy = int((cursor_y - top + .5) * img_h / src_h)
            draw.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], outline=(255, 60, 60, 235), width=2)
            draw.line([(cx - 12, cy), (cx + 12, cy)], fill=(255, 60, 60, 235), width=1)
            draw.line([(cx, cy - 12), (cx, cy + 12)], fill=(255, 60, 60, 235), width=1)

        out_fmt = (fmt or "png").strip().lower()
        if out_fmt in ("jpg", "jpeg"):
            out_fmt = "jpeg"
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=max(30, min(95, int(quality))), optimize=True)
        else:
            out_fmt = "png"
            buf = io.BytesIO()
            img.save(buf, format="PNG", compress_level=3)
        raw_bytes = buf.getvalue()

        saved = None
        if save_path:
            abs_save = os.path.abspath(save_path)
            os.makedirs(os.path.dirname(abs_save), exist_ok=True)
            with open(abs_save, "wb") as fh:
                fh.write(raw_bytes)
            saved = abs_save

        transform = {
            "id": secrets.token_urlsafe(9),
            "source": "windows_graphics_capture" if window else "desktop",
            "hwnd": window["hwnd"] if window else None,
            "pid": window["pid"] if window else None,
            "bounds": window["bounds"] if window else None,
            "origin_x": left,
            "origin_y": top,
            "src_width": src_w,
            "src_height": src_h,
            "img_width": img_w,
            "img_height": img_h,
            "scale": round(scale, 4),
            "format": out_fmt,
            "cursor_screen": [cursor_x, cursor_y],
            "save_path": saved,
        }
        monitors = list_monitors()
        transform["layout"] = self.layout_key(monitors)
        if window:
            transform["client_origin_screen"] = list(gui.ClientToScreen(window["hwnd"], (0,0)))
        else:
            transform["displays"] = [m["bounds"] for m in monitors]
        if remember:
            with self._lock:
                self._last_transform = transform
        return raw_bytes, out_fmt, transform
