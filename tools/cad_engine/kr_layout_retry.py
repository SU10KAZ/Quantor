"""Границы обособленных видов и одиночных планов с боковой легендой."""

import itertools

from kr_grid_windows import evidence, headings
from kr_sheet_windows import detect as windows


def detect(page):
    titles = headings(page)
    if not titles:
        return []
    _, insets = evidence(page)
    if len(titles) == 1:
        x, y, text = titles[0]
        if (
            y < 0.12
            and 0.33 < x < 0.67
            and "в осях" in text.lower()
            and any(cx > 0.89 for cx, _, _ in insets)
        ):
            return [[0.0, 0.0, 1.0, 1.0]]
        return []
    xs = [t[0] for t in titles]
    if max(xs) - min(xs) > 0.1 or titles[-1][1] - titles[0][1] < 0.2:
        return []
    boxes = windows(page)
    if len(boxes) != len(titles):
        return []
    for (x, y, _), (l, t, r, b) in zip(titles, boxes, strict=True):
        if not (l < x < r and t <= y < b and 0.1 < r - l < 0.58):
            return []
    if any(a[3] > b[1] for a, b in itertools.pairwise(boxes)):
        return []
    return expand(boxes)


def expand(boxes):
    """Захватить внешние осевые марки, не включая заголовок соседнего плана."""
    out = []
    for i, (l, t, r, b) in enumerate(boxes):
        pad = min(0.02, 0.08 * (r - l))
        lower = boxes[i + 1][1] if i + 1 < len(boxes) else 1.0
        upper = boxes[i - 1][3] if i else 0.0
        out.append(
            [
                max(0.0, l - pad),
                max((t + upper) / 2, t - 0.003),
                min(1.0, r + pad),
                min((lower + b) / 2, b + pad),
            ]
        )
    return out
