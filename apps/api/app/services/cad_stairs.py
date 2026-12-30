"""Пробные лестницы в координатах проверенной проекции плит."""

from __future__ import annotations

from collections import Counter
from itertools import pairwise
from typing import TYPE_CHECKING

from app.contracts.cad_monolith import (
    MonolithDiagnosticsFile,
    MonolithOpeningReview,
    MonolithPageFile,
    MonolithStairPair,
)
from app.contracts.cad_slab_preview import CadSlabFloorRead, CadSlabPreviewRead, CadStairRead

if TYPE_CHECKING:
    from app.services.cad_mask_site import Projection


def _zone_candidates(pair: MonolithStairPair, reviews: list[MonolithOpeningReview]) -> list[int]:
    """Как в проверке линейного вида, зоны со stair_hold тоже учитываем при поиске совпадений."""
    axis = pair.axis
    start = min(pair.lower_span_pt[0], pair.upper_span_pt[0])
    end = max(pair.lower_span_pt[1], pair.upper_span_pt[1])
    mid = pair.upper_pt[len(pair.upper_pt) // 2]
    return [
        i
        for i, zone in enumerate(reviews)
        if zone.kind == "stairs"
        and min(p[1 - axis] for p in zone.ring_pt) == start
        and max(p[1 - axis] for p in zone.ring_pt) == end
        and min(p[axis] for p in zone.ring_pt) < mid < max(p[axis] for p in zone.ring_pt)
    ]


def unpaired_opening_reviews(diag: MonolithDiagnosticsFile) -> list[MonolithOpeningReview]:
    """Оставить в ручной очереди всё, кроме однозначно спаренных лестниц без удержания."""
    reviews = diag.opening_reviews
    if not diag.stair_pairs:
        return reviews.copy()

    sole_candidates: set[int] = set()
    pair_counts: Counter[int] = Counter()
    for pair in diag.stair_pairs:
        candidates = _zone_candidates(pair, reviews)
        pair_counts.update(candidates)
        if len(candidates) == 1:
            sole_candidates.add(candidates[0])
    return [
        zone
        for i, zone in enumerate(reviews)
        if i not in sole_candidates or pair_counts[i] != 1 or zone.stair_hold is not None
    ]


def _bound_pairs(page: MonolithPageFile) -> list[MonolithStairPair]:
    """По одной зоне и одному видимому верхнему маршу на пару, до поворота PDF."""
    diag = page.diagnostics
    zones = [z for z in diag.opening_reviews if z.kind == "stairs"]
    if not diag.stair_pairs or diag.opening_review_failed or len(diag.stair_pairs) > len(zones):
        return []
    runs = []
    for element in page.elements:
        if (
            element.element_class != "stairs"
            or element.details.get("view") != f"{page.page}.1"
            or element.details.get("roi") != 1
        ):
            continue
        for part in element.polygons_pt:
            if len(part) != 1:
                continue
            ring = part[0]
            if (
                len(ring) != 5
                or ring[0] != ring[-1]
                or any(len(p) != 2 for p in ring)
                or len({tuple(p) for p in ring}) != 4
                or any((a[0] == b[0]) == (a[1] == b[1]) for a, b in pairwise(ring))
            ):
                continue
            runs.append((ring, element.details.get("vertical_overlap")))

    matches: list[tuple[int, int, MonolithStairPair]] = []
    for pair in diag.stair_pairs:
        axis = pair.axis
        candidates = [i for i in _zone_candidates(pair, zones) if len(zones[i].ring_pt) == 5]
        if len(candidates) != 1 or zones[candidates[0]].stair_hold is not None:
            continue
        zone = zones[candidates[0]].ring_pt
        left, right = min(p[axis] for p in zone), max(p[axis] for p in zone)
        owners = []
        for i, (ring, _) in enumerate(runs):
            span = min(p[1 - axis] for p in ring), max(p[1 - axis] for p in ring)
            if span != pair.upper_span_pt:
                continue
            lo, hi = min(p[axis] for p in ring), max(p[axis] for p in ring)
            if not left <= lo < hi <= right:
                continue
            # Как в monolith_opening_reviews._flights: оба крайних штриха
            # исходного ряда, включая допуск 0,1 pt на координаты рёбер.
            ticks = [t for t in pair.upper_pt if lo - 0.1 <= t <= hi + 0.1]
            if len(ticks) >= 6 and abs(min(ticks) - lo) <= 0.1 and abs(max(ticks) - hi) <= 0.1:
                owners.append(i)
        if len(owners) == 1 and not runs[owners[0]][1]:
            matches.append((candidates[0], owners[0], pair))
    zone_count = Counter(z for z, _, _ in matches)
    run_count = Counter(r for _, r, _ in matches)
    return [p for z, r, p in matches if zone_count[z] == run_count[r] == 1]


def _project(
    pair: MonolithStairPair,
    frame: Projection,
    rotation: int,
    floor: CadSlabFloorRead,
    top: int,
) -> CadStairRead | None:
    from app.services.cad_mask_site import visual

    scale = frame.mm_per_pt
    dx, dy = frame.offset_mm
    lower, upper = pair.lower_pt, pair.upper_pt
    # Не подбираем число ступеней под высоту этажа. Визуализация с равными
    # подъёмами возможна лишь при согласованных шагах и правдоподобном подъёме.
    if (
        not 100 <= (top - floor.top_mm) / (len(lower) + len(upper)) <= 220
        or any(
            not 180 <= abs(a - b) * scale <= 420 for row in (lower, upper) for a, b in pairwise(row)
        )
        or any(abs(a - b) * scale > 100 for a, b in zip(lower, upper[::-1], strict=True))
        or any(
            not 740 <= (b - a) * scale <= 2410 for a, b in (pair.lower_span_pt, pair.upper_span_pt)
        )
    ):
        return None

    def point(t: float, across: float) -> tuple[float, float]:
        u, v = visual(*pair.point(t, across), *frame.size_pt, rotation)
        return (u * scale + dx) / 1000, (dy - v * scale) / 1000

    a, b = pair.lower_span_pt
    c, d = pair.upper_span_pt
    # Площадка соединяет именно торцы обоих маршей, даже если они смещены.
    ((left, end), first), ((start, right), second) = sorted(
        [(pair.lower_span_pt, lower[-1]), (pair.upper_span_pt, upper[0])]
    )
    middle = (end + start) / 2
    landing = [point(first, left)]
    if first != second:
        landing.extend([point(first, middle), point(second, middle)])
    landing.extend([point(second, right), point(pair.back_pt, right), point(pair.back_pt, left)])
    return CadStairRead(
        grid=floor.grid,
        floor=floor.floor,
        view=floor.view,
        top_mm=top,
        lower_m=[(point(t, a), point(t, b)) for t in lower],
        upper_m=[(point(t, c), point(t, d)) for t in upper],
        landing_m=landing,
        inferred=pair.inferred,
    )


def project(
    model: CadSlabPreviewRead, pages: dict[int, MonolithPageFile], frames: dict[str, Projection]
) -> None:
    """Один и тот же типовой план обоих этажей; по разным видам не переносим."""
    pairs: dict[str, list[MonolithStairPair]] = {}
    for low, high in pairwise(model.floors):
        if (
            low.grid != high.grid
            or low.floor + 1 != high.floor
            or low.view != high.view
            or low.vertical_top_mm != high.top_mm - high.thickness_mm
            or low.contact_hold
        ):
            continue
        page = pages[int(low.view.split(".")[0])]
        diag = page.diagnostics
        if (
            not diag.stair_pairs
            or page.sheet.mode != "vector_hatch"
            or low.view != f"{page.page}.1"
            or diag.line_warning
            or diag.view_fallback
        ):
            continue
        if low.view not in pairs:
            pairs[low.view] = _bound_pairs(page)
        frame = frames[low.view]
        for pair in pairs[low.view]:
            stair = _project(pair, frame, diag.rotation - frame.pdf_turn, low, high.top_mm)
            if stair:
                model.stairs.append(stair)
