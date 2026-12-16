"""Пробные лестницы в координатах проверенной проекции плит."""

from __future__ import annotations

from itertools import pairwise
from typing import TYPE_CHECKING

from app.contracts.cad_monolith import MonolithPageFile, MonolithStairPair
from app.contracts.cad_slab_preview import CadSlabFloorRead, CadSlabPreviewRead, CadStairRead

if TYPE_CHECKING:
    from app.services.cad_mask_site import Projection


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
            or len(diag.stair_pairs) > sum(m.kind == "stairs" for m in diag.opening_reviews)
            or not any(
                e.element_class == "stairs" and not e.details.get("vertical_overlap")
                for e in page.elements
            )
        ):
            continue
        frame = frames[low.view]
        for pair in diag.stair_pairs:
            stair = _project(pair, frame, diag.rotation - frame.pdf_turn, low, high.top_mm)
            if stair:
                model.stairs.append(stair)
