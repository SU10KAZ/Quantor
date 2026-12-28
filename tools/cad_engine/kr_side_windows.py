"""Исключение боковой легенды на листе с единственным заголовком."""

from kr_grid_windows import evidence, headings


def detect(page):
    titles = headings(page)
    if (
        len(titles) != 1
        or "фундамент" not in titles[0][2].lower()
        or titles[0][1] > 0.12
    ):
        return []
    x = titles[0][0]
    _, insets = evidence(page)
    stops = [
        min(cx - w * 1.35, 2 * x - 0.02) for cx, _, w in insets if cx > 0.89 and x < 0.5
    ]
    if not stops or min(stops) < 0.55:
        return []
    return [[0.014, 0.003, min(stops), 0.99]]
