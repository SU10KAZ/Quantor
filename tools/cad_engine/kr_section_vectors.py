"""Векторные окружности КР, включая разбитые PDF-экспортом на отдельные штрихи."""

import math
from collections import defaultdict

import pymupdf
from kr_axis_bubbles import circle


def rims(boxes, points):
    """Фон под надписью — только гипотеза. Проверяем край по всем 12 секторам."""
    bins = defaultdict(set)
    for x, y in points:
        bins[int(x // 32), int(y // 32)].add((x, y))
    for x, y, r in sorted(set(boxes)):
        sectors = set()
        for i in range(
            math.floor((x - r * 1.1) / 32), math.floor((x + r * 1.1) / 32) + 1
        ):
            for j in range(
                math.floor((y - r * 1.1) / 32), math.floor((y + r * 1.1) / 32) + 1
            ):
                for a, b in bins.get((i, j), ()):
                    if abs(math.hypot(a - x, b - y) - r) < 0.04 * r:
                        sectors.add(round(math.atan2(b - y, a - x) * 6 / math.pi) % 12)
        if len(sectors) == 12:
            yield x, y, r


def vectors(page):
    boxes = []
    points = set()
    centers = set()
    edges = set()
    rot = page.rotation_matrix
    for d in page.get_drawings():
        r = d["rect"]
        if c := circle(d):
            centers.add(c)
        elif (
            d["type"] == "f"
            and 5 < r.width < 65
            and abs(r.height - r.width) < 0.03 * r.width
        ):
            boxes.append(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, r.width / 2))
        elif d["type"] == "s":
            for item in d["items"]:
                if item[0] != "l":
                    continue
                _, a, b = item
                if math.dist(a, b) < 12:
                    points.update((tuple(a), tuple(b)))
                if d.get("width", 0) < 0.35:
                    continue
                u, v = a * rot, b * rot
                if min(abs(u.x - v.x), abs(u.y - v.y)) < 0.08 and math.dist(u, v) > 2:
                    edges.add(tuple(round(i, 3) for i in (*u, *v)))
    for c in rims(boxes, points):
        if not any(math.dist(v[:2], c[:2]) < 0.3 for v in centers):
            centers.add(c)
    return sorted(
        tuple(round(i, 3) for i in (*(pymupdf.Point(x, y) * rot), r))
        for x, y, r in centers
    ), sorted(edges)


def leaders(page):
    """Тонкие линии выносок. Обратное направление отрезка допустимо."""
    rot = page.rotation_matrix
    result = set()
    for path in page.get_drawings():
        if path["type"] != "s" or path["width"] > 0.35:
            continue
        for item in path["items"]:
            if item[0] != "l":
                continue
            u, v = item[1] * rot, item[2] * rot
            if math.dist(u, v) > 4:
                result.add(tuple(round(i, 3) for i in (*u, *v)))
    return sorted(result)
