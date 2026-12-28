"""Ограничение вертикали по низу следующей плиты. Контуры и отметки в мм."""

from math import isfinite
from typing import TypedDict

from shapely import MultiPolygon, Polygon, get_parts
from shapely.errors import ShapelyError
from shapely.geometry.base import BaseGeometry

type Shape = Polygon | MultiPolygon
type Evidence = dict[str, float | bool | list[float]]
_GAP_MM = 2.0
_MATCH_MM = 6.0


class TerminalResult(TypedDict):
    code: str
    ok: bool
    top_mm: float
    removed_m3: float
    evidence: Evidence


def _valid(shape: Shape) -> bool:
    return (
        isinstance(shape, (Polygon, MultiPolygon))
        and shape.is_valid
        and isfinite(shape.area)
        and shape.area > 0
    )


def _parts(shape: BaseGeometry) -> list[float]:
    """Касания могут добавлять к площадям изолированные линии и точки."""
    return sorted((p.area for p in get_parts(shape) if p.area > 0), reverse=True)


def _support(profile: Polygon, slab: Shape, proof: Evidence) -> str | None:
    contact = profile.intersection(slab)
    rest = profile.difference(slab)
    parts = _parts(contact)
    share = contact.area / profile.area
    # В отверстии одной части плиты может быть опорный остров другой части.
    holes_met = 0
    if not rest.is_empty:
        holes_met = sum(
            rest.relate_pattern(Polygon(ring), "2********")
            for part in get_parts(slab)
            for ring in part.interiors
        )
    # Проверяем весь остаток. Узкая щель в глубине профиля тоже близка к плите.
    far = rest if rest.is_empty else rest.difference(slab.buffer(_GAP_MM))
    edge_only = rest.is_empty or profile.exterior.buffer(_GAP_MM).covers(rest)
    proof.update(
        support_mm2=contact.area,
        support_share=share,
        support_parts_mm2=parts,
        unsupported_mm2=rest.area,
        unsupported_parts_mm2=_parts(rest),
        slab_holes_met=holes_met,
        gap_limit_mm=_GAP_MM,
        beyond_gap_mm2=far.area,
        edge_only=edge_only,
    )
    if holes_met:
        return "slab_hole"
    if len(parts) > 1:
        return "split_support"
    if share < 0.999:
        return "insufficient_support"
    if not far.is_empty:
        return "support_gap"
    if not edge_only or any(rest.intersects(ring) for ring in profile.interiors):
        return "internal_cut"
    return None


def _continuation(profile: Polygon, upper: Shape, proof: Evidence) -> str | None:
    common = profile.intersection(upper)
    lower_share = common.area / profile.area
    upper_share = common.area / upper.area
    parts = _parts(common)
    holes = sum(len(p.interiors) for p in get_parts(upper))
    # Границы включают внутренние кольца. Расстояние до залитой фигуры их скрывает.
    distance = profile.boundary.hausdorff_distance(upper.boundary)
    # Дискретный Хаусдорф по вершинам пропускает середину длинного разреза.
    lower_cut = profile.buffer(-_MATCH_MM).difference(upper).area
    upper_cut = upper.buffer(-_MATCH_MM).difference(profile).area
    proof.update(
        upper_mm2=upper.area,
        upper_parts_mm2=_parts(upper),
        upper_holes=holes,
        common_mm2=common.area,
        common_parts_mm2=parts,
        lower_share=lower_share,
        upper_share=upper_share,
        hausdorff_mm=distance,
        lower_inner_cut_mm2=lower_cut,
        upper_inner_cut_mm2=upper_cut,
    )
    if min(lower_share, upper_share) < 0.98:
        return "upper_coverage"
    if not distance <= _MATCH_MM:
        return "upper_deviation"
    if len(parts) != 1 or holes != len(profile.interiors) or lower_cut or upper_cut:
        return "upper_cut"
    return None


def seat_contact(profile: Polygon, slab: Shape) -> dict:
    """Самостоятельная проверка площади опоры при переносе целого тела без обрезки."""
    if not isinstance(profile, Polygon) or not _valid(profile) or not _valid(slab):
        raise ValueError("invalid_support")
    evidence: Evidence = {}
    code = _support(profile, slab, evidence)
    if code:
        raise ValueError(code)
    return evidence


def terminal(
    profile: Polygon,
    bottom: float,
    top: float,
    slab: Shape,
    soffit: float,
    deck: float,
    upper: Shape | None = None,
) -> TerminalResult:
    """Предложить только новый верх. Выше плиты требуется продолжение от deck."""
    proof: Evidence = {}

    def refuse(code: str) -> TerminalResult:
        return TerminalResult(
            code=code, ok=False, top_mm=top, removed_m3=0.0, evidence=proof
        )

    levels = (bottom, top, soffit, deck)
    if not all(type(z) in (int, float) and isfinite(z) for z in levels):
        return refuse("invalid_levels")
    if bottom >= top or soffit >= deck:
        return refuse("invalid_levels")
    if not bottom < soffit < top:
        return refuse("outside_height")
    try:
        if not isinstance(profile, Polygon) or not _valid(profile):
            return refuse("invalid_profile")
        if not _valid(slab):
            return refuse("invalid_slab")
        proof.update(
            profile_mm2=profile.area,
            profile_holes=len(profile.interiors),
            in_slab_mm=min(top, deck) - soffit,
            above_deck_mm=max(0, top - deck),
        )
        if reason := _support(profile, slab, proof):
            return refuse(reason)
        if top > deck:
            if upper is None:
                return refuse("missing_upper")
            if not _valid(upper):
                return refuse("invalid_upper")
            if reason := _continuation(profile, upper, proof):
                return refuse(reason)
    except ShapelyError:
        return refuse("geometry_error")
    return TerminalResult(
        code="to_soffit",
        ok=True,
        top_mm=soffit,
        removed_m3=profile.area * (top - soffit) / 1e9,
        evidence=proof,
    )
