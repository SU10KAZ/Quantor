"""Коллизии АР и КР (ADR-0080). Чистый расчёт в исполнителе, маски живут один этаж."""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final
from uuid import UUID

from app.contracts.cad_clashes import (
    ClashHoldEntryRead,
    ClashInputSnapshotRead,
    ClashItemRead,
    ClashReportRead,
    ClashSkippedCheckRead,
    ClashSummaryRead,
)
from app.contracts.cad_clashes import ClashSeverity as Severity
from app.contracts.cad_clashes import ClashType as Kind
from app.services import axes_proof, monolith_doubts, plan_raster
from app.services import monolith_compare as mc
from app.services.cad_clash_detect_ar import (
    Checks,
    Finding,
    FloorElements,
    ar_box,
    center,
    check_elements,
)
from app.services.cad_sheet_axes import SkipError
from app.services.model_sheets import normalize_label
from app.services.monolith_kr_views import ClashGeometry, clash_geometry
from app.services.monolith_pairs import (
    ArFloor,
    HoldReason,
    KrView,
    Pairs,
    at_level,
    hold_reason_for_fit_error,
    hold_reasons_for_pair,
    near_level,
)
from app.services.plan_raster import Mask, PlanSizeError, Point

THICKNESS_MM: Final = 5

_RECOMMEND: Final = {
    Kind.MONOLITH_CONCRETE_OFFSET: "Сверьте привязку граней стен и колонн АР и КР к осям.",
    Kind.MASONRY_IN_KR_CONCRETE: "Согласуйте границы кладки с положением монолита КР.",
    Kind.MASONRY_UNSUPPORTED: "Проверьте опирание кладки на плиту, балки и стены КР.",
    Kind.AXIS_OFFSET: "Сверьте положение и маркировку оси на обоих листах.",
    Kind.LEVEL_OR_SLAB_THICKNESS_MISMATCH: "Согласуйте отметку верха и толщину плиты.",
    Kind.KR_OLDER_THAN_AR: "Уточните актуальность листа КР после выпуска АР.",
    Kind.DOOR_IN_KR_CONCRETE: "Согласуйте положение двери с несущими конструкциями.",
    Kind.DOOR_OPENING_MISMATCH: "Проверьте размеры проёма и высоту до низа балки.",
    Kind.SHAFT_BLOCKED_BY_SLAB: "Согласуйте контур выреза в плите с габаритом шахты.",
    Kind.SHAFT_VERTICAL_DISCONTINUITY: "Сверьте соосность и вырезы шахты на соседних этажах.",
    Kind.STAIR_OPENING_MISMATCH: "Уточните вырез под лестницу и высоту прохода.",
    Kind.OPENING_LEVEL_MISMATCH: "Сверьте отметки проёма с разрезом и низом конструкций КР.",
}

_HOLD: Final = {
    HoldReason.AXES_TOO_FEW: "Недостаточно общих марок осей",
    HoldReason.AXES_ONE_DIRECTION: "Общие оси только одного направления",
    HoldReason.AXES_UNCONFIRMED_AR: "Не подтверждены оси АР или посадка этажа в здании",
    HoldReason.AXES_UNCONFIRMED_KR: "Оси КР не доказывают место вида",
    HoldReason.AXES_RESIDUAL_EXCEEDED: "Оставшиеся оси не подтверждают посадку в допуске",
    HoldReason.AXES_AMBIGUOUS_SEAT: "Несколько подходящих посадок или видов на одном месте",
    HoldReason.AXES_SHARED_WITH_OTHER_BUILDING: "Марки осей общие для нескольких зданий",
    HoldReason.SCALE_UNCONFIRMED: "Масштаб вида не подтверждён",
    HoldReason.MULTIPLE_CORPS_ON_VIEW: "На виде сетки нескольких корпусов",
    HoldReason.UNSUPPORTED_ROTATION: "Поворот листа не поддерживается",
    HoldReason.SHEET_TEAR_AMBIGUOUS: "Нельзя однозначно сопоставить части листа с разрывом",
    HoldReason.LEVEL_MISSING_AR: "Нет отметки этажа АР",
    HoldReason.LEVEL_MISSING_KR: "Не прочитана отметка плиты КР",
    HoldReason.FLOOR_IDENTITY_CONFLICT: "Не доказано соответствие этажа и секции",
    HoldReason.UNREAD_KR_SHEET_OR_VOLUME: "Нет прочитанного листа или тома КР для этажа",
    HoldReason.PARTIAL_SHEET_COVERAGE: "Неполное покрытие, нет плиты или её толщины",
    HoldReason.TWIN_SECTION_AMBIGUOUS: "Лист КР одинаково подходит двум секциям",
    HoldReason.INVALID_PLAN_EXTENT: "Недопустимый габарит плана или элемента",
    HoldReason.TRACK_C_ELEMENT_MISSING: "Не найден элемент АР",
}


def clash_fingerprint(
    project_id: UUID,
    clash_type: Kind,
    ar_ref: str,
    kr_ref: str,
    cx_mm: float,
    cy_mm: float,
    level_bucket_mm: int,
    discriminator: str = "",
) -> str:
    key = (
        f"{project_id}|{clash_type}|{ar_ref}|{kr_ref}|"
        f"{round(cx_mm / 100)}|{round(cy_mm / 100)}|{level_bucket_mm}"
    )
    if discriminator:
        key += f"|{discriminator}"
    return hashlib.sha256(key.encode()).hexdigest()[:24]


@dataclass(frozen=True, slots=True)
class _Registration:
    views: tuple[KrView, ...]
    comparison: mc.Comparison | None
    reasons: tuple[HoldReason, ...]

    @property
    def proven(self) -> bool:
        return not self.reasons and self.comparison is not None and bool(self.views)


def _register(floor: ArFloor, views: Sequence[KrView], pairs: Pairs) -> _Registration:
    candidates = tuple(v for v in views if at_level(floor, v))
    found = tuple(v for v in candidates if pairs.here(floor.sheet, v))
    reasons = set[HoldReason]()
    if reason := monolith_doubts.hold_reason_for_doubt(floor, found, views, pairs):
        reasons.add(reason)
    if not floor.sheet.slab or not floor.sheet.slab_mm or not floor.sheet.monolith:
        reasons.add(HoldReason.PARTIAL_SHEET_COVERAGE)
    if not found:
        possible = tuple(
            v
            for v in views
            if pairs.related(floor, v) and (v in candidates or floor.number in v.numbers)
        )
        for view in possible:
            reasons.update(hold_reasons_for_pair(floor, view, pairs))
        if not reasons:
            reasons.add(
                HoldReason.FLOOR_IDENTITY_CONFLICT
                if views
                else HoldReason.UNREAD_KR_SHEET_OR_VOLUME
            )
        return _Registration(possible, None, tuple(sorted(reasons)))
    for view in found:
        reasons.update(hold_reasons_for_pair(floor, view, pairs))
    if reasons:
        return _Registration(found, None, tuple(sorted(reasons)))
    result = pairs.compare(floor, found)
    if isinstance(result, str):
        return _Registration(found, None, (HoldReason.AXES_AMBIGUOUS_SEAT,))
    for view in found:
        reasons.update(hold_reasons_for_pair(floor, view, pairs, result))
    if not result.kr_monolith_m2 or not result.ar_slab_m2 or not all(result.plates_mm):
        reasons.add(HoldReason.PARTIAL_SHEET_COVERAGE)
    if result.strays and not result.axes_confirmed:
        # Отклонённая ось не может доказывать свою собственную посадку.
        dropped = {normalize_label(label) for label, _ in result.strays}
        seats = []
        for view in found:
            seat = pairs._seated(floor.sheet, view)
            if seat is None:
                reasons.add(HoldReason.AXES_UNCONFIRMED_KR)
                continue
            lines = tuple(line for line in seat.lines if line.label not in dropped)
            seats.append(replace(seat, lines=lines))
        proven, shared = mc._proven(floor.sheet, seats, lambda key: pairs.single(floor, key))
        if not proven:
            fallback = HoldReason.AXES_RESIDUAL_EXCEEDED
            reasons.add(HoldReason.AXES_SHARED_WITH_OTHER_BUILDING if shared else fallback)
    return _Registration(found, result, tuple(sorted(reasons)))


def _offsets(checks: Checks, result: mc.Comparison, ar: mc.ArSheet, kr: Mask) -> None:
    for side, excess in (("AR", result.ar_only), ("KR", result.kr_only)):
        label = "АР" if side == "AR" else "КР"
        spots = list(excess.largest)
        if excess.count > len(spots):
            # Сверка для экрана именует только первые пять. Здесь нужны все участки.
            own = plan_raster.fill(ar.monolith)
            left, right = (own, kr) if side == "AR" else (kr, own)
            gone = left.beyond(right, mc.PLACE_MM)
            more = [spot for spot in gone.spots() if spot.m2 >= mc.SPOT_M2]
            tail = more[len(spots) :]
            spots.extend(mc.Spot(s.m2, None, mc._spot_box(gone, s)) for s in tail)
        for spot in spots:
            if spot.m2 >= mc.SPOT_M2:
                x, y, u, v = spot.bbox_mm or (0, 0, 0, 0)
                checks.findings.append(
                    Finding(
                        Kind.MONOLITH_CONCRETE_OFFSET,
                        f"Монолит только в {label} за пределами допуска {mc.PLACE_MM:g} мм",
                        spot.bbox_mm,
                        area=spot.m2,
                        axes=spot.axes,
                        discriminator=f"{side}:{u - x:g}x{v - y:g}",
                    )
                )


def _axes(checks: Checks, floor: ArFloor, view: KrView, pairs: Pairs, middle: Point) -> None:
    # В сводном списке отклонений этажа потерян вид КР, к которому относится ось.
    seat = pairs._seated(floor.sheet, view)
    assert seat is not None
    for name, gap in mc._strays(floor.sheet, [seat], lambda key: pairs.single(floor, key)):
        lines = floor.sheet.target.get(normalize_label(name), [])
        box = None
        if len(lines) == 1:
            x, y = mc.as_line(name, lines[0], True, middle).p
            box = x - gap, y - gap, x + gap, y + gap
        checks.findings.append(
            Finding(
                Kind.AXIS_OFFSET,
                f"Ось {name} смещена в КР",
                box,
                gap,
                axes_proof.MAX_RESIDUAL_MM,
                Severity.BLOCKER if gap > 100 else Severity.MAJOR,
                axes=name,
                kr_key=view.key,
                discriminator=f"{normalize_label(name)}:{view.key}",
            )
        )


def _levels(checks: Checks, floor: ArFloor, view: KrView, plate: int | None) -> None:
    assert floor.level_mm is not None and floor.sheet.slab_mm and plate
    level = near_level(floor.level_mm, view)
    assert level is not None
    for code, label, ar, kr, limit in (
        ("level", "Верх плиты", floor.level_mm, level, 50),
        ("thickness", "Толщина плиты", floor.sheet.slab_mm, plate, THICKNESS_MM),
    ):
        if (delta := abs(ar - kr)) <= limit:
            continue
        checks.findings.append(
            Finding(
                Kind.LEVEL_OR_SLAB_THICKNESS_MISMATCH,
                f"{label} АР {ar} мм, КР {kr} мм",
                None,
                delta,
                limit,
                Severity.BLOCKER if code == "level" and delta > 100 else Severity.MAJOR,
                kr_key=view.key,
                discriminator=code,
            )
        )
    if floor.dated is None or view.dated is None:
        checks.skip(Kind.KR_OLDER_THAN_AR, "Не прочитана дата выпуска АР или КР")
    elif view.dated < floor.dated:
        checks.findings.append(
            Finding(
                Kind.KR_OLDER_THAN_AR,
                f"Лист КР {view.dated[1]:02}.{view.dated[0]} выпущен раньше АР "
                f"{floor.dated[1]:02}.{floor.dated[0]}",
                None,
                severity=Severity.INFO,
                kr_key=view.key,
            )
        )


def _ar_ref(floor: ArFloor) -> str:
    key = floor.sheet.key.rsplit(":", 1)[-1]
    return f"{floor.revision_id}:{floor.page}:{key}"


def _kr_ref(views: Sequence[KrView]) -> str:
    return ",".join(f"{v.revision_id}:{v.key.partition(':')[2] or v.key}" for v in views)


def _item(
    project_id: UUID,
    number: int,
    floor: ArFloor,
    views: tuple[KrView, ...],
    pairs: Pairs,
    middle: Point,
    finding: Finding,
) -> ClashItemRead:
    assert floor.level_mm is not None
    if finding.kr_key:
        views = tuple(v for v in views if v.key == finding.kr_key)
    ar, kr = _ar_ref(floor), _kr_ref(views)
    box = finding.box
    x, y = center(box) if box else middle
    bucket = round(floor.level_mm / 100) * 100
    kr_box = None
    if box and len(views) == 1:
        fit = pairs.fit(floor.sheet, views[0])
        if isinstance(fit, mc.Fit) and views[0].view is not None:
            kr_box = fit.seat.inverse_bbox(box, views[0].view)
    return ClashItemRead(
        clash_id=f"CL-{number:04d}",
        clash_fingerprint=clash_fingerprint(
            project_id, finding.kind, ar, kr, x, y, bucket, finding.discriminator
        ),
        clash_type=finding.kind,
        severity=finding.severity,
        floor_label=floor.label,
        group_key=floor.group_key,
        elevation_mm=floor.level_mm,
        axes_label=finding.axes or (mc._near(x, y, floor.sheet.lines, {}) if box else None),
        cx_mm=x,
        cy_mm=y,
        bbox_mm=box,
        ar_sheet_ref=ar,
        kr_sheet_ref=kr,
        ar_bbox_pt=ar_box(floor.sheet, box) if box else None,
        kr_bbox_pt=kr_box,
        measured_value=finding.value,
        tolerance_value=finding.tolerance,
        area_m2=finding.area,
        global_id_ar=finding.ar_id,
        global_id_kr=finding.kr_id,
        description=finding.description,
        recommendation=_RECOMMEND[finding.kind],
    )


def _check(
    floor: ArFloor,
    registered: _Registration,
    pairs: Pairs,
    elements: FloorElements,
    below: FloorElements | None,
) -> tuple[Checks, Point]:
    result = registered.comparison
    assert result is not None and registered.proven
    checks = Checks()
    parts = []
    for view, plate in zip(registered.views, result.plates_mm, strict=True):
        fit = pairs.fit(floor.sheet, view)
        assert isinstance(fit, mc.Fit) and view.view is not None
        parts.append(clash_geometry(view, fit.seat))
        _levels(checks, floor, view, plate)
    geometry = ClashGeometry(
        tuple(s for part in parts for s in part.slabs),
        tuple(b for part in parts for b in part.beams),
        tuple(u for part in parts for u in part.uprights),
    )
    kr = plan_raster.fill(geometry.uprights)
    box = kr.box
    assert box is not None
    if result.strays:
        for view in registered.views:
            _axes(checks, floor, view, pairs, center(box))
    _offsets(checks, result, floor.sheet, kr)
    check_elements(checks, floor.sheet, elements, below, geometry, kr)
    return checks, center(box)


def detect_clashes(
    project_id: UUID,
    floors: Sequence[ArFloor],
    views: Sequence[KrView],
    *,
    track_c: Mapping[str, FloorElements] | None = None,
    unread_volumes: Sequence[str] = (),
) -> ClashReportRead:
    """Вход трека C по ArFloor.key. В отчёт этаж попадает целиком или одной группой HOLD."""
    ordered = sorted(floors, key=lambda f: (f.group_key, f.level_mm or 0, f.key))
    pairs = Pairs(ordered, tuple(unread_volumes))
    views = sorted(views, key=lambda v: v.key)
    clashes: list[ClashItemRead] = []
    holds: list[ClashHoldEntryRead] = []
    skipped: list[ClashSkippedCheckRead] = []
    previous: ArFloor | None = None
    proven = 0
    data = track_c or {}
    for floor in ordered:
        elements = data.get(floor.key, FloorElements())
        below = None
        if (
            previous
            and previous.group_key == floor.group_key
            and previous.level_mm != floor.level_mm
            and (
                floor.number is None
                or previous.number is None
                or floor.number == previous.number + 1
                or (previous.number, floor.number) == (-1, 1)
            )
        ):
            below = data.get(previous.key)
        previous = None
        try:
            registered = _register(floor, views, pairs)
            if registered.proven:
                checks, middle = _check(floor, registered, pairs, elements, below)
                rows = [
                    _item(project_id, i, floor, registered.views, pairs, middle, item)
                    for i, item in enumerate(checks.findings, len(clashes) + 1)
                ]
                clashes.extend(rows)
                skipped.extend(
                    ClashSkippedCheckRead(
                        clash_type=kind,
                        detail=detail,
                        floor_label=floor.label,
                        group_key=floor.group_key,
                        elevation_mm=floor.level_mm,
                        ar_sheet_ref=_ar_ref(floor),
                        kr_sheet_ref=_kr_ref(registered.views),
                    )
                    for kind, detail in sorted((*checks.skipped, *elements.skipped))
                )
                proven += 1
                previous = floor
                continue
        except (PlanSizeError, SkipError) as error:
            registered = _Registration((), None, (hold_reason_for_fit_error(error),))
        holds.extend(
            ClashHoldEntryRead(
                reason=reason,
                detail=_HOLD[reason],
                floor_label=floor.label,
                group_key=floor.group_key,
                elevation_mm=floor.level_mm,
                ar_sheet_ref=_ar_ref(floor),
                kr_sheet_ref=_kr_ref(registered.views) or None,
            )
            for reason in registered.reasons
        )
    if not ordered:
        holds.append(
            ClashHoldEntryRead(
                reason=HoldReason.LEVEL_MISSING_AR,
                detail="Нет этажей АР для сверки",
                floor_label="",
                group_key="",
                elevation_mm=None,
                ar_sheet_ref=None,
                kr_sheet_ref=None,
            )
        )
    counts = Counter(c.clash_type for c in clashes)
    missing = {s.clash_type for s in skipped}
    return ClashReportRead(
        project_id=project_id,
        inputs=ClashInputSnapshotRead(
            ar_revision_ids=sorted({f.revision_id for f in ordered}),
            kr_revision_ids=sorted({v.revision_id for v in views}),
        ),
        summary=ClashSummaryRead(
            proven_floors=proven,
            held_floors=len(ordered) - proven,
            confirmed=len(clashes) if clashes or not holds else None,
            by_type={k: counts[k] or (None if holds or k in missing else 0) for k in Kind},
            by_severity={s: sum(c.severity == s for c in clashes) for s in Severity},
        ),
        clashes=clashes,
        holds=holds,
        skipped_checks=skipped,
    )
