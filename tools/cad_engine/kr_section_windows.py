"""Разделение видов разрезов и проекция параллельных участков на оси КР."""

from kr_section_proof import compare
from kr_section_slab import slab
from kr_section_steps import projected_intervals, stepped
from kr_section_trace import traces


def window(sheet, idx, w, h):
    """Проверяем только именованный вид с единственным рядом под заголовком."""
    frames = []
    for i, r in enumerate(sheet["rows"]):
        xx = r["marks"].values()
        lo, hi = min(xx), max(xx)
        labels = [
            (y, x, s) for s, x, y in sheet["titles"] if lo < x < hi and y < r["y"]
        ]
        if not labels:
            continue
        y, _, s = max(labels)
        if sum(abs(t - y) < 2 for t, _, _ in labels) != 1:
            continue
        frames.append((i, s, lo, hi, y, r["y"]))
    rows = [r for r in frames if r[0] == idx]
    if len(rows) != 1:
        return None
    _, name, lo, hi, y, bottom = rows[0]
    x0 = 0
    x1 = w
    for i, _, a, b, t, z in frames:
        if idx == i or t >= bottom or y >= z:
            continue
        if b < lo:
            x0 = max(x0, (b + lo) / 2)
        elif a > hi:
            x1 = min(x1, (a + hi) / 2)
        elif a >= lo - 1 and b <= hi + 1 and z > bottom and t == y:
            continue
        else:
            return None
    if not 0 <= x0 < lo < hi < x1 <= w or not 0 <= y < bottom <= h:
        return None
    return name, (x0, y, x1, bottom)


def cut_for(plan, axes, hit, name):
    if not hit["unique"]:
        return None
    scale, grid = axes
    i = 0 if hit["grid"] == "x" else 1
    a, b, c, d, e, f = plan["rot"]

    def span(index):
        values = grid[("x", "y")[index]].values()
        return sorted(
            x / scale * (a or c, b or d)[index] + (e, f)[index] for x in values
        )

    along = span(i)
    cross = span(1 - i)
    if not along or not cross:
        return None
    candidates = []
    for line in traces(plan, name, i == 0) + stepped(plan, name, i == 0):
        if line[0][i] >= along[0] or line[-1][i] <= along[-1]:
            continue
        if not all(cross[0] < p[1 - i] < cross[-1] for p in line):
            continue
        if len(line) == 2:
            mid = (line[0][1 - i] + line[1][1 - i]) / 2
            line = [[p[0], mid] if i == 0 else [mid, p[1]] for p in line]
        candidates.append(line)
    return candidates[0] if len(candidates) == 1 else None


def measure(polygons, plan, line, hit, scale, z0, z1, tips, edges, plate):
    i = 0 if hit["grid"] == "x" else 1
    a, b, c, d, e, f = plan["rot"]

    def project(x):
        pos = (x - (e, f)[i]) / (a or c, b or d)[i] * scale
        return (pos - hit["offset"]) / hit["scale"]

    intervals = projected_intervals(polygons, line, plan["rot"], i == 0)
    if not plate and len(intervals) != 1:
        return []
    results = []
    for span in intervals:
        lo, hi = sorted(map(project, span))
        if lo < hit["span"][0] or hi > hit["span"][1] or hi - lo < 1:
            continue
        proof = (slab if plate else compare)((lo, hi), hit, z0, z1, tips, edges)
        if proof:
            results.append(proof)
    return results


def local_geometry(frame, tips, edges):
    x, y, r, b = frame
    return (
        [p for p in tips if x < p[1] < r and y < p[2] < b],
        [
            e
            for e in edges
            if x < min(e[0], e[2])
            and max(e[0], e[2]) < r
            and y < min(e[1], e[3])
            and max(e[1], e[3]) < b
        ],
    )
