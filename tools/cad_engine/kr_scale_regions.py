"""Локальные группы размеров по засечкам. Разные масштабы нельзя переносить между видами."""

import math
from statistics import median


def regions(dimensions):
    """Каждая запись — мм, x0, y0, x1, y1 в pt видимого листа."""
    points = set()
    for value, x, y, u, v in dimensions:
        if (
            not all(math.isfinite(a) for a in (value, x, y, u, v))
            or value <= 0
            or (x, y) == (u, v)
        ):
            raise ValueError("Некорректная размерная линия")
        if (x, y) > (u, v):
            x, y, u, v = u, v, x, y
        points.add((value / math.hypot(u - x, v - y), value, x, y, u, v))
    groups = []
    for point in sorted(points):
        if not groups or point[0] / groups[-1][0][0] > 1.01:
            groups.append([])
        groups[-1].append(point)
    result = []
    for items in groups:
        scale = median(a[0] for a in items)
        dirs = [math.atan2(v - y, u - x) for _, _, x, y, u, v in items]
        orthogonal = any(
            sum(abs(math.sin(a - b)) < 0.08 for b in dirs) >= 2
            and sum(abs(math.cos(a - b)) < 0.08 for b in dirs) >= 2
            for a in dirs
        )
        different = len({r[1] for r in items})
        result.append(
            {
                "accepted": False,
                "supported": orthogonal and different >= 3 and len(items) >= 5,
                "mm_per_pt": scale,
                "denominator": round(scale * 72 / 25.4, 2),
                "count": len(items),
                "dimensions": [list(r[1:]) for r in items],
            }
        )
    for a in result:

        def bounds(item):
            xs = [x for _, x, _, u, _ in item["dimensions"] for x in (x, u)]
            ys = [y for _, _, y, _, v in item["dimensions"] for y in (y, v)]
            return [min(xs), min(ys), max(xs), max(ys)]

        a["bbox"] = bounds(a)
    for i, a in enumerate(result):
        x, y, u, v = a["bbox"]
        a["separate"] = all(
            i == j
            or u < b["bbox"][0]
            or v < b["bbox"][1]
            or x > b["bbox"][2]
            or y > b["bbox"][3]
            for j, b in enumerate(result)
        )
    return result
