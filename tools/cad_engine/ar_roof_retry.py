"""Поиск отдельных областей кровли в линейной графике без заливок стен.

Размерные выноски примыкают к контурам, поэтому результат — рамки для повторного
чтения, не профили строительных изделий и не источник площадей для ведомости.
"""

from collections import defaultdict

from shapely import LineString, union_all
from shapely.errors import ShapelyError
from shapely.ops import polygonize


def regions(page):
    import pymupdf

    if "кровл" not in page.get_text().lower():
        return None
    pens = defaultdict(list)
    angles = 0
    count = 0
    for d in page.get_drawings():
        if not d.get("width") or not d.get("color") or max(d["color"]) > 0.4:
            continue
        for kind, *args in d["items"]:
            if kind != "l":
                continue
            a, b = args
            count += 1
            if count > 80000:
                return {"reason": "line_budget"}
            if min(abs(a.x - b.x), abs(a.y - b.y)) > 5:
                angles += 1
            pens[round(d["width"], 2)].append(LineString(args))
    if not pens:
        return {"reason": "no_vector_lines"}
    lines = max(pens.values(), key=len)
    # Отказ до нодирования патологической сетки с огромным числом пересечений.
    from shapely import STRtree

    tree = STRtree(lines)
    hits = 0
    for line in lines:
        hits += len(tree.query(line))
        if hits > 2500000:
            return {"reason": "dense_grid"}
    try:
        parts = [p for p in polygonize(union_all(lines, grid_size=0.1)) if p.area > 10]
        merged = union_all(parts)
    except ShapelyError:
        return {"reason": "invalid_network"}
    bounds = []
    for p in getattr(merged, "geoms", [merged]):
        if p.area < 0.04 * page.rect.get_area() or p.area > 0.85 * page.rect.get_area():
            continue
        rect = pymupdf.Rect(p.bounds) * page.rotation_matrix
        if p.area < rect.get_area() * 0.4:
            continue
        bounds.append(
            [
                round(x / q, 6)
                for x, q in zip(
                    rect, [page.rect.width, page.rect.height] * 2, strict=True
                )
            ]
        )
    return {
        "reason": "review_line_regions" if bounds else "no_isolated_regions",
        "oblique_lines": angles,
        "bounds_norm": sorted(bounds, key=lambda r: (r[1], r[0])),
        "usable_as_solid": False,
    }


def _rows(page):
    """Два полуштриха засечки встречаются на размерной линии. Числа читаются целиком."""
    import re
    from collections import Counter

    marks = Counter()
    for path in page.get_drawings():
        for op, *pair in path["items"]:
            if op != "l":
                continue
            a, b = pair
            dx, dy = b.x - a.x, b.y - a.y
            if 1 < abs(dx) < 4 and abs(abs(dx) - abs(dy)) < 0.04:
                axis = int(dx * dy > 0)
                for q in pair:
                    marks[axis, round(q[axis], 2), round(q[1 - axis], 2)] += 1
    groups = defaultdict(set)
    for (axis, x, y), n in marks.items():
        if n >= 2:
            groups[axis, y].add(x)
    labels = defaultdict(list)
    for b in page.get_text("dict", flags=0)["blocks"]:
        for line in b.get("lines", []):
            s = "".join(span["text"] for span in line["spans"]).strip()
            if not re.fullmatch(r"[1-9]\d{0,2}(?:\s?\d{3})?", s):
                continue
            axis = int(abs(line["dir"][1]) > 0.99)
            x, y, r, t = line["bbox"]
            labels[axis].append(
                (
                    (y + t) / 2 if axis else (x + r) / 2,
                    r if axis else t,
                    int("".join(s.split())),
                )
            )
    return groups, labels


def check_rows(groups, labels, window):
    """Принимаются только полные, независимо размеченные разбивка и общий размер."""
    from itertools import pairwise

    passed = [[], []]
    for (axis, line), raw in groups.items():
        l, t, r, b = window
        if not (l if axis else t) < line < (r if axis else b):
            continue
        ticks = sorted(x for x in raw if (t if axis else l) < x < (b if axis else r))
        if not 2 <= len(ticks) <= 128:
            continue
        ns = []
        for a, z in pairwise(ticks):
            values = [
                n for u, v, n in labels[axis] if a < u < z and abs(v - line) < 1.5
            ]
            if len(values) != 1:
                break
            ns.append(values[0])
        if len(ns) != len(ticks) - 1:
            continue
        scale = sum(ns) / (ticks[-1] - ticks[0])
        if 0 < scale <= 500 and all(
            abs((z - a) * scale - n) <= 5
            for (a, z), n in zip(pairwise(ticks), ns, strict=True)
        ):
            passed[axis].append((line, ticks, ns, scale))
    proof = []
    for axis, options in enumerate(passed):
        choices = []
        for line, xs, ns, k in options:
            if len(ns) < 2:
                continue
            for other, x, n, _ in options:
                if (
                    n == [sum(ns)]
                    and 1 < abs(other - line) < 80
                    and max(abs(x[0] - xs[0]), abs(x[-1] - xs[-1])) < 0.15
                ):
                    choices.append(
                        {
                            "axis": axis,
                            "line": line,
                            "ticks": xs,
                            "total_line": other,
                            "parts_mm": ns,
                            "total_mm": n[0],
                            "mm_per_pt": k,
                        }
                    )
        if not choices:
            return {"status": "incomplete_dimension_chain", "axis": axis}
        proof.extend(choices)
    ratio = sum(p["mm_per_pt"] for p in proof) / len(proof)
    if any(abs(p["mm_per_pt"] / ratio - 1) > 0.001 for p in proof):
        return {"status": "conflicting_chains"}
    return {"status": "closed_axes", "mm_per_pt": ratio, "evidence": proof}


def local_scales(page, bounds):
    if page.rotation or not bounds or len(bounds) > 32:
        return []
    groups, labels = _rows(page)
    w, h = page.rect.width, page.rect.height
    result = []
    for i, (l, t, r, b) in enumerate(bounds):
        top = max([0] + [(bb + t) / 2 for _, _, _, bb in bounds if bb < t])
        bottom = min([1] + [(tt + b) / 2 for _, tt, _, _ in bounds if tt > b])
        window = [
            max(0, l - 0.08) * w,
            max(t - 0.08, top) * h,
            min(1, r + 0.08) * w,
            min(b + 0.08, bottom) * h,
        ]
        if any(
            j != i
            and a * w < window[2]
            and c * w > window[0]
            and d * h > window[1]
            and f * h < window[3]
            for j, (a, f, c, d) in enumerate(bounds)
        ):
            result.append({"status": "ambiguous_bounds"})
        else:
            result.append({"window_pt": window, **check_rows(groups, labels, window)})
    return result
