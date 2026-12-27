"""3.0: the part of a camera picture a question is about, cut out and enlarged -- in memory only.

Kept apart from camera_mode.py, whose test makes sure nothing there can write a frame anywhere: here the picture is
decoded from bytes and the enlarged part encoded into a BytesIO, never a file (tests/test_camera_watch.py checks)."""
from __future__ import annotations

from typing import List


def crop_and_enlarge(picture: bytes, box: List[float], side: int = 896) -> bytes:
    """`box` (percentages) cut out of `picture`, with a margin, enlarged so its longer side is `side` pixels: JPEG.
    The whole picture back when the box is most of it already."""
    import io
    from PIL import Image, ImageFile

    left, top, right, bottom = box
    if (right - left) * (bottom - top) > 6000:            # over 60% of the picture: nothing to gain
        return picture
    parser = ImageFile.Parser()                           # decoded in memory: the picture never touches the disk
    parser.feed(picture)
    image = parser.close().convert("RGB")
    width, height = image.size
    margin_x, margin_y = (right - left) * 0.25 + 2, (bottom - top) * 0.25 + 2
    x0 = max(0, int((left - margin_x) / 100 * width))
    y0 = max(0, int((top - margin_y) / 100 * height))
    x1 = min(width, int((right + margin_x) / 100 * width))
    y1 = min(height, int((bottom + margin_y) / 100 * height))
    if x1 - x0 < 16 or y1 - y0 < 16:
        return picture
    part = image.crop((x0, y0, x1, y1))
    scale = side / float(max(part.size))
    if scale > 1:
        part = part.resize((max(1, int(part.size[0] * scale)), max(1, int(part.size[1] * scale))), Image.LANCZOS)
    out = io.BytesIO()
    part.save(out, format="JPEG", quality=92)
    return out.getvalue()
