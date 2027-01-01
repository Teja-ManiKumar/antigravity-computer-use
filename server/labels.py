"""Use visible OCR from one guarded observation. No fuzzy clicks or screen fallback."""
from screen_engine import ScreenEngine

ACTIONS = {"click_text", "hover_text"}


def validate(obs, text, region, match_index):
    if not obs.transform or not obs.options["ocr"]:
        raise ValueError("Observe the window with ocr=true before targeting text.")
    if not text or not text.strip() or len(text) > 240:
        raise ValueError("Use nonempty text up to 240 characters.")
    if region is not None:
        ScreenEngine.crop_box(obs.transform, region)
    if match_index is not None and match_index < 0:
        raise ValueError("match_index is zero based.")


def find(obs, text, region=None, exact=True, match_index=None):
    validate(obs, text, region, match_index)
    if obs.ocr is None or obs.ocr.get("error"):
        raise ValueError("Windows OCR unavailable. Inspect the window again.")
    wanted = " ".join(text.casefold().split())
    hits = []
    for row in obs.visible_ocr:
        words = row.get("words", [])
        candidates = []
        # Return centers of matching word spans, never the middle of a menu bar.
        count = len(wanted.split())
        for i in range(len(words) - count + 1):
            span = words[i:i+count]
            phrase = " ".join(w[0] for w in span)
            folded = phrase.casefold()
            if folded == wanted or (not exact and wanted in folded):
                boxes = [w[1] for w in span]
                x = (min(b[0] for b in boxes) + max(b[2] for b in boxes))//2
                y = (min(b[1] for b in boxes) + max(b[3] for b in boxes))//2
                candidates.append((phrase,x,y))
        if not candidates and " ".join(row["text"].casefold().split()) == wanted:
            candidates.append((row["text"],row["x"],row["y"]))
        for label,x,y in candidates:
            if region is not None:
                l,t,w,h = region
                if not (l <= x < l+w and t <= y < t+h):
                    continue
            hits.append(dict(text=label,x=x,y=y,match_index=len(hits)))
    if match_index is not None:
        return hits[match_index:match_index+1]
    return hits


def target(obs, text, region, exact, match_index, offset_x, offset_y):
    hits = find(obs, text, region, exact, match_index)
    if not hits:
        raise ValueError("OCR text not found in this view. Inspect the label, region and match_index.")
    if len(hits) != 1:
        raise ValueError("Ambiguous OCR text. Inspect ocr_find and use region or match_index.")
    x, y = hits[0]["x"] + offset_x, hits[0]["y"] + offset_y
    ScreenEngine.project(obs.transform,x,y)
    return x,y
