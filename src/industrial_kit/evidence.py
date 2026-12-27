"""One small picture that shows an AI assistant (or a person) everything needed to explain a failed part.

Usually three panels side by side: a good part, the checked part with a box, and a zoom on the most unusual spot.
If the whole part is unusual (for example upside down), a box and a zoom would point at the wrong thing, so the
picture then shows only the good part and the checked part.
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageOps

PANEL = 384
GAP = 6


def hot_box(heat: np.ndarray, size: tuple[int, int], min_share: float = 0.25) -> list[int]:
    """Square box (original pixels) around the single hottest spot, never smaller than min_share of the photo."""
    step = max(1, heat.shape[0] // 64)
    h = heat[::step, ::step]
    base, peak = float(np.median(h)), float(h.max())
    mask = h >= base + 0.6 * (peak - base)
    start = tuple(int(v) for v in np.unravel_index(int(h.argmax()), h.shape))
    seen, stack = {start}, [start]
    while stack:  # walk over the hot area that touches the peak
        y, x = stack.pop()
        for p in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
            if p not in seen and 0 <= p[0] < h.shape[0] and 0 <= p[1] < h.shape[1] and mask[p]:
                seen.add(p)
                stack.append(p)
    ys, xs = np.array(list(seen)).T
    w, t = size
    sx, sy = w / h.shape[1], t / h.shape[0]
    x0, x1, y0, y1 = xs.min() * sx, (xs.max() + 1) * sx, ys.min() * sy, (ys.max() + 1) * sy
    side = min(max((x1 - x0) * 1.2, (y1 - y0) * 1.2, min_share * max(size)), min(size))
    left = min(max((x0 + x1 - side) / 2, 0), w - side)
    top = min(max((y0 + y1 - side) / 2, 0), t - side)
    return [int(left), int(top), int(left + side), int(top + side)]


def make_picture(img: Image.Image, heat: np.ndarray, reference: Image.Image | None, whole: bool = False) -> Image.Image:
    box = hot_box(heat, img.size)
    marked = ImageOps.contain(img, (PANEL, PANEL))
    panels = [marked]
    if not whole:
        k = marked.width / img.width
        ImageDraw.Draw(marked).rectangle([round(v * k) for v in box], outline=(255, 0, 0), width=2)
        panels.append(img.crop(box).resize((PANEL, PANEL), Image.BICUBIC))
    if reference is not None:
        panels.insert(0, ImageOps.contain(reference, (PANEL, PANEL)))
    canvas = Image.new("RGB", (len(panels) * (PANEL + GAP) - GAP, PANEL), (255, 255, 255))
    for i, p in enumerate(panels):
        canvas.paste(p, (i * (PANEL + GAP), (PANEL - p.height) // 2))
    return canvas
