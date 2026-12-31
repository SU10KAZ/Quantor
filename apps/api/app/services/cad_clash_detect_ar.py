"""Проверки элементов АР на доказанном месте. Координаты и абсолютные отметки в мм здания."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import TypeGuard

from app.contracts.cad_clashes import Beam, Box
from app.contracts.cad_clashes import ClashSeverity as Severity
from app.contracts.cad_clashes import ClashType as Kind
from app.contracts.cad_clashes import FloorElements as FloorElements
from app.contracts.cad_clashes import Opening as Opening
from app.contracts.cad_clashes import Shaft as Shaft
from app.contracts.cad_clashes import Stair as Stair
from app.services import plan_raster
from app.services.monolith_compare import EDGE_MM, SPOT_M2, ArSheet, _spot_box
from app.services.monolith_kr_views import ClashGeometry, edge_shift_mm, shape_bounds
from app.services.plan_raster import Mask, PlanSizeError, Point, Shape, fill


@dataclass(frozen=True, slots=True)
class Finding:
    kind: Kind
    description: str
    box: Box | None
    value: float | None = None
    tolerance: float | None = None
    severity: Severity = Severity.MAJOR
    area: float | None = None
    axes: str | None = None
    ar_id: str | None = None
    kr_id: str | None = None
    kr_key: str | None = None
    discriminator: str = ""


@dataclass(slots=True)
class Checks:
    findings: list[Finding] = field(default_factory=list)
    skipped: set[tuple[Kind, str]] = field(default_factory=set)

    def skip(self, kind: Kind, detail: str) -> None:
        self.skipped.add((kind, detail))

    def combine_opening(self, start: int) -> None:
        """У размеров и балки одного проёма один отпечаток. Сохраняем самое строгое требование."""
        grouped: dict[Kind, Finding] = {}
        for item in self.findings[start:]:
            first = grouped.get(item.kind)
            if first is None:
                grouped[item.kind] = item
                continue
            main = item if item.severity == Severity.BLOCKER else first
            text = f"{first.description}. {item.description}"
            grouped[item.kind] = replace(main, description=text)
        self.findings[start:] = grouped.values()


def center(box: Box) -> Point:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def ar_box(ar: ArSheet, box: Box) -> Box | None:
    if ar.to_sheet_pt is None:
        return None
    points = []
    for x in box[::2]:
        for y in box[1::2]:
            point = ar.to_sheet_pt((x, y))
            if point is None or not all(map(math.isfinite, point)):
                return None
            if ar.page_size_pt and not all(
                0 <= a <= b for a, b in zip(point, ar.page_size_pt, strict=True)
            ):
                return None
            points.append(point)
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _known(value: float | None) -> TypeGuard[float]:
    return value is not None and math.isfinite(value)


def has_area(shape: Shape) -> bool:
    if not shape or any(len(ring) < 3 for ring in shape):
        return False
    if not all(math.isfinite(c) for ring in shape for point in ring for c in point):
        return False
    area = plan_raster.area_mm2(shape)
    return math.isfinite(area) and area > 0


def _masonry(
    checks: Checks, ar: ArSheet, elements: FloorElements, upright: Mask, support: Mask
) -> None:
    inside = fill(ar.masonry).common(upright)
    kind = Kind.MASONRY_IN_KR_CONCRETE
    large = [spot for spot in inside.spots() if spot.m2 >= 0.02]
    for spot in large:
        checks.findings.append(
            Finding(kind, "Кладка пересекает бетон КР", _spot_box(inside, spot), area=spot.m2)
        )
    if not large and inside.area_m2 >= 0.1:
        checks.findings.append(
            Finding(kind, "Суммарное пересечение кладки и бетона", inside.box, area=inside.area_m2)
        )

    for i, wall in enumerate(ar.masonry):
        mask = fill([wall])
        outside = mask.beyond(support, EDGE_MM)
        if outside.area_m2 < SPOT_M2:
            continue
        width = elements.masonry_mm[i] if i < len(elements.masonry_mm) else None
        if not width and len(wall[0]) == 4:
            # Короткая сторона прямоугольного сечения, в том числе повёрнутого.
            width = round(min(math.dist(p, wall[0][j - 1]) for j, p in enumerate(wall[0])))
        deep = mask.beyond(support, width / 2) if width and 0 < width <= 2000 else None
        for spot in outside.spots():
            if spot.m2 < SPOT_M2:
                continue
            box = _spot_box(outside, spot)
            severe = spot.m2 >= 0.05
            if not severe and deep is not None and box is not None:
                severe = deep.area_m2 > deep.outside(box, 0).area_m2
            elif not severe and deep is None:
                checks.skip(Kind.MASONRY_UNSUPPORTED, "Нет толщины кладки для оценки свеса")
            checks.findings.append(
                Finding(
                    Kind.MASONRY_UNSUPPORTED,
                    "Кладка выходит за опору КР",
                    box,
                    severity=Severity.BLOCKER if severe else Severity.MAJOR,
                    area=spot.m2,
                )
            )


def _door_concrete(checks: Checks, door: Opening, overlap: Mask, geometry: ClashGeometry) -> None:
    spots = overlap.spots()
    for spot in spots:
        if spot.m2 < SPOT_M2 or (box := _spot_box(overlap, spot)) is None:
            continue
        depth = geometry.opening_depth(door.shape, box if len(spots) > 1 else None)
        if depth > 50:
            checks.findings.append(
                Finding(
                    Kind.DOOR_IN_KR_CONCRETE,
                    "Дверной проём пересекает стену или колонну КР",
                    box,
                    depth,
                    50,
                    Severity.BLOCKER,
                    spot.m2,
                    ar_id=door.global_id,
                )
            )


def _centroid(shape: Shape) -> Point:
    total = x = y = 0.0
    for index, ring in enumerate(shape):
        cross = sx = sy = 0.0
        for i, (a, b) in enumerate(ring):
            c, d = ring[i - 1]
            weight = c * b - a * d
            cross += weight
            sx += (a + c) * weight
            sy += (b + d) * weight
        sign = math.copysign(1.0, cross) * (-1 if index else 1)
        total += sign * cross
        x += sign * sx
        y += sign * sy
    if total <= 0:
        raise PlanSizeError("Площадь проёма не определена")
    return x / (3 * total), y / (3 * total)


def _opening(
    checks: Checks,
    ar: Opening,
    elements: FloorElements,
    beams: tuple[tuple[Beam, Mask], ...],
    upright: Mask,
    geometry: ClashGeometry,
) -> None:
    dimensions, levels = Kind.DOOR_OPENING_MISMATCH, Kind.OPENING_LEVEL_MISMATCH
    box, mask, point = shape_bounds(ar.shape), fill([ar.shape]), _centroid(ar.shape)
    if ar.door:
        _door_concrete(checks, ar, mask.common(upright), geometry)
    start = len(checks.findings)
    matches = [
        kr
        for kr in elements.kr_openings
        if kr.door == ar.door and math.dist(point, _centroid(kr.shape)) <= 150
    ]
    # Несколько подходящих проёмов не дают однозначной пары.
    kr = matches[0] if len(matches) == 1 else None
    overlaps = [beam for beam, body in beams if mask.common(body).rows]
    sill, head = ar.sill_mm, ar.head_mm
    known = [
        (b.bottom_mm, b.global_id)
        for b in overlaps
        if _known(b.bottom_mm) and _known(sill) and b.bottom_mm > sill
    ]
    if not beams or len(known) != len(overlaps) or not _known(head):
        if ar.door:
            checks.skip(dimensions, "Нет отметки низа балки или верха двери")
        checks.skip(levels, "Не сверена отметка проёма относительно балок")
    if not _known(elements.soffit_mm) or not _known(head):
        checks.skip(levels, "Нет отметки низа перекрытия или верха проёма")

    def compare(
        kind: Kind, label: str, first: float | None, other: float | None, tolerance: int
    ) -> None:
        if not _known(first) or not _known(other) or not math.isfinite(first - other):
            checks.skip(kind, f"Нет однозначной пары значений для проверки «{label}»")
            return
        delta = abs(first - other)
        if delta > tolerance:
            checks.findings.append(
                Finding(
                    kind,
                    f"{label} в АР и КР различается на {delta:g} мм",
                    box,
                    delta,
                    tolerance,
                    ar_id=ar.global_id,
                    kr_id=kr.global_id if kr else None,
                )
            )

    if ar.door:
        compare(dimensions, "Ширина двери", ar.width_mm, kr.width_mm if kr else None, 50)
        compare(dimensions, "Высота двери", ar.height_mm, kr.height_mm if kr else None, 30)
    compare(levels, "Отметка низа проёма", ar.sill_mm, kr.sill_mm if kr else None, 30)
    compare(levels, "Отметка верха проёма", ar.head_mm, kr.head_mm if kr else None, 30)

    def overhead(kind: Kind, text: str) -> None:
        if not known or not _known(head):
            return
        bottom, guid = min(known, key=lambda pair: pair[0])
        gap = head - bottom
        if not math.isfinite(gap):
            checks.skip(kind, "Не определено расстояние над проёмом")
        elif gap > 0:
            severe = kind == dimensions and gap >= 100
            checks.findings.append(
                Finding(
                    kind,
                    text,
                    box,
                    gap,
                    0,
                    Severity.BLOCKER if severe else Severity.MAJOR,
                    ar_id=ar.global_id,
                    kr_id=guid,
                )
            )

    if ar.door:
        overhead(dimensions, "Балка ниже верха двери")
    if _known(elements.soffit_mm):
        known.append((elements.soffit_mm, None))
    overhead(levels, "Верх проёма выше низа балки или перекрытия")
    checks.combine_opening(start)


def _shaft(
    checks: Checks,
    shaft: Shaft,
    below: FloorElements | None,
    slab: Mask,
    holes: tuple[tuple[Shape, Mask], ...],
) -> None:
    box, mask = shape_bounds(shaft.shape), fill([shaft.shape])
    blocked = mask.common(slab).area_m2
    matches = [hole for hole, cutout in holes if mask.common(cutout).rows]
    if len(matches) > 1:
        checks.skip(Kind.SHAFT_BLOCKED_BY_SLAB, f"Несколько вырезов КР у шахты {shaft.key}")
    shift = edge_shift_mm(shaft.shape, matches[0]) if len(matches) == 1 else 0.0
    if blocked > 0.01 or shift > 50:
        checks.findings.append(
            Finding(
                Kind.SHAFT_BLOCKED_BY_SLAB,
                "Плита КР перекрывает шахту или смещена кромка выреза",
                box,
                shift if shift > 50 else blocked,
                50 if shift > 50 else 0.01,
                Severity.BLOCKER,
                blocked,
                ar_id=shaft.global_id,
                discriminator=shaft.key,
            )
        )

    vertical = Kind.SHAFT_VERTICAL_DISCONTINUITY
    adjacent = [
        s for s in (below.shafts if below else ()) if s.key == shaft.key and has_area(s.shape)
    ]
    missing = shaft.missing_slab_openings
    for marker in missing:
        if ":gap:z" in marker:
            checks.skip(vertical, f"Пропущен этаж АР у шахты {shaft.key} ({marker})")
    if any(":gap:z" not in marker for marker in missing):
        text = "На пути шахты отсутствует вырез плиты"
    elif missing:
        return
    elif len(adjacent) == 1 and not any(":gap:z" in m for m in adjacent[0].missing_slab_openings):
        other = fill([adjacent[0].shape])
        area = max(mask.area_m2, other.area_m2)
        if not mask.rows or not other.rows:
            checks.skip(vertical, f"Не определено сечение шахты {shaft.key}")
            return
        share = mask.common(other).area_m2 / area
        shift = edge_shift_mm(shaft.shape, adjacent[0].shape)
        if share >= 0.95 - 1e-12 and shift <= 50:
            return
        text = f"Совпадение шахт соседних этажей {share:.1%}, смещение кромок {shift:g} мм"
    else:
        checks.skip(vertical, "Нет сечения той же шахты на соседнем подтверждённом этаже")
        return
    checks.findings.append(
        Finding(
            vertical,
            text,
            box,
            severity=Severity.BLOCKER,
            ar_id=shaft.global_id,
            discriminator=shaft.key,
        )
    )


def _stair(checks: Checks, stair: Stair, holes: Mask) -> None:
    kind = Kind.STAIR_OPENING_MISMATCH
    mask = fill([stair.shape])
    outside = mask.without(holes)
    if outside.area_m2 >= 0.02 and mask.beyond(holes, 50).rows:
        checks.findings.append(
            Finding(
                kind,
                "Марш или площадка выходит за вырез плиты КР",
                outside.box,
                severity=Severity.BLOCKER,
                area=outside.area_m2,
                ar_id=stair.global_id,
                discriminator="opening",
            )
        )
    if not _known(stair.clearance_mm):
        checks.skip(kind, "Нет высоты прохода над лестницей")
    elif stair.clearance_mm < 2000:
        checks.findings.append(
            Finding(
                kind,
                "Недостаточная высота прохода над лестницей",
                shape_bounds(stair.shape),
                stair.clearance_mm,
                2000,
                ar_id=stair.global_id,
                discriminator="clearance",
            )
        )


def check_elements(
    checks: Checks,
    ar: ArSheet,
    elements: FloorElements,
    below: FloorElements | None,
    geometry: ClashGeometry,
    upright: Mask,
) -> None:
    if elements.invalid_extent:
        raise PlanSizeError("Недопустимый габарит элемента АР")
    shafts = []
    for shaft in elements.shafts:
        if has_area(shaft.shape):
            shafts.append(shaft)
        else:
            detail = f"Нет площади сечения шахты {shaft.key}"
            checks.skip(Kind.SHAFT_BLOCKED_BY_SLAB, detail)
            checks.skip(Kind.SHAFT_VERTICAL_DISCONTINUITY, detail)
    stairs = []
    for index, stair in enumerate(elements.stairs, 1):
        if has_area(stair.shape):
            stairs.append(stair)
        else:
            checks.skip(Kind.STAIR_OPENING_MISMATCH, f"Нет площади элемента лестницы №{index}")
    beams = tuple((b, fill([b.shape])) for b in elements.beams)
    slab = fill(geometry.slabs)
    holes: tuple[tuple[Shape, Mask], ...] = tuple(
        ([r], fill([[r]])) for shape in geometry.slabs for r in shape[1:]
    )
    support = plan_raster.merged([slab, upright, fill(b.shape for b in geometry.beams)])
    # Mask.common выравнивает строки битовым сдвигом. Проверяем общий размах до сдвига.
    extent = support.box
    if extent is None or not slab.rows:
        raise PlanSizeError("Проверяемая плита не содержит бетона")
    parts: tuple[Opening | Stair | Shaft | Beam, ...] = (
        *elements.beams,
        *elements.openings,
        *elements.kr_openings,
        *stairs,
        *shafts,
    )
    for element in parts:
        x, y, u, v = shape_bounds(element.shape)
        plan_raster.check_size(
            min(x, extent[0]), min(y, extent[1]), max(u, extent[2]), max(v, extent[3])
        )
    _masonry(checks, ar, elements, upright, support)
    if not any(item.door for item in elements.openings):
        checks.skip(Kind.DOOR_IN_KR_CONCRETE, "Нет контуров дверей АР")
        checks.skip(Kind.DOOR_OPENING_MISMATCH, "Нет контуров дверей АР")
    if not elements.openings:
        checks.skip(Kind.OPENING_LEVEL_MISMATCH, "Нет проёмов АР")
    for opening in elements.openings:
        _opening(checks, opening, elements, beams, upright, geometry)
    if not elements.shafts:
        checks.skip(Kind.SHAFT_BLOCKED_BY_SLAB, "Нет контуров лифтовых шахт")
        checks.skip(Kind.SHAFT_VERTICAL_DISCONTINUITY, "Нет контуров лифтовых шахт")
    for shaft in shafts:
        _shaft(checks, shaft, below, slab, holes)
    if not elements.stairs:
        checks.skip(Kind.STAIR_OPENING_MISMATCH, "Нет контуров маршей и площадок")
    else:
        clear = plan_raster.merged([cutout for _, cutout in holes]).without(slab)
        for stair in stairs:
            _stair(checks, stair, clear)
