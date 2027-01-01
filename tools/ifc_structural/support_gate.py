"""Гейт полноты опор: опора, не попавшая в закрепление, останавливает скрининг."""

import math
from collections import Counter
from collections.abc import Sequence
from itertools import pairwise
from typing import Final

from .contracts import (
    DEFAULT_SUPPORT_GAP_TOLERANCE_M,
    Point2D,
    SupportAuditEntry,
    SupportAuditReport,
    SupportSpec,
)

# Погрешность вычитания координат: зазор ровно в допуск не должен давать HOLD.
_ROUNDING_M: Final = 1e-9


def point_to_segment_distance_m(p: Point2D, a: Point2D, b: Point2D) -> float:
    """Вернуть расстояние от точки до отрезка; отрезок может быть точкой."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_squared = dx * dx + dy * dy
    if length_squared == 0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    share = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_squared
    share = min(1.0, max(0.0, share))
    return math.hypot(p[0] - a[0] - share * dx, p[1] - a[1] - share * dy)


def _is_inside(p: Point2D, closed_ring: Sequence[Point2D]) -> bool:
    inside = False
    for (x0, y0), (x1, y1) in pairwise(closed_ring):
        if (y0 > p[1]) != (y1 > p[1]):
            crossing_x = x0 + (x1 - x0) * (p[1] - y0) / (y1 - y0)
            inside ^= p[0] < crossing_x
    return inside


def _distance_to_support_m(p: Point2D, support: SupportSpec) -> float:
    points = support.segment_or_polygon_m
    if len(points) == 1:
        return point_to_segment_distance_m(p, points[0], points[0])
    path = points
    if len(points) >= 3 and support.kind not in ("edge_simple", "edge_clamped"):
        path = (*points, points[0])
        # Узел внутри сечения стоит на опоре, как бы далеко ни был контур.
        if _is_inside(p, path):
            return 0.0
    return min(point_to_segment_distance_m(p, a, b) for a, b in pairwise(path))


def _audit_support(
    support: SupportSpec, nodes: Sequence[Point2D], tolerance_m: float
) -> SupportAuditEntry:
    excluded_reason = (support.excluded_reason or "").strip()
    if excluded_reason:
        return SupportAuditEntry(
            support_id=support.support_id,
            kind=support.kind,
            status="excluded_explicit",
            nearest_gap_m=None,
            matched_node_count=0,
            reason=excluded_reason,
        )
    gaps = [_distance_to_support_m(node, support) for node in nodes]
    nearest = min(gaps, default=None)
    matched = sum(gap <= tolerance_m + _ROUNDING_M for gap in gaps)
    if matched > 0:
        reason = f"узлов в допуске: {matched}"
    elif nearest is None:
        reason = "нет ни одного опорного узла"
    else:
        reason = (
            f"ближайший узел в {nearest * 1000:.1f} мм, "
            f"допуск {tolerance_m * 1000:.1f} мм"
        )
    return SupportAuditEntry(
        support_id=support.support_id,
        kind=support.kind,
        status="supported" if matched > 0 else "hold_gap_exceeded",
        nearest_gap_m=nearest,
        matched_node_count=matched,
        reason=reason,
    )


def audit_supports(
    supports: Sequence[SupportSpec],
    support_nodes_m: Sequence[Point2D],
    *,
    tolerance_m: float = DEFAULT_SUPPORT_GAP_TOLERANCE_M,
) -> SupportAuditReport:
    """После исключений должна остаться хотя бы одна опора.

    Для каждой оставшейся опоры нужен хотя бы один закреплённый узел.

    `support_nodes_m` - узлы, реально закреплённые в решателе, а не все узлы сетки:
    иначе потерянная опора внутри плиты выглядела бы найденной.
    """
    if not math.isfinite(tolerance_m) or tolerance_m < 0:
        raise ValueError("tolerance_m: требуется конечное неотрицательное число")
    if not all(math.isfinite(x) and math.isfinite(y) for x, y in support_nodes_m):
        raise ValueError("support_nodes_m: координаты должны быть конечными")
    entries = tuple(
        _audit_support(support, support_nodes_m, tolerance_m)
        for support in sorted(supports, key=lambda item: item.support_id)
    )
    counts = Counter(entry.status for entry in entries)
    hold_count = counts["hold_gap_exceeded"]
    return SupportAuditReport(
        entries=entries,
        tolerance_m=tolerance_m,
        total_supports=len(entries),
        supported_count=counts["supported"],
        excluded_count=counts["excluded_explicit"],
        hold_count=hold_count,
        ok=hold_count == 0 and counts["supported"] > 0,
    )
