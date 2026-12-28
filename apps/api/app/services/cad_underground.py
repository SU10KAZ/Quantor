"""Подземная гидроизоляция объекта: чтение введённого и сборка ведомости (ADR-0073).

Доступ к проекту проверяет вызывающий. Величины считают чистые модули `cad_underground_measure` и
`cad_underground_sheet`; здесь - только база. Запись - `cad_underground_write`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_underground import (
    CadUndergroundRead,
    CadUndergroundSettings,
    PartDecision,
)
from app.contracts.cad_underground_params import PartParams
from app.contracts.cad_waterproofing import CadWaterproofingTemplateRead
from app.models import (
    CadRoofDecision,
    CadRoofTemplate,
    CadUndergroundObject,
    CadUndergroundPart,
    Document,
    DocumentRevision,
    ScaleCalibration,
    Sheet,
)
from app.services import cad_waterproofing_templates, cad_zones
from app.services.cad_underground_measure import SheetKey, UndergroundPart
from app.services.cad_underground_rows import UndergroundRow, underground_rows
from app.services.cad_underground_sheet import build_underground
from app.services.cad_zones import PageScale

_PARAMS: TypeAdapter[PartParams] = TypeAdapter(PartParams)
_DECISION: TypeAdapter[PartDecision | None] = TypeAdapter(PartDecision | None)


@dataclass(frozen=True, slots=True)
class UndergroundLoad:
    """Ведомость объекта и строки для сборки; нет ни одной части - строк нет."""

    ledger: CadUndergroundRead
    rows: list[UndergroundRow]


@dataclass(frozen=True, slots=True)
class UndergroundState:
    """Введённое и масштабы: по отпечатку этого человек пишет, из этого же считается ведомость."""

    settings: CadUndergroundSettings
    parts: list[UndergroundPart]
    scales: dict[SheetKey, PageScale]
    # Действующие калибровки всех листов проекта: новая часть может лечь на любой.
    calibrations: dict[SheetKey, uuid.UUID]
    sha256: str


def part_of(row: CadUndergroundPart) -> UndergroundPart:
    sheet: SheetKey | None = None
    if row.revision_id is not None and row.page_index is not None:
        sheet = (row.revision_id, row.page_index)
    return UndergroundPart(
        id=row.id,
        name=row.name,
        source_note=row.source_note,
        assumption=row.assumption,
        decision=_DECISION.validate_python(row.decision),
        template_id=row.template_id,
        sheet=sheet,
        points=tuple((float(x), float(y)) for x, y in row.points),
        params=_PARAMS.validate_python(row.params),
        calibration_id=row.calibration_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def load_part_rows(session: AsyncSession, project_id: uuid.UUID) -> list[CadUndergroundPart]:
    # Всегда из базы: под блокировкой прочитанное раньше могло устареть.
    rows = await session.scalars(
        select(CadUndergroundPart)
        .where(CadUndergroundPart.project_id == project_id)
        .order_by(CadUndergroundPart.created_at, CadUndergroundPart.id)
        .execution_options(populate_existing=True)
    )
    return list(rows)


async def load_settings(session: AsyncSession, project_id: uuid.UUID) -> CadUndergroundSettings:
    row = await session.get(CadUndergroundObject, project_id, populate_existing=True)
    if row is None:
        return CadUndergroundSettings()
    return CadUndergroundSettings.model_validate(
        {
            "zero_abs_mm": row.zero_abs_mm,
            "raise_mm": row.raise_mm,
            "slab_top_mm": row.slab_top_mm,
            "joints": row.joints,
        }
    )


async def load_scales(session: AsyncSession, sheets: set[SheetKey]) -> dict[SheetKey, PageScale]:
    """Геометрия и действующая калибровка листов - те же, что у зон."""
    result: dict[SheetKey, PageScale] = {}
    for revision_id in {sheet[0] for sheet in sheets}:
        pages = {page for revision, page in sheets if revision == revision_id}
        found = await cad_zones.page_scales(session, revision_id=revision_id, page_indexes=pages)
        result |= {(revision_id, page): scale for page, scale in found.items()}
    return result


async def _calibrations(session: AsyncSession, project_id: uuid.UUID) -> dict[SheetKey, uuid.UUID]:
    rows = await session.execute(
        select(Sheet.revision_id, Sheet.page_index, ScaleCalibration.id)
        .join(ScaleCalibration, ScaleCalibration.sheet_id == Sheet.id)
        .join(DocumentRevision, Sheet.revision_id == DocumentRevision.id)
        .join(Document, DocumentRevision.document_id == Document.id)
        .where(Document.project_id == project_id, ScaleCalibration.is_default.is_(True))
    )
    return {(revision_id, page): calibration for revision_id, page, calibration in rows}


async def _roof_upstands(session: AsyncSession, project_id: uuid.UUID) -> list[str]:
    """Составы принятых участков кровли, у которых задан завод на стены."""
    accepted = select(CadRoofDecision.template_id).where(
        CadRoofDecision.project_id == project_id, CadRoofDecision.decision == "accepted"
    )
    templates = await session.scalars(
        select(CadRoofTemplate)
        .where(CadRoofTemplate.project_id == project_id, CadRoofTemplate.id.in_(accepted))
        .order_by(CadRoofTemplate.name)
    )
    return [
        template.name
        for template in templates
        if any(layer.get("upstand_mm") for layer in template.layers)
    ]


def fingerprint(
    settings: CadUndergroundSettings,
    parts: Sequence[UndergroundPart],
    scales: Mapping[SheetKey, PageScale],
    calibrations: Mapping[SheetKey, uuid.UUID],
) -> str:
    """Отпечаток всего, от чего зависят величины: чужая правка меняет его, и запись получит 409."""
    state = {
        "settings": settings.model_dump(mode="json"),
        "parts": [
            [
                str(part.id),
                part.name,
                part.source_note,
                part.assumption,
                part.decision,
                str(part.template_id),
                None if part.sheet is None else [str(part.sheet[0]), part.sheet[1]],
                part.points,
                part.params.model_dump(mode="json"),
                str(part.calibration_id),
            ]
            for part in parts
        ],
        "sheets": sorted(
            [
                str(sheet[0]),
                sheet[1],
                "" if scale.geometry is None else scale.geometry.geometry_fingerprint,
                "" if scale.calibration is None else str(scale.calibration.id),
            ]
            for sheet, scale in scales.items()
        ),
        "calibrations": sorted(
            [str(sheet[0]), sheet[1], str(calibration)]
            for sheet, calibration in calibrations.items()
        ),
    }
    return hashlib.sha256(json.dumps(state, ensure_ascii=False).encode()).hexdigest()


async def load_state(session: AsyncSession, project_id: uuid.UUID) -> UndergroundState:
    settings = await load_settings(session, project_id)
    parts = [part_of(row) for row in await load_part_rows(session, project_id)]
    sheets = {part.sheet for part in parts if part.sheet is not None}
    for joint in settings.joints:
        sheets |= {(side.revision_id, side.page_index) for side in (joint.first, joint.second)}
    scales = await load_scales(session, sheets)
    calibrations = await _calibrations(session, project_id)
    sha256 = fingerprint(settings, parts, scales, calibrations)
    return UndergroundState(settings, parts, scales, calibrations, sha256)


async def load_ledger(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    templates: Sequence[CadWaterproofingTemplateRead] | None = None,
) -> CadUndergroundRead:
    state = await load_state(session, project_id)
    if templates is None:
        templates = await cad_waterproofing_templates.read_templates(session, project_id=project_id)
    has_yards = any(part.kind == "yard_wall" for part in state.parts)
    # Счёт на сотнях частей занимает процессор заметное время: цикл событий он держать не должен.
    return await asyncio.to_thread(
        build_underground,
        project_id=project_id,
        settings=state.settings,
        parts=state.parts,
        scales=state.scales,
        templates={template.id: template for template in templates},
        roof_upstands=await _roof_upstands(session, project_id) if has_yards else [],
        sha256=state.sha256,
    )


async def load_underground(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    templates: Sequence[CadWaterproofingTemplateRead] | None = None,
) -> UndergroundLoad:
    """Ведомость объекта с готовыми строками - вход сборки объёмов и ВОР."""
    if templates is None:
        templates = await cad_waterproofing_templates.read_templates(session, project_id=project_id)
    ledger = await load_ledger(session, project_id=project_id, templates=templates)
    return UndergroundLoad(ledger, underground_rows(ledger, templates))
