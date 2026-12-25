"""Ведомость кровли вида листа и решения человека по участкам (ADR-0064).

Участки берутся из `walls.json` последнего удачного прогона; количества считаются при чтении и не
хранятся. Решение хранит точку внутри участка: после нового прогона оно находит участок, который
накрывает точку. Не нашло или на участок пришлось два решения - предупреждение, участок с двумя
решениями не считается принятым. Площадь или источник контура участка изменились после решения -
решение не действует: участок снова «не проверен». Модель нигде не участвует.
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
    CadRoofSheetRead,
    CadRoofTemplateRead,
    CadRoofWarningRead,
    RoofDecision,
    RoofWarningCode,
    WallsRoof,
    WallsRoofArea,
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
    """Участки есть только у посчитанной кровли."""
    return list(roof.areas) if roof is not None and roof.status in ("ok", "partial") else []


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
    return row.source != area.source or drift > DECISION_AREA_TOLERANCE * row.area_mm2


# --------------------------------------------------------------------------- ведомость


def layer_quantities(area_m2: float, layer: CadRoofLayer) -> CadRoofLayerRead:
    """Площадь x число слоёв; объём - ещё и x толщина, по уклону или без толщины не определён."""
    volume = (
        None
        if layer.by_slope or layer.thickness_mm is None
        else area_m2 * layer.thickness_mm / MM_PER_M * layer.coats
    )
    return CadRoofLayerRead(
        work=layer.work,
        material=layer.material,
        thickness_mm=layer.thickness_mm,
        coats=layer.coats,
        by_slope=layer.by_slope,
        area_m2=area_m2 * layer.coats,
        volume_m3=volume,
    )


def _area_read(
    area: WallsRoofArea,
    rows: Sequence[CadRoofDecision],
    templates: dict[uuid.UUID, CadRoofTemplateRead],
) -> CadRoofAreaRead:
    area_m2 = area.area_mm2 / MM2_PER_M2
    decision: RoofDecision | None = None
    template: CadRoofTemplateRead | None = None
    outdated: CadRoofDecision | None = None
    if len(rows) == 1:
        if is_outdated(rows[0], area):
            outdated = rows[0]
        else:
            decision = "excluded" if rows[0].decision == "excluded" else "accepted"
            if decision == "accepted" and rows[0].template_id is not None:
                template = templates.get(rows[0].template_id)
    return CadRoofAreaRead(
        id=area.id,
        area_m2=area_m2,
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
        layers=[]
        if template is None
        else [layer_quantities(area_m2, layer) for layer in template.layers],
        outdated_m2=None if outdated is None else outdated.area_mm2 / MM2_PER_M2,
        previous_template_id=None if outdated is None else outdated.template_id,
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

    def total(selected: Sequence[CadRoofAreaRead]) -> float | None:
        return sum((row.area_m2 for row in selected), 0.0) if computed else None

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
    if rows:
        if view_kind == "roof_exit":
            warn("roof_exit_sheet")
        warn("parapets_not_included")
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
        unreviewed_m2=total([row for row in rows if row.decision is None]),
        excluded_m2=total([row for row in rows if row.decision == "excluded"]),
        no_template_m2=total(no_template),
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
            template_id=body.template_id,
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
    """Удалить решения, не нашедшие участка текущего прогона. Без участков или кадра - отказ:
    иначе «потерянными» оказались бы живые решения."""
    if document.roof is None or document.roof.status not in ("ok", "partial"):
        raise DomainError(ErrorCode.VALIDATION_FAILED, MESSAGE_LOST_UNKNOWN)
    if frame is None:
        raise DomainError(ErrorCode.CAD_CALIBRATION_REQUIRED, MESSAGE_LOST_NO_FRAME)
    areas = roof_areas(document.roof)
    await cad_roof_templates.lock_roof(session, key.project_id)
    for row in match_decisions(areas, frame, await load_decisions(session, key)).lost:
        await session.delete(row)
    await session.flush()
