"""Адресация опор по осям и подписям плана. Не решает вопрос о наклоне."""

import math
import re
from collections import defaultdict

_MARK = re.compile(r"КП\s*\d{2,3}(?:/\d{2,3})?", re.IGNORECASE)


def nearest_axes(center, axes):
    """Положение в исходных точках PDF. При повороте сетки меняются проекции."""
    angle = axes.get("rotation_deg", 0)
    if angle not in (0, 90, 180, 270) or not all(map(math.isfinite, center)):
        raise ValueError("Неподдерживаемая сетка осей")
    xy = center[::-1] if angle % 180 else center
    result = {}
    for dim, pos in zip("xy", xy, strict=True):
        grid = axes[dim + "_pt"]
        if not grid or not all(map(math.isfinite, grid.values())):
            raise ValueError("Нет координат осей")
        dist = min(abs(pos - v) for v in grid.values())
        result[dim] = sorted(k for k, v in grid.items() if abs(pos - v) <= dist + 0.01)
    return result


def read_labels(words, rotation):
    """Строка марки по блоку PDF. В легенде проверяем соседство по строке таблицы."""
    lines = defaultdict(list)
    for x, y, r, b, text, block, line, *_ in words:
        lines[block, line].append((text, x, y, r, b))
    legend = defaultdict(set)
    marks = set()
    for parts in lines.values():
        text = " ".join(p[0] for p in parts)
        m = _MARK.match(text)
        if not m or (m.end() < len(text) and text[m.end()] != " "):
            continue
        name = m[0].upper()
        tokens = parts[: len(name.split())]
        x = (min(p[1] for p in tokens) + max(p[3] for p in tokens)) / 2
        y = (min(p[2] for p in tokens) + max(p[4] for p in tokens)) / 2
        row = []
        for a, b, c, d, word, *_ in words:
            dx, dy = (a + c) / 2 - x, (b + d) / 2 - y
            u, v = {0: (dx, dy), 90: (-dy, dx), 180: (-dx, -dy), 270: (dy, -dx)}[
                rotation
            ]
            if 0 < u < 270 and abs(v) < 2:
                row.append(word.lower())
        if "колонна" in row:
            legend[name].update(set(row) & {"наклонная", "прямоугольная"})
        elif m.end() == len(text):
            marks.add((name, x, y))
    return sorted(marks), legend


def plan_hints(centers, axes, words, *, radius_pt):
    """Соседство без общей марки на две опоры. Радиус задаётся в точках PDF."""
    if not math.isfinite(radius_pt) or radius_pt <= 0:
        raise ValueError("Недопустимый радиус")
    marks, legend = read_labels(words, axes.get("rotation_deg", 0))
    result = {}
    for key, center in centers.items():
        item = result[key] = {"axes": nearest_axes(center, axes), "accepted": False}
        hits = [(math.dist(center, m[1:]), m) for m in marks]
        if not hits:
            continue
        dist, mark = min(hits)
        if dist > radius_pt or sum(d <= dist + 0.01 for d, _ in hits) != 1:
            continue
        if sum(math.dist(c, mark[1:]) <= dist + 0.01 for c in centers.values()) != 1:
            continue
        item.update(
            mark=mark[0],
            mark_pt=list(mark[1:]),
            distance_pt=round(dist, 2),
            legend=sorted(legend[mark[0]]),
        )
    return result
