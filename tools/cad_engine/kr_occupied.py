"""Объём объединения прямых призм одной локальной группы в м³."""

from itertools import pairwise
from math import fsum

from shapely import union_all


def occupied(records, profiles, overlaps):
    """Пересчитываем по горизонтальным слоям только связанные группы пересечений."""
    graph = {}
    for a, b in overlaps:
        graph.setdefault(a, set()).add(b)
        graph.setdefault(b, set()).add(a)
    mapping = {r["gid"]: (r, p) for r, p in zip(records, profiles, strict=True)}
    if len(mapping) != len(records):
        raise ValueError("duplicate_gid")
    total = fsum(r["volume"] for r in records)
    delta = []
    triangles = False
    while graph:
        start = next(iter(graph))
        stack = [start]
        connected = set()
        while stack:
            g = stack.pop()
            if g in connected:
                continue
            connected.add(g)
            stack.extend(graph[g] - connected)
        triangles |= any(graph[g] & graph[h] for g in connected for h in graph[g])
        group = [mapping[g] for g in sorted(connected)]
        for g in connected:
            del graph[g]
        levels = sorted({r[k] for r, _ in group for k in ("z0", "z1")})
        for lo, hi in pairwise(levels):
            active = [p for r, p in group if r["z0"] <= lo and r["z1"] >= hi]
            if len(active) < 2:
                continue
            area = fsum(p.area for p in active) - union_all(active, grid_size=0).area
            delta.append(max(0.0, area) * (hi - lo) / 1e9)
    repeat = fsum(delta)
    pairs = fsum(overlaps.values())
    if repeat > pairs + 1e-7 or (not triangles and abs(repeat - pairs) > 1e-7):
        raise ValueError(f"inconsistent_overlaps {repeat} {pairs}")
    return {
        "union_m3": total - repeat,
        "repeat_m3": repeat,
        "pair_subtraction_safe": not triangles,
    }
