"""Ведомость подземной гидроизоляции объекта: что вошло в итог, суммы, предупреждения (ADR-0073).

Чистые функции: части, настройки, калибровки листов и составы читает вызывающий. Непринятое и не
определённое в итог не входит; одно место дважды не складывается, а молча не выбирается - решает
человек. Ни число слоёв, ни этажность площадь не умножают.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, get_args

from app.contracts.cad_underground import (
    CadUndergroundKindRead,
    CadUndergroundPartRead,
    CadUndergroundRead,
    CadUndergroundSettings,
    CadUndergroundSheetRef,
    CadUndergroundSumRead,
    CadUndergroundTotalsRead,
    CadUndergroundWarningRead,
    PartReason,
    UndergroundWarningCode,
)
from app.contracts.cad_underground_params import PartKind
from app.contracts.cad_waterproofing import CadWaterproofingTemplateRead
from app.services.cad_underground_checks import (
    Place,
    Placed,
    coverage,
    lost_beyond_joints,
    same_line,
    same_wall,
    slabs_overlap,
    walls_overlap_mm2,
)
from app.services.cad_underground_links import SheetLinks, link_sheets
from app.services.cad_underground_measure import (
    NO_SCALE,
    Levels,
    PartMeasure,
    SheetKey,
    SheetScale,
    UndergroundPart,
    measure_part,
)
from app.services.cad_underground_tracks import Track
from app.services.cad_zones import PageScale

MM_PER_M: Final = 1000.0
MM2_PER_M2: Final = 1_000_000.0
KINDS: Final[tuple[PartKind, ...]] = get_args(PartKind)

INCOMPLETE: Final[frozenset[UndergroundWarningCode]] = frozenset(
    (
        "part_undefined",
        "unreviewed",
        "no_template",
        "sheets_not_joined",
        "parts_overlap",
        "joint_broken",
        "joint_short",
        "joint_cut_lost",
        "slab_missing",
        "walls_gap",
        "edges_gap",
        "absent_conflict",
        "sheets_not_linked",
        "yard_wall_overlaps_wall",
    )
)
_PLACE_REASONS: Final[frozenset[PartReason]] = frozenset(("sheets_not_joined", "parts_overlap"))


@dataclass(slots=True)
class _Row:
    """Часть с величинами и тем, что видно только рядом с другими частями."""

    part: UndergroundPart
    measure: PartMeasure
    template: CadWaterproofingTemplateRead | None
    placed: Placed | None = None
    overlaps: list[uuid.UUID] = field(default_factory=list)

    @property
    def counted(self) -> bool:
        """Площадь в итоге; у места, где по проекту ничего нет, площади нет."""
        accepted = self.part.decision == "accepted" and not self.part.absent
        return accepted and not self.measure.reasons

    @property
    def assumed(self) -> bool:
        """Как в строках сборки: допущение части или основание её состава."""
        by_template = self.template is not None and self.template.basis == "assumption"
        return self.part.assumption or by_template

    def flag(self, reason: PartReason) -> None:
        if reason not in self.measure.reasons:
            self.measure.reasons.append(reason)


def _rows(
    parts: Sequence[UndergroundPart],
    settings: CadUndergroundSettings,
    scales: Mapping[SheetKey, PageScale],
    templates: Mapping[uuid.UUID, CadWaterproofingTemplateRead],
    links: SheetLinks,
) -> list[_Row]:
    rows: list[_Row] = []
    for part in parts:
        template = None if part.template_id is None else templates.get(part.template_id)
        # Лист скосов - только ссылка на источник: места на нём у них нет.
        if part.sheet is None or part.kind == "slope":
            rows.append(_Row(part, measure_part(part, settings), template))
            continue
        sheet = part.sheet
        cuts = links.cuts.get(sheet, [])
        measure = measure_part(part, settings, scales.get(sheet, NO_SCALE), cuts)
        placed = Placed(
            sheet=sheet,
            group=links.group(sheet),
            track=Track.of(links.placed(sheet, measure.spans)),
            ring=links.ring(sheet, measure.ring),
            cut_track=Track.of(links.placed(sheet, measure.cut_spans)),
            cut_rings=[links.ring(sheet, ring) for ring in measure.cut_rings],
            levels=Levels.of(part.params, settings),
        )
        rows.append(_Row(part, measure, template, placed))
    return rows


def _places(rows: Iterable[_Row]) -> list[Place]:
    return [
        (row.part, row.placed)
        for row in rows
        if row.placed is not None and row.part.decision != "excluded"
    ]


@dataclass(slots=True)
class _Slight:
    """Плиты двух листов, наложение которых сошло за неточность стыка: в итоге оно дважды."""

    part_ids: dict[uuid.UUID, None] = field(default_factory=dict)
    area_mm2: float = 0.0


def _check_places(rows: Sequence[_Row], links: SheetLinks) -> _Slight:
    """Повтор места и листы, о стыке которых ничего не сказано.

    Мешает только принятая часть: непринятый повтор принятую из итога не выбивает.
    """
    slight = _Slight()

    def same_place(row: _Row, other: _Row, at: Placed, other_at: Placed) -> bool:
        if row.part.kind == "slab":
            area, same = slabs_overlap(at, other_at)
            if area and not same:
                slight.part_ids |= {row.part.id: None, other.part.id: None}
                slight.area_mm2 += area
            return same
        if row.part.kind in ("wall", "yard_wall"):
            return same_wall(at, other_at, links)
        return same_line(at, other_at, links)

    drawn = [row for row in rows if row.placed is not None and row.part.decision != "excluded"]
    for number, row in enumerate(drawn):
        for other in drawn[number + 1 :]:
            at, other_at = row.placed, other.placed
            if row.part.kind != other.part.kind or at is None or other_at is None:
                continue
            reason: PartReason
            if not links.known(at.sheet, other_at.sheet):
                reason = "sheets_not_joined"
            elif same_place(row, other, at, other_at):
                reason = "parts_overlap"
                row.overlaps.append(other.part.id)
                other.overlaps.append(row.part.id)
            else:
                continue
            if other.part.decision == "accepted":
                row.flag(reason)
            if row.part.decision == "accepted":
                other.flag(reason)
    return slight


# --------------------------------------------------------------------------- суммы


def _m2(value: float | None) -> float | None:
    return None if value is None else value / MM2_PER_M2


def _m(value: float | None) -> float | None:
    return None if value is None else value / MM_PER_M


def _sum(rows: Iterable[_Row]) -> CadUndergroundSumRead | None:
    """Пусто - `null`; хоть одна площадь не определена - сумма тоже."""
    areas = [row.measure.area_mm2 for row in rows]
    if not areas:
        return None
    known = [area for area in areas if area is not None]
    whole = math.fsum(known) if len(known) == len(areas) else None
    return CadUndergroundSumRead(parts=len(areas), area_m2=_m2(whole))


def _kind_read(kind: PartKind, rows: Sequence[_Row]) -> CadUndergroundKindRead:
    return CadUndergroundKindRead(
        kind=kind,
        accepted=_sum(row for row in rows if row.counted),
        assumption=_sum(row for row in rows if row.counted and row.assumed),
        unreviewed=_sum(row for row in rows if row.part.decision is None),
        excluded=_sum(row for row in rows if row.part.decision == "excluded"),
        left_out=sum(row.part.decision == "accepted" and not row.counted for row in rows),
    )


def _totals(everything: Sequence[_Row]) -> CadUndergroundTotalsRead:
    # Где стены или края нет, считать нечего: в числе частей такое место обещало бы площадь.
    rows = [row for row in everything if not row.part.absent]
    whole = _kind_read("slab", rows)
    return CadUndergroundTotalsRead(
        accepted=whole.accepted,
        assumption=whole.assumption,
        no_template=_sum(row for row in rows if row.counted and row.template is None),
        unreviewed=whole.unreviewed,
        excluded=whole.excluded,
        left_out=whole.left_out,
        by_kind=[
            _kind_read(kind, found)
            for kind in KINDS
            if (found := [row for row in rows if row.part.kind == kind])
        ],
    )


# --------------------------------------------------------------------------- предупреждения


def _warnings(
    rows: Sequence[_Row],
    links: SheetLinks,
    scales: Mapping[SheetKey, SheetScale | None],
    slight: _Slight,
    roof_upstands: Sequence[str],
) -> list[CadUndergroundWarningRead]:
    result: list[CadUndergroundWarningRead] = []
    live = [row for row in rows if row.part.decision != "excluded"]
    places = _places(rows)

    def add(
        code: UndergroundWarningCode,
        part_ids: Iterable[uuid.UUID] = (),
        *,
        length_mm: float = 0.0,
        area_mm2: float = 0.0,
    ) -> None:
        ids = list(part_ids)
        result.append(
            CadUndergroundWarningRead(
                code=code,
                part_ids=ids,
                value_m=_m(length_mm or None),
                value_m2=_m2(area_mm2 or None),
            )
        )

    def warn(code: UndergroundWarningCode, chosen: Callable[[_Row], bool]) -> None:
        if ids := [row.part.id for row in live if chosen(row)]:
            add(code, ids)

    warn("part_undefined", lambda row: bool(set(row.measure.reasons) - _PLACE_REASONS))
    warn("unreviewed", lambda row: row.part.decision is None)
    warn("no_template", lambda row: row.counted and row.template is None)
    warn("sheets_not_joined", lambda row: "sheets_not_joined" in row.measure.reasons)
    warn("parts_overlap", lambda row: "parts_overlap" in row.measure.reasons)
    if slight.part_ids:
        add("slabs_overlap_slightly", slight.part_ids, area_mm2=slight.area_mm2)
    joints: tuple[tuple[UndergroundWarningCode, int], ...] = (
        ("joint_broken", links.broken),
        ("joint_short", links.short),
        ("joint_turned", links.turned),
    )
    for code, found in joints:
        if found:
            add(code)
    lost = lost_beyond_joints(places, links)
    if lost.parts:
        add("joint_cut_lost", lost.parts, length_mm=lost.length_mm, area_mm2=lost.area_mm2)
    if live and not any(row.part.kind == "slab" for row in live):
        add("slab_missing")

    check = coverage(places, links, scales)
    if check.walls_gap_mm:
        add("walls_gap", length_mm=check.walls_gap_mm)
    if check.edges_gap_mm:
        add("edges_gap", length_mm=check.edges_gap_mm)
    if check.conflicts:
        add("absent_conflict", check.conflicts, length_mm=check.conflict_mm)
    if check.unlinked:
        add("sheets_not_linked", check.unlinked)

    yards = [place for place in places if place[0].kind == "yard_wall"]
    pairs = [
        (yard[0].id, wall[0].id, walls_overlap_mm2(yard[1], wall[1], links))
        for yard in yards
        for wall in places
        if wall[0].kind == "wall"
    ]
    if twice := [(yard, wall, area) for yard, wall, area in pairs if area]:
        ids = dict.fromkeys(part_id for yard, wall, _ in twice for part_id in (yard, wall))
        area = math.fsum(area for _, _, area in twice)
        add("yard_wall_overlaps_wall", ids, area_mm2=area)
    if yards and roof_upstands:
        add("roof_upstand", [part.id for part, _ in yards])
        result[-1].names = list(roof_upstands)
    if slopes := [row for row in live if row.measure.rows_mm2]:
        area = math.fsum(row.measure.area_mm2 or 0.0 for row in slopes if row.counted)
        add("slope_overlaps_kept", [row.part.id for row in slopes], area_mm2=area)
    nothing = [row for row in live if row.part.absent and row.part.decision == "accepted"]
    if drawn := [row for row in nothing if row.measure.length_mm]:
        length = math.fsum(row.measure.length_mm or 0.0 for row in drawn)
        add("parts_absent", [row.part.id for row in drawn], length_mm=length)
    return result


# --------------------------------------------------------------------------- сборка


def _part_read(row: _Row) -> CadUndergroundPartRead:
    part, found = row.part, row.measure
    height, length = found.height, found.length_mm
    return CadUndergroundPartRead(
        id=part.id,
        kind=part.kind,
        name=part.name,
        source_note=part.source_note,
        assumption=part.assumption,
        decision=part.decision,
        template_id=part.template_id,
        template_name=None if row.template is None else row.template.name,
        assumed=row.assumed,
        sheet=None
        if part.sheet is None
        else CadUndergroundSheetRef(revision_id=part.sheet[0], page_index=part.sheet[1]),
        points=list(part.points),
        params=part.params,
        length_m=_m(length),
        height_mean_m=None if height is None or not length else _m(height.area_mm2 / length),
        height_min_m=None if height is None else _m(height.low_mm),
        height_max_m=None if height is None else _m(height.high_mm),
        doors_m2=_m2(found.doors_mm2),
        raise_m2=_m2(found.raise_mm2),
        rows_m2=[value / MM2_PER_M2 for value in found.rows_mm2],
        area_m2=_m2(found.area_mm2),
        ground_gap_m=_m(found.ground_gap_mm),
        cut_m2=_m2(found.cut_mm2),
        cut_m=_m(found.cut_mm),
        reasons=found.reasons,
        overlaps_with=row.overlaps,
        counted=row.counted,
        created_at=part.created_at,
        updated_at=part.updated_at,
    )


def build_underground(
    *,
    project_id: uuid.UUID,
    settings: CadUndergroundSettings,
    parts: Sequence[UndergroundPart],
    scales: Mapping[SheetKey, PageScale],
    templates: Mapping[uuid.UUID, CadWaterproofingTemplateRead],
    roof_upstands: Sequence[str] = (),
    sha256: str = "",
) -> CadUndergroundRead:
    """`templates` - составы области `underground`; `scales` - листы частей и стыков;
    `roof_upstands` - названия принятых составов кровли с заводом на стены."""
    in_mm = {sheet: SheetScale.of(scale) for sheet, scale in scales.items()}
    sheets = [part.sheet for part in parts if part.sheet is not None and part.kind != "slope"]
    links = link_sheets(settings.joints, in_mm, sheets)
    rows = _rows(parts, settings, scales, templates, links)
    slight = _check_places(rows, links)
    warnings = _warnings(rows, links, in_mm, slight, roof_upstands) if rows else []
    return CadUndergroundRead(
        project_id=project_id,
        sha256=sha256,
        settings=settings,
        parts=[_part_read(row) for row in rows],
        totals=_totals(rows),
        incomplete=any(warning.code in INCOMPLETE for warning in warnings),
        warnings=warnings,
    )
