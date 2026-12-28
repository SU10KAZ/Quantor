"""Независимая сверка высоты по следу, парным граням и выноске основания."""

from shapely import LineString, Polygon
from shapely.affinity import affine_transform


def arrows(labels, segments):
    """Ищем рядом с подписью полку, стойку и обе диагонали наконечника."""
    flat = []
    posts = []
    legs = []
    for x, y, u, v in segments:
        if abs(y - v) < 0.1:
            flat.append((min(x, u), max(x, u), y))
        elif abs(x - u) < 0.1:
            posts.append((x, min(y, v), max(y, v)))
        elif 0.85 < abs((v - y) / (u - x)) < 1.15:
            legs.append((x, y, u - x) if y > v else (u, v, x - u))
    tips = []
    for x, a, b in posts:
        if not any(
            abs(x - u) < 0.22 and abs(b - v) < 0.22 and delta < 0
            for u, v, delta in legs
        ):
            continue
        if not any(
            abs(x - u) < 0.22 and abs(b - v) < 0.22 and delta > 0
            for u, v, delta in legs
        ):
            continue
        for l, r, y in flat:
            if abs(a - y) > 0.18 or min(abs(l - x), abs(r - x)) > 0.18:
                continue
            for z, boxes in labels.items():
                for x0, y0, x1, y1 in boxes:
                    if l <= x0 and r >= x1 and -0.25 <= a - y1 < 0.4 * (y1 - y0):
                        tips.append((int(z), x, b))
    return sorted(set(tips))


def projected(plan, polygons, line, h, scale):
    """Интервал по реальному сечению профиля с учётом внутренних колец."""
    a, b, c, d, e, f = plan["rot"]
    cut = LineString(line)
    parts = []
    for outer, *holes in polygons:
        shape = affine_transform(Polygon(outer, holes), [a, c, b, d, e, f])
        if not shape.is_valid or not cut.relate_pattern(shape, "T********"):
            continue
        piece = cut.intersection(shape)
        if piece.geom_type != "LineString":
            return None
        parts.append(piece)
    if len(parts) != 1:
        return None
    i = 0 if h["grid"] == "x" else 1
    k = (a or c, b or d)[i]
    values = sorted(
        ((pt[i] - (e, f)[i]) / k * scale - h["offset"]) / h["scale"]
        for pt in parts[0].coords
    )
    if (
        values[0] < h["span"][0]
        or values[-1] > h["span"][1]
        or values[-1] - values[0] < 1
    ):
        return None
    return (values[0], values[-1])


def compare(interval, hit, z0, z1, tips, edges):
    """Исключаем неоднозначность и отсутствие абсолютного высотного ориентира."""
    if not interval or not hit["unique"] or hit["residual_pt"] > 0.25:
        return None
    k = abs(hit["scale"])
    if k <= 0 or z1 <= z0:
        return None
    tol = min(0.28, 20 / k)
    groups = []
    for x in interval:
        sides = {
            (min(b, d), max(b, d))
            for a, b, c, d in edges
            if abs(a - x) < tol and abs(c - x) < tol and abs(d - b) > 2
        }
        groups.append(sides)
    matches = set()
    for top, bottom in groups[0]:
        if abs((bottom - top) * k - (z1 - z0)) > 20:
            continue
        if not any(abs(y - bottom) <= tol and z == z0 for z, _, y in tips):
            continue
        if any(abs(y - bottom) <= tol and z != z0 for z, _, y in tips):
            continue
        if any(abs(y - top) <= tol and abs(z - z1) > 20 for z, _, y in tips):
            continue
        for t, b in groups[1]:
            if (
                abs(t - top) > tol
                or abs(b - bottom) > tol
                or abs((b - t) * k - (z1 - z0)) > 20
            ):
                continue
            if not any(abs(y - b) <= tol and z == z0 for z, _, y in tips):
                continue
            matches.add((top, bottom, t, b))
    if len(matches) != 1:
        return None
    top, bottom, t, b = matches.pop()
    return {
        "code": "section_geometry",
        "accepted": False,
        "interval_pt": interval,
        "ends_pt": [top, bottom, t, b],
        "scale": k,
        "measured_mm": round((bottom - top + b - t) * k / 2, 1),
        "base_mm": z0,
        "top_mm": z1,
    }
