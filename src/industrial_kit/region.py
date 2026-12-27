"""Turn a heatmap into measured facts (where, how big) and a picture. No AI involved."""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw


def region_facts(heat: np.ndarray, size: tuple[int, int]) -> dict:
    """Box, area and position of the unusual area. size = (width, height) of the original photo."""
    base, peak = float(np.median(heat)), float(heat.max())
    mask = heat >= base + 0.5 * (peak - base)
    ys, xs = np.nonzero(mask)
    h, w = heat.shape
    sx, sy = size[0] / w, size[1] / h
    py, px = np.unravel_index(int(heat.argmax()), heat.shape)
    row, col = ("top", "middle", "bottom")[py * 3 // h], ("left", "center", "right")[px * 3 // w]
    return {
        "box": [int(xs.min() * sx), int(ys.min() * sy), int((xs.max() + 1) * sx), int((ys.max() + 1) * sy)],
        "area_percent": round(float(100 * mask.mean()), 1),
        "location": "center" if (row, col) == ("middle", "center") else f"{row}-{col}",
    }


def is_whole_part(unusual: np.ndarray, share: float = 0.15, per_quarter: float = 0.05) -> bool:
    """True when the difference is spread over the whole photo, like a part lying upside down.
    Every quarter of the photo must take part, so one big local defect does not count."""
    h, w = unusual.shape[0] // 2, unusual.shape[1] // 2
    quarters = (unusual[:h, :w], unusual[:h, w:], unusual[h:, :w], unusual[h:, w:])
    return bool(unusual.mean() >= share and min(q.mean() for q in quarters) >= per_quarter)


def overlay(img: Image.Image, heat: np.ndarray, threshold: float, box: list[int], max_side: int = 640) -> Image.Image:
    """The photo with a heatmap and a box, small enough for a report."""
    scale = min(1.0, max_side / max(img.size))
    small = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))))
    lo = float(np.median(heat))
    n = np.clip((heat - lo) / max(float(heat.max()) - lo, threshold - lo, 1e-6), 0, 1)
    rgb = np.stack([np.clip(1.5 - np.abs(4 * n - c), 0, 1) for c in (3, 2, 1)], axis=-1)  # blue -> red
    color = Image.fromarray((rgb * 255).astype(np.uint8)).resize(small.size, Image.BILINEAR)
    out = Image.blend(small, color, 0.4)
    ImageDraw.Draw(out).rectangle([round(v * scale) for v in box], outline=(255, 255, 255), width=2)
    return out
