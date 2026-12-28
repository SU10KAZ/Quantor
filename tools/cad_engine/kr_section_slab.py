"""Толщина плиты на разрезе по двум горизонтальным граням и выноске верха.

Результат — геометрическое свидетельство для инженера, а не приёмка.
"""

from collections.abc import Iterable, Mapping, Sequence
from math import isfinite

LIMIT_MM = 15  # допуск толщины
TIP_PT = 0.28  # наконечник выноски до грани
RESIDUAL_PT = 0.25  # невязка привязки разреза к осям
FLAT_PT = 0.08  # перекос горизонтального штриха, как в kr_section_vectors
LEVEL_PT = 0.05  # разброс штрихов одной грани по высоте
MIN_SHARE = 0.25
MIN_PT = 10

type Span = tuple[float, float]


def union(spans: Iterable[Span]) -> list[Span]:
    """Объединяем только касание и наложение: разрыв остаётся разрывом."""
    result: list[Span] = []
    for a, b in sorted(spans):
        if result and a <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], b))
        else:
            result.append((a, b))
    return result


def common(first: list[Span], second: list[Span]) -> list[Span]:
    """Участки, где видны обе грани сразу."""
    return [
        (max(a, c), min(b, d))
        for a, b in first
        for c, d in second
        if min(b, d) > max(a, c)
    ]


def total(spans: Iterable[Span]) -> float:
    return sum(b - a for a, b in spans)


def faces(
    left: float, right: float, edges: Iterable[Sequence[float]]
) -> list[tuple[float, list[Span]]]:
    """Горизонтальные линии внутри участка: высота и видимые отрезки."""
    strokes = []
    for x0, y0, x1, y1 in edges:
        a, b = max(left, min(x0, x1)), min(right, max(x0, x1))
        if abs(y0 - y1) < FLAT_PT and b > a:
            strokes.append(((y0 + y1) / 2, a, b))
    groups: list[list[tuple[float, float, float]]] = []
    for stroke in sorted(strokes):
        # Считаем от первого штриха группы, чтобы близкие линии не слились цепочкой.
        if groups and stroke[0] - groups[-1][0][0] <= LEVEL_PT:
            groups[-1].append(stroke)
        else:
            groups.append([stroke])
    return [
        (
            sum(y * (b - a) for y, a, b in group) / sum(b - a for _, a, b in group),
            union((a, b) for _, a, b in group),
        )
        for group in groups
    ]


def slab(
    interval: Span | None,
    hit: Mapping[str, float],
    z0: float,
    z1: float,
    tips: Sequence[tuple[float, float, float]],
    edges: Iterable[Sequence[float]],
) -> dict[str, object] | None:
    """Единственная пара граней под выноской z1. Ось Y листа направлена вниз."""
    if not interval or not hit["unique"] or not hit["residual_pt"] <= RESIDUAL_PT:
        return None
    left, right = interval
    k = abs(hit["scale"])
    if not all(map(isfinite, (left, right, k, z0, z1))):
        return None
    if k <= 0 or z1 - z0 <= LIMIT_MM or right - left < MIN_PT:
        return None
    need = max(MIN_PT, MIN_SHARE * (right - left)) - 1e-6
    tol = min(TIP_PT, LIMIT_MM / k)
    levels = [face for face in faces(left, right, edges) if total(face[1]) >= need]

    # Верх выбирает только выноска, проектная толщина на выбор не влияет.
    tops = [
        face
        for face in levels
        if any(z == z1 and abs(y - face[0]) <= tol for z, _, y in tips)
    ]
    if len(tops) != 1:
        return None
    top, upper = tops[0]
    if any(z != z1 and abs(y - top) <= tol for z, _, y in tips):
        return None

    pairs = []
    for bottom, lower in levels:
        if bottom <= top or abs((bottom - top) * k - (z1 - z0)) > LIMIT_MM + 1e-6:
            continue
        shared = common(upper, lower)
        if total(shared) >= need:
            pairs.append((bottom, shared))
    if len(pairs) != 1:
        return None
    bottom, shared = pairs[0]
    if any(abs(z - z0) > LIMIT_MM and abs(y - bottom) <= tol for z, _, y in tips):
        return None
    return {
        "accepted": False,
        "measured_mm": round(float((bottom - top) * k), 1),
        "top_pt": round(float(top), 3),
        "bottom_pt": round(float(bottom), 3),
        "coverage": round(min(1.0, float(total(shared) / (right - left))), 4),
        "segments": [[float(a), float(b)] for a, b in shared],
    }
