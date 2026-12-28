"""Ведомость кровли вида листа и решения человека по участкам (ADR-0064).

Участки берутся из `walls.json` последнего удачного прогона; количества считаются при чтении и не
хранятся. Решение хранит точку внутри участка: после нового прогона оно находит участок, который
накрывает точку. Не нашло или на участок пришлось два решения - предупреждение, участок с двумя
решениями не считается принятым. Площадь или источник контура участка изменились после решения -
решение не действует: участок снова «не проверен». Рампы - те же участки и решения, но считаются по
наклонной поверхности и отдельно от кровли. Модель нигде не участвует.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_roof import (
    CadRoofAreaRead,
    CadRoofDecisionWrite,
    CadRoofLayer,
    CadRoofLayerRead,
    CadRoofRampsRead,
    CadRoofRiseRead,
    CadRoofSheetRead,
    CadRoofTemplateRead,
    CadRoofWarningRead,
    RoofDecision,
    RoofVolumeReason,
    RoofWarningCode,
    WallsRoof,
    WallsRoofArea,
    WallsRoofRise,
)
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadRoofDecision, Job
from app.services import cad_finishes, cad_roof_templates
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof_geometry import (
    mm_to_norm,
    norm_to_mm,
    point_in_area,
    representative_point,
)
from app.services.geometry.transform import NormalizedPoint
from app.storage.base import ObjectStorage

MM2_PER_M2: Final = 1_000_000.0
MM3_PER_M3: Final = 1_000_000_000.0
MM_PER_M: Final = 1000.0
# Площадь участка разошлась с сохранённой в решении больше чем на эту долю - решение устарело.
DECISION_AREA_TOLERANCE: Final = 0.02
MESSAGE_NOT_COMPUTED: Final = "Кровля не посчитана: пересчитайте конструкции листа"
MESSAGE_NO_FRAME: Final = "Кадр листа не подтверждён: решение по участку не сохранить"
MESSAGE_LOST_UNKNOWN: Final = "Кровля не посчитана: потерянные решения не определить"
MESSAGE_LOST_NO_FRAME: Final = "Кадр листа не подтверждён: потерянные решения не определить"


@dataclass(frozen=True, slots=True)
class RoofSheetKey:
    """Вид листа, к которому привязаны решения: не зависит от задания прогона."""

    project_id: uuid.UUID
    revision_id: uuid.UUID
    page_index: int
    view: int


def roof_areas(roof: WallsRoof | None) -> list[WallsRoofArea]:
    """Участки кровли есть только у посчитанной. Кровля на листе есть, но не посчитана
    (`missing`) - рампы остаются: их площадь от неё не зависит."""
    if roof is None or roof.status == "not_roof":
        return []
    return [area for area in roof.areas if roof.status != "missing" or area.kind == "ramp"]


# --------------------------------------------------------------------------- сопоставление


def area_at(areas: Sequence[WallsRoofArea], point: tuple[float, float]) -> WallsRoofArea | None:
    """Участок под точкой; участки перекрылись - меньший."""
    found = [area for area in areas if point_in_area(point, area.shell, area.holes)]
    return min(found, key=lambda area: area.area_mm2, default=None)


@dataclass(frozen=True, slots=True)
class DecisionMatch:
    by_area: dict[str, list[CadRoofDecision]]
    # Решения, не попавшие ни в один участок (без кадра - все).
    lost: list[CadRoofDecision]


def match_decisions(
    areas: Sequence[WallsRoofArea],
    frame: FinishFrame | None,
    decisions: Sequence[CadRoofDecision],
) -> DecisionMatch:
    by_area: dict[str, list[CadRoofDecision]] = {}
    lost: list[CadRoofDecision] = []
    for row in decisions:
        area = (
            None
            if frame is None
            else area_at(areas, norm_to_mm(NormalizedPoint(row.x_norm, row.y_norm), frame))
        )
        if area is None:
            lost.append(row)
        else:
            by_area.setdefault(area.id, []).append(row)
    return DecisionMatch(by_area, lost)


def is_outdated(row: CadRoofDecision, area: WallsRoofArea) -> bool:
    """Участок под точкой решения уже не тот, который видел человек."""
    drift = abs(area.area_mm2 - row.area_mm2)
    return (
        row.source != area.source
        or row.area_kind != area.kind
        or drift > DECISION_AREA_TOLERANCE * row.area_mm2
    )


# --------------------------------------------------------------------------- ведомость


def _measured_m2(area: WallsRoofArea) -> float:
    """Площадь, по которой считаются слои: кровля - в плане, рампа - по наклонной поверхности."""
    if area.kind == "ramp" and area.slope_area_mm2 is not None:
        return area.slope_area_mm2 / MM2_PER_M2
    return area.area_mm2 / MM2_PER_M2


def _slope_volume(
    area: WallsRoofArea, layer: CadRoofLayer, thickness_mm: float | None, *, only_slope: bool
) -> tuple[float | None, RoofVolumeReason | None]:
    """Слой по уклону: площадь x наименьшая толщина + подъём; без подъёма не определён.

    Подъём с допущением (`partial`) входит: число относится ко всему участку, о проверке говорит
    предупреждение `rise_assumed`.
    """
    rise = area.rise
    if area.kind == "ramp":
        return None, "ramp"
    if not only_slope:
        return None, "slope_layers"
    if layer.coats > 1:
        return None, "slope_coats"
    if thickness_mm is None:
        return None, "no_thickness"
    if rise is None:
        return None, "rise_not_computed"
    if rise.status == "missing" or rise.volume_mm3 is None:
        return None, "rise_missing"
    return _measured_m2(area) * thickness_mm / MM_PER_M + rise.volume_mm3 / MM3_PER_M3, None


def layer_quantities(
    area: WallsRoofArea,
    layer: CadRoofLayer,
    low_thickness_mm: float | None = None,
    *,
    only_slope: bool = True,
) -> CadRoofLayerRead:
    """Площадь x число слоёв, объём и завод на стены по всей границе участка (отдельно).

    `low_thickness_mm` - толщина по участку: заменяет наименьшую толщину слоя по уклону.
    `only_slope` - слой по уклону в составе один: на два слоя подъём и толщину не разделить.
    """
    # На рампе слой по уклону не считается: заменять нечего.
    by_area = layer.by_slope and only_slope and low_thickness_mm is not None and area.kind == "roof"
    thickness = low_thickness_mm if by_area else layer.thickness_mm
    area_m2 = _measured_m2(area)
    volume: float | None = None
    reason: RoofVolumeReason | None = None
    if layer.by_slope:
        volume, reason = _slope_volume(area, layer, thickness, only_slope=only_slope)
    elif thickness is None:
        reason = "no_thickness"
    else:
        volume = area_m2 * thickness / MM_PER_M * layer.coats
    upstand_area: float | None = None
    if layer.upstand_mm is not None:
        boundary_m = (area.perimeter_mm + area.holes_perimeter_mm) / MM_PER_M
        upstand_area = boundary_m * layer.upstand_mm / MM_PER_M * layer.coats
    return CadRoofLayerRead(
        work=layer.work,
        material=layer.material,
        thickness_mm=thickness,
        template_thickness_mm=layer.thickness_mm,
        thickness_by_area=by_area,
        coats=layer.coats,
        by_slope=layer.by_slope,
        thickness_max_mm=layer.thickness_max_mm,
        upstand_mm=layer.upstand_mm,
        area_m2=area_m2 * layer.coats,
        volume_m3=volume,
        volume_reason=reason,
        upstand_area_m2=upstand_area,
        upstand_volume_m3=None
        if upstand_area is None or thickness is None
        else upstand_area * thickness / MM_PER_M,
    )


def _rise_read(rise: WallsRoofRise) -> CadRoofRiseRead:
    return CadRoofRiseRead(
        status=rise.status,
        reason=rise.reason,
        volume_m3=None if rise.volume_mm3 is None else rise.volume_mm3 / MM3_PER_M3,
        mean_mm=rise.mean_mm,
        max_mm=rise.max_mm,
        residual_mm=rise.residual_mm,
        drains=rise.drains,
        basis=rise.basis,
        label_conflicts=rise.label_conflicts,
    )


def rise_assumed(row: CadRoofAreaRead) -> bool:
    """Подъём посчитан с допущением или невязкой: число есть, но его надо проверить."""
    return (
        row.kind == "roof"
        and row.rise is not None
        and row.rise.status == "partial"
        and row.rise.volume_m3 is not None
    )


def _over_limit(row: CadRoofAreaRead) -> bool:
    """Наименьшая толщина вместе с наибольшим подъёмом больше предела хотя бы у одного слоя."""
    peak = None if row.rise is None else row.rise.max_mm
    return peak is not None and any(
        layer.by_slope
        and layer.volume_reason != "slope_layers"
        and layer.thickness_mm is not None
        and layer.thickness_max_mm is not None
        and layer.thickness_mm + peak > layer.thickness_max_mm
        for layer in row.layers
    )


def _area_read(
    area: WallsRoofArea,
    rows: Sequence[CadRoofDecision],
    templates: dict[uuid.UUID, CadRoofTemplateRead],
) -> CadRoofAreaRead:
    decision: RoofDecision | None = None
    template: CadRoofTemplateRead | None = None
    outdated: CadRoofDecision | None = None
    low_thickness: float | None = None
    if len(rows) == 1:
        if is_outdated(rows[0], area):
            outdated = rows[0]
        else:
            decision = "excluded" if rows[0].decision == "excluded" else "accepted"
            low_thickness = rows[0].low_thickness_mm
            if decision == "accepted" and rows[0].template_id is not None:
                template = templates.get(rows[0].template_id)
    layers = [] if template is None else template.layers
    only_slope = sum(layer.by_slope for layer in layers) <= 1
    return CadRoofAreaRead(
        id=area.id,
        kind=area.kind,
        area_m2=area.area_mm2 / MM2_PER_M2,
        slope_area_m2=(area.area_mm2 if area.slope_area_mm2 is None else area.slope_area_mm2)
        / MM2_PER_M2,
        rise=None if area.rise is None else _rise_read(area.rise),
        perimeter_m=area.perimeter_mm / MM_PER_M,
        holes_perimeter_m=area.holes_perimeter_mm / MM_PER_M,
        shell=area.shell,
        holes=area.holes,
        low_mm=area.low_mm,
        high_mm=area.high_mm,
        other_marks_mm=area.other_marks_mm,
        slopes_permille=area.slopes_permille,
        evidence=area.evidence,
        source=area.source,
        decision=decision,
        conflict=len(rows) > 1,
        template_id=None if template is None else template.id,
        template_name=None if template is None else template.name,
        layers=[
            layer_quantities(area, layer, low_thickness, only_slope=only_slope) for layer in layers
        ],
        low_thickness_mm=low_thickness,
        outdated_m2=None if outdated is None else outdated.area_mm2 / MM2_PER_M2,
        previous_template_id=None if outdated is None else outdated.template_id,
        previous_low_thickness_mm=None if outdated is None else outdated.low_thickness_mm,
    )


def build_roof_sheet(
    *,
    key: RoofSheetKey,
    roof: WallsRoof | None,
    view_kind: str | None,
    frame: FinishFrame | None,
    decisions: Sequence[CadRoofDecision],
    templates: Sequence[CadRoofTemplateRead],
    walls_sha256: str,
) -> CadRoofSheetRead:
    areas = roof_areas(roof)
    match = match_decisions(areas, frame, decisions)
    by_id = {template.id: template for template in templates}
    rows = [_area_read(area, match.by_area.get(area.id, []), by_id) for area in areas]
    computed = roof is not None and roof.status in ("ok", "partial")

    # Рампы в суммы кровли не входят: у них своя площадь - по наклонной поверхности.
    def total(selected: Sequence[CadRoofAreaRead]) -> float | None:
        found = (row.area_m2 for row in selected if row.kind == "roof")
        return sum(found, 0.0) if computed else None

    def ramps_total(selected: Sequence[CadRoofAreaRead]) -> float:
        return sum((row.slope_area_m2 for row in selected if row.kind == "ramp"), 0.0)

    unreviewed = [row for row in rows if row.decision is None]
    excluded = [row for row in rows if row.decision == "excluded"]
    accepted = [row for row in rows if row.decision == "accepted"]
    no_template = [row for row in accepted if row.template_id is None]
    warnings: list[CadRoofWarningRead] = []

    def warn(code: RoofWarningCode, selected: Sequence[CadRoofAreaRead] = ()) -> None:
        warnings.append(CadRoofWarningRead(code=code, area_ids=[row.id for row in selected]))

    if roof is None or roof.status == "missing":
        warn("roof_not_computed")
    elif roof.status == "partial":
        warn("roof_partial")
    if match.lost:
        warn("decision_lost")
    if conflicts := [row for row in rows if row.conflict]:
        warn("decision_conflict", conflicts)
    if outdated := [row for row in rows if row.outdated_m2 is not None]:
        warn("decision_outdated", outdated)
    if no_template:
        warn("no_template", no_template)
    if lines := [row for row in rows if row.source == "lines" and row.decision is None]:
        warn("lines_unreviewed", lines)
    if rows and view_kind == "roof_exit":
        warn("roof_exit_sheet")
    if bare := [
        row
        for row in rows
        if row.decision != "excluded" and all(part.upstand_mm is None for part in row.layers)
    ]:
        warn("parapets_not_included", bare)
    if over := [row for row in rows if _over_limit(row)]:
        warn("slope_over_limit", over)
    if assumed := [row for row in rows if row.decision != "excluded" and rise_assumed(row)]:
        warn("rise_assumed", assumed)
    if disputed := [
        row
        for row in rows
        if row.decision != "excluded" and row.rise is not None and row.rise.label_conflicts > 0
    ]:
        warn("slope_labels_conflict", disputed)
    return CadRoofSheetRead(
        revision_id=key.revision_id,
        page_index=key.page_index,
        view=key.view,
        walls_sha256=walls_sha256,
        status=None if roof is None else roof.status,
        # Без блока (старый файл) решает заголовок листа; `not_roof` движка - не кровля.
        is_roof_sheet=view_kind in ("roof", "roof_exit")
        if roof is None
        else roof.status != "not_roof",
        message=MESSAGE_NOT_COMPUTED if roof is None else roof.message,
        areas=rows,
        accepted_m2=total(accepted),
        unreviewed_m2=total(unreviewed),
        excluded_m2=total(excluded),
        no_template_m2=total(no_template),
        ramps=CadRoofRampsRead(
            accepted_m2=ramps_total(accepted),
            unreviewed_m2=ramps_total(unreviewed),
            excluded_m2=ramps_total(excluded),
            no_template_m2=ramps_total(no_template),
        )
        if any(row.kind == "ramp" for row in rows)
        else None,
        lost_decisions=len(match.lost),
        warnings=warnings,
    )


# --------------------------------------------------------------------------- база


async def load_decisions(session: AsyncSession, key: RoofSheetKey) -> list[CadRoofDecision]:
    rows = await session.scalars(
        select(CadRoofDecision)
        .where(
            CadRoofDecision.project_id == key.project_id,
            CadRoofDecision.revision_id == key.revision_id,
            CadRoofDecision.page_index == key.page_index,
            CadRoofDecision.view == key.view,
        )
        .order_by(CadRoofDecision.created_at, CadRoofDecision.id)
    )
    return list(rows)


async def sheet_frame(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    parent: Job,
    key: RoofSheetKey,
) -> FinishFrame | None:
    """Кадр вида - тот же, по которому считается отделка.

    Читает хранилище: записи вызывают до блокировки кровли.
    """
    return await cad_finishes._sheet_frame(
        session,
        storage,
        parent=parent,
        revision_id=key.revision_id,
        page_index=key.page_index,
        view=key.view,
    )


async def stored_roof_sheet(
    session: AsyncSession,
    *,
    key: RoofSheetKey,
    document: WallsDocument,
    walls_sha256: str,
    frame: FinishFrame | None,
    templates: Sequence[CadRoofTemplateRead] | None = None,
    decisions: Sequence[CadRoofDecision] | None = None,
) -> CadRoofSheetRead:
    """Ведомость по уже прочитанным расчёту и кадру: только база, без хранилища."""
    if decisions is None:
        decisions = await load_decisions(session, key)
    if templates is None:
        templates = [
            cad_roof_templates.template_read(row)
            for row in await cad_roof_templates.list_templates(session, project_id=key.project_id)
        ]
    title = document.heights.title
    return build_roof_sheet(
        key=key,
        roof=document.roof,
        view_kind=None if title is None else title.kind,
        frame=frame,
        decisions=decisions,
        templates=templates,
        walls_sha256=walls_sha256,
    )


async def load_roof_sheet(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    parent: Job,
    key: RoofSheetKey,
    document: WallsDocument,
    walls_sha256: str,
    templates: Sequence[CadRoofTemplateRead] | None = None,
) -> CadRoofSheetRead:
    """Ведомость для чтения; кадр берётся из хранилища только когда есть что сопоставлять."""
    decisions = await load_decisions(session, key)
    frame = (
        await sheet_frame(session, storage, parent=parent, key=key)
        if decisions and roof_areas(document.roof)
        else None
    )
    return await stored_roof_sheet(
        session,
        key=key,
        document=document,
        walls_sha256=walls_sha256,
        frame=frame,
        templates=templates,
        decisions=decisions,
    )


async def _covering(
    session: AsyncSession,
    *,
    key: RoofSheetKey,
    document: WallsDocument,
    frame: FinishFrame | None,
    area_id: str,
) -> tuple[WallsRoofArea, list[WallsRoofArea], FinishFrame, list[CadRoofDecision]]:
    """Участок текущего прогона и решения, которые его накрывают; кровля заблокирована."""
    areas = roof_areas(document.roof)
    area = next((item for item in areas if item.id == area_id), None)
    if area is None:
        raise not_found("Участок кровли")
    if frame is None:
        raise DomainError(ErrorCode.CAD_CALIBRATION_REQUIRED, MESSAGE_NO_FRAME)
    await cad_roof_templates.lock_roof(session, key.project_id)
    match = match_decisions(areas, frame, await load_decisions(session, key))
    return area, areas, frame, match.by_area.get(area.id, [])


async def put_decision(
    session: AsyncSession,
    *,
    key: RoofSheetKey,
    document: WallsDocument,
    frame: FinishFrame | None,
    area_id: str,
    body: CadRoofDecisionWrite,
    user_id: uuid.UUID | None,
) -> None:
    """Решение участка заменяет все прежние, накрывавшие его (так снимается и конфликт)."""
    area, areas, shown, previous = await _covering(
        session, key=key, document=document, frame=frame, area_id=area_id
    )
    # Шаблон проверяется под блокировкой: иначе его успеют удалить до записи решения.
    if body.template_id is not None and (
        await cad_roof_templates.get_template(
            session, project_id=key.project_id, template_id=body.template_id
        )
        is None
    ):
        raise not_found("Состав кровли")
    inner = representative_point(area.shell, area.holes)
    if inner is None or area.area_mm2 <= 0 or area_at(areas, inner) is not area:
        raise DomainError(ErrorCode.VALIDATION_FAILED, "Контур участка непригоден для решения")
    point = mm_to_norm(inner, shown)
    if not (0.0 <= point.x <= 1.0 and 0.0 <= point.y <= 1.0):
        raise DomainError(ErrorCode.VALIDATION_FAILED, "Участок вне страницы листа")
    low_thickness = body.low_thickness_mm
    if (
        "low_thickness_mm" not in body.model_fields_set
        and body.decision == "accepted"
        and len(previous) == 1
        and not is_outdated(previous[0], area)
    ):
        # Клиент о толщине не сказал: у действующего решения она остаётся.
        low_thickness = previous[0].low_thickness_mm
    for row in previous:
        await session.delete(row)
    session.add(
        CadRoofDecision(
            project_id=key.project_id,
            revision_id=key.revision_id,
            page_index=key.page_index,
            view=key.view,
            x_norm=point.x,
            y_norm=point.y,
            decision=body.decision,
            area_mm2=area.area_mm2,
            source=area.source,
            area_kind=area.kind,
            template_id=body.template_id,
            low_thickness_mm=low_thickness,
            created_by=user_id,
        )
    )
    await session.flush()


async def delete_decision(
    session: AsyncSession,
    *,
    key: RoofSheetKey,
    document: WallsDocument,
    frame: FinishFrame | None,
    area_id: str,
) -> None:
    """Участок снова «не проверен»."""
    *_, previous = await _covering(
        session, key=key, document=document, frame=frame, area_id=area_id
    )
    for row in previous:
        await session.delete(row)
    await session.flush()


async def delete_lost_decisions(
    session: AsyncSession,
    *,
    key: RoofSheetKey,
    document: WallsDocument,
    frame: FinishFrame | None,
) -> None:
    """Удалить решения, не нашедшие участка текущего прогона.

    Кровля не посчитана или нет кадра - отказ: иначе «потерянными» оказались бы живые решения.
    """
    areas = roof_areas(document.roof)
    if document.roof is None or document.roof.status not in ("ok", "partial"):
        raise DomainError(ErrorCode.VALIDATION_FAILED, MESSAGE_LOST_UNKNOWN)
    if frame is None:
        raise DomainError(ErrorCode.CAD_CALIBRATION_REQUIRED, MESSAGE_LOST_NO_FRAME)
    await cad_roof_templates.lock_roof(session, key.project_id)
    for row in match_decisions(areas, frame, await load_decisions(session, key)).lost:
        await session.delete(row)
    await session.flush()
