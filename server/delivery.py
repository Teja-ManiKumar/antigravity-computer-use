"""One-shot PNG delivery. A returned subregion never changes the action coordinate space."""
import io
import math
from pathlib import Path

from PIL import Image, ImageChops
from screen_engine import ScreenEngine


def changed_bbox(before, after):
    if not before.preview or not after.preview or before.preview.size != after.preview.size:
        return None
    a, b = before.transform, after.transform
    if any(a[k] != b[k] for k in ("origin_x","origin_y","src_width","src_height","img_width","img_height","layout")):
        return None
    delta = ImageChops.difference(before.preview, after.preview)
    bounds = delta.point(lambda v: 255 if v > 12 else 0).getbbox()
    if bounds:
        x,y,r,d = bounds
        sx,sy = b["img_width"]/delta.width,b["img_height"]/delta.height
        l,t = int(x*sx),int(y*sy)
        return [l,t,math.ceil(r*sx)-l,math.ceil(d*sy)-t]
    return None


def destination(save_to):
    if save_to is None:
        return None
    path = Path(save_to)
    if (not path.is_absolute() or path.suffix.casefold() != ".png" or path.is_reserved()
            or ":" in str(path)[len(path.anchor):] or str(path).startswith("\\\\")):
        raise ValueError("save_to must be a new absolute local .png file.")
    if not path.parent.is_dir():
        raise ValueError("save_to parent directory must exist.")
    if path.exists() or path.is_symlink():
        raise ValueError("save_to file already exists. Choose a new PNG name.")
    return path


class Output:
    def __init__(self, save_to=None, include_image=True, region=None, changed=False, obs=None):
        self.path = destination(save_to)
        self.send = include_image
        self.region = region
        self.changed = changed
        if region is not None or changed:
            if region is not None and changed:
                raise ValueError("Choose observe_region or changed_region_crop, not both.")
            if not obs or not obs.transform:
                raise ValueError("Observe with a screenshot before requesting a panel.")
            if region is not None:
                ScreenEngine.crop_box(obs.transform,region)
                self.source = obs.transform

    @property
    def force(self):
        return self.path is not None or self.region is not None or self.changed

    def deliver(self, data, image, session):
        tf = data.get("screenshot")
        if not tf:
            if self.path:
                data["save_error"] = "No post-action frame available. Inspect before continuing."
            return data, None
        region = self.region
        if region is not None and any(self.source[k] != tf[k] for k in
                ("origin_x","origin_y","src_width","src_height","img_width","img_height","layout")):
            if session.last:
                session.last.options["partial_image"] = True
            if self.path:
                data["save_error"] = "Panel mapping changed."
            data["region_error"] = "View changed. Inspect the new mapping."
            return data, None
        if self.changed:
            bbox = data.get("changes",{}).get("changed_bbox")
            if bbox:
                x,y,w,h = bbox
                l,t = max(0,x-12),max(0,y-12)
                region = [l,t,min(tf["img_width"],x+w+12)-l,min(tf["img_height"],y+h+12)-t]
        if session.last and session.last.token == data.get("state_id"):
            session.last.options["partial_image"] = bool(region or not self.send)
        if region and image:
            x,y,w,h = region
            buf = io.BytesIO()
            with Image.open(io.BytesIO(image[0])) as frame:
                frame.crop((x,y,x+w,y+h)).save(buf,format="PNG",compress_level=3)
            image = buf.getvalue(),"png"
            data["image_region"] = region
        if self.path:
            if not image:
                data["save_error"] = "No frame to export."
            else:
                try:
                    with self.path.open("xb") as out:
                        try:
                            out.write(image[0])
                        except OSError:
                            out.close()
                            self.path.unlink(missing_ok=True)
                            raise
                    data["screenshot"] = dict(tf,save_path=str(self.path))
                except OSError as exc:
                    data["save_error"] = type(exc).__name__
        if not self.send:
            data["image_omitted"] = True
        return data, image if self.send else None
