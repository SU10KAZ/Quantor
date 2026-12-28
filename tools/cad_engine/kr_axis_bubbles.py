"""Резервное чтение составных марок в круглых выносках векторного PDF."""

import math
import re
from collections import defaultdict

_LABEL = re.compile(r"([0-9]{1,3}(?:[-/][0-9]{1,3})?)\.([0-9]{1,3}|[А-ЯA-Z]{1,2})")


def circle(d):
    r = d["rect"]
    lines = d["items"]
    if (
        not 5 < r.width < 65
        or abs(r.height - r.width) > r.width * 0.03
        or len(lines) < 12
    ):
        return None
    if any(t[0] != "l" for t in lines):
        return None
    x, y, radius = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, r.width / 2
    pts = [t[1] for t in lines]
    if any(math.dist(a[2], b) > 0.1 for a, b in zip(lines, pts[1:] + pts[:1])):
        return None
    if any(abs(math.dist((x, y), p) - radius) > 0.04 * radius for p in pts):
        return None
    return (x, y, radius)


def groups(words, circles, scale):
    """Только однозначный ряд и колонка одного префикса, Y направлен вверх."""
    if type(scale) not in (int, float) or not math.isfinite(scale) or scale <= 0:
        raise ValueError("Недопустимый масштаб")
    families = defaultdict(lambda: [[], []])
    for x0, y0, x1, y1, label, *_ in words:
        mark = _LABEL.fullmatch(label)
        if not mark:
            continue
        pos = ((x0 + x1) / 2, (y0 + y1) / 2)
        found = {(x, y) for x, y, r in circles if math.dist(pos, (x, y)) <= 0.35 * r}
        if len(found) == 1:
            families[mark[1]][int(mark[2].isdigit())].append((label, *found.pop()))
    result = {}
    for prefix, family in families.items():
        grid = {}
        for marks in family:
            if len(marks) < 3 or len({t[0] for t in marks}) != len(marks):
                break

            def span(i, marks=marks):
                return max(t[i] for t in marks) - min(t[i] for t in marks)

            dx, dy = span(1), span(2)
            if min(dx, dy) > 1 or max(dx, dy) < 10:
                break
            if dx > dy:
                grid["x"] = {t[0]: t[1] * scale for t in marks}
            else:
                grid["y"] = {t[0]: -t[2] * scale for t in marks}
        if len(grid) == 2:
            result[prefix] = grid
    return result


def page_grids(page, scale):
    return groups(
        page.get_text("words"),
        [c for d in page.get_drawings() if (c := circle(d))],
        scale,
    )
