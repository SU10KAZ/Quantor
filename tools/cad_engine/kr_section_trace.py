"""Проверка положения разреза относительно плана в координатах PDF.

Точки листа после поворота, кроме исходных polygons_pt и осей масок.
Результаты служат для сверки. Пересечение следа с контуром само по себе
не доказывает положение граней на разрезе.
"""

import math
import re
from collections import defaultdict

from kr_section_axis import fit
from kr_section_pages import _MARK, _TITLE
from shapely import LineString, Polygon
from shapely.affinity import affine_transform

_NAME = re.compile(
    r"(?:разрез|сечение)?\s*([А-ЯA-Z0-9./]+)\s*[-–—]\s*\1(?:\s*\(.*\))?", re.IGNORECASE
)
_AXIS = re.compile(r"[0-9А-ЯA-Z]+(?:[-/.][0-9А-ЯA-Z]+){0,2}")


def split_sheet(lines, circles):
    """Отметки и марки из векторного листа. Не смешиваем ряды по вертикали."""
    labels = defaultdict(list)
    names = set()
    titles = []
    words = []
    for text, x, y, r, b in lines:
        if m := _MARK.fullmatch(text):
            z = (int(m[2]) * 1000 + int(m[3])) * (1 if m[1] == "+" else -1)
            labels[z].append([x, y, r, b])
        if m := _NAME.fullmatch(text):
            names.add(m[1])
            titles.append((m[1], (x + r) / 2, (y + b) / 2))
        if _AXIS.fullmatch(text):
            words.append((text, (x + r) / 2, (y + b) / 2))
    if not any(_TITLE.match(s[0]) for s in lines) or len(labels) < 4:
        return None
    rows = []
    for x, y, r in sorted(circles, key=lambda t: (t[1], t[0])):
        hits = {s for s, a, b in words if math.hypot(a - x, b - y) <= r * 0.4}
        if len(hits) != 1:
            continue
        if not rows or y - rows[-1][0] > 1:
            rows.append((y, defaultdict(set)))
        rows[-1][1][hits.pop()].add(x)
    grids = []
    for y, row in rows:
        if len(row) >= 3 and all(len(v) == 1 for v in row.values()):
            grids.append({"y": y, "marks": {k: min(v) for k, v in sorted(row.items())}})
    return {
        "titles": sorted(titles),
        "names": sorted(names),
        "labels": dict(labels),
        "rows": grids,
    }


def view_axes(page, view):
    """Только подтвержденный масштаб именно данного вида."""
    p, _, roi = view.partition(".")
    if str(page["page"]) != p:
        raise ValueError("Чужой вид")
    if not roi:
        axes = page.get("axes")
        scale = page.get("scale")
    else:
        d = page["diagnostics"]
        candidates = [r for r in d.get("region_candidates", []) if str(r["roi"]) == roi]
        scales = [
            s for k, s in d.get("view_scales", {}).items() if k.split(".")[0] == roi
        ]
        if len(candidates) != 1 or len(scales) != 1:
            return None
        axes = candidates[0]["axes"]
        scale = scales[0]
    if not axes or not scale or scale.get("status") != "confirmed":
        return None
    k = scale["mm_per_pt"]
    if not math.isfinite(k) or k <= 0:
        raise ValueError("Нет масштаба")
    return k, {
        dim: {label: x * k for label, x in axes[dim + "_pt"].items()}
        for dim in ("x", "y")
    }


def project(sheet, axes):
    if not axes:
        return []
    _, grid = axes
    result = []
    for i, r in enumerate(sheet["rows"]):
        match = fit(r["marks"], grid)
        for hit in match["matches"]:
            result.append(
                dict(
                    hit,
                    row=i,
                    unique=match["ok"],
                    span=[
                        min(r["marks"][k] for k in hit["labels"]),
                        max(r["marks"][k] for k in hit["labels"]),
                    ],
                )
            )
    return result


def traces(plan, name, horizontal):
    """Пара соосных жирных штрихов у двух одинаковых букв. Ломаные не достраиваем."""
    if not re.fullmatch("[А-ЯA-Z]", name):
        return []

    def xy(x, y):
        return (x, y) if horizontal else (y, x)

    letters = [
        xy((x + r) / 2, (y + b) / 2)
        for s, x, y, r, b in plan["pts"]
        if s.split("(")[0].strip() == name
    ]
    bars = set()
    for x, y, r, b in plan["bars"]:
        u, v = xy(x, y)
        w, h = xy(r, b)
        if w - u < 6 * (h - v):
            continue
        a, c = (u + w) / 2, (v + h) / 2
        hits = [
            (i, j)
            for i, j in letters
            if abs(i - a) < 1.9 * (w - u) and 3 < abs(j - c) < 1.6 * (w - u)
        ]
        if len(hits) == 1:
            bars.add((a, c, 1 if hits[0][1] > c else -1, w - u))
    found = []
    for a, c, side, width in sorted(bars):
        for u, v, other, length in sorted(bars):
            if (
                u - a > 5 * width
                and abs(c - v) < 1
                and side == other
                and abs(length - width) < 1
            ):
                found.append([xy(a, c), xy(u, v)])
    return found


def intersect(plan, polygons, trace):
    a, b, c, d, e, f = plan["rot"]
    line = LineString(trace)
    lengths = []
    for outer, *holes in polygons:
        shape = affine_transform(Polygon(outer, holes), [a, c, b, d, e, f])
        if not shape.is_valid:
            raise ValueError("Некорректный контур")
        if line.relate_pattern(shape, "T********"):
            lengths.append(line.intersection(shape).length)
    return sum(lengths)


def named_row(sheet, index):
    """Только однозначный заголовок над рядом, без наложения соседних видов."""

    def inside(r):
        x = list(r["marks"].values())
        return {s for s, a, b in sheet["titles"] if min(x) < a < max(x) and b < r["y"]}

    row = sheet["rows"][index]
    names = inside(row)
    if len(names) != 1:
        return None
    if any(names & inside(r) for i, r in enumerate(sheet["rows"]) if i != index):
        return None
    return next(iter(names))


def view_trace(sheet, hit, plan, axes):
    name = named_row(sheet, hit["row"])
    if not name or not hit["unique"]:
        return None
    scale, grid = axes
    # У координат x_pt повёрнутого плана значения откладываются по сырой Y.
    # Сравниваем со штрихами в системе отображения страницы.
    horizontal = hit["grid"] == "x"
    along = 0 if horizontal else 1
    a, b, c, d, e, f = plan["rot"]
    factors = (a or c, b or d)

    def span(dim):
        i = 0 if dim == "x" else 1
        return sorted(x / scale * factors[i] + (e, f)[i] for x in grid[dim].values())

    axis = span(hit["grid"])
    cross = span("y" if horizontal else "x")
    if not axis or not cross:
        return None
    cuts = []
    for line in traces(plan, name, horizontal):
        pos = line[0][1 - along]
        if (
            cross[0] < pos < cross[-1]
            and line[0][along] < axis[0]
            and line[1][along] > axis[-1]
        ):
            cuts.append(line)
    if len(cuts) == 1:
        return name, cuts[0]
    return None
