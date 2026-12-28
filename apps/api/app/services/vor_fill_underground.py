"""Подземная гидроизоляция в сборке проекта: объекты «Объёмов» и ВОР, неполнота (ADR-0073).

Части и величины собирает ведомость объекта (`cad_underground`), строки по виду, составу и основанию
- `cad_underground_rows`; здесь к ним добавляются листы, причины неполноты и отбор «вне расчёта».
Подземная часть одна на объект: этажность листа и число слоёв площадь не умножают. Непринятое в
количества не входит, о нём говорит только признак «неполно» с причиной.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_underground import (
    CadUndergroundRead,
    CadUndergroundSheetRef,
    CadUndergroundWarningRead,
    UndergroundWarningCode,
)
from app.contracts.cad_waterproofing import CadWaterproofingTemplateRead
from app.contracts.vor_fill import (
    VorKindUnavailableRead,
    VorObjectRead,
    VorObjectSourceRead,
    VorQuantityRead,
)
from app.models import Document, DocumentRevision
from app.services import cad_underground, vor_fill
from app.services.cad_underground_rows import BASIS_TITLES, UndergroundRow, underground_rows
from app.services.cad_underground_sheet import build_underground

# Порядок - порядок предупреждений проекта.
WARNING_TEXTS: Final[Mapping[UndergroundWarningCode, str]] = {
    "unreviewed": "части не проверены и в объёмы не входят",
    "part_undefined": "площадь частей не определена",
    "no_template": "части приняты без состава и в строки не входят",
    "slab_missing": "плита не обведена",
    "walls_gap": "вдоль контура плиты не проведены стены",
    "edges_gap": "вдоль контура плиты не проведены края",
    "absent_conflict": "одно место плиты отмечено и стеной или краем, и «по проекту нет»",
    "sheets_not_joined": "не указано, как стыкуются листы с частями одного вида",
    "joint_broken": "стык листов не сходится",
    "joint_short": "точки стыка листов стоят слишком близко, вдали от них листы расходятся",
    "joint_turned": "листы по точкам стыка развёрнуты, порядок точек похож на обратный",
    "joint_cut_lost": "отрезанное стыком на соседнем листе не продолжено",
    "sheets_not_linked": "листы плиты и стен не связаны, пропуски и наложения стен не проверены",
    "parts_overlap": "одно место занято двумя частями",
    "slabs_overlap_slightly": "плиты двух листов немного накладываются, наложение не вычтено",
    "yard_wall_overlaps_wall": "стены дворов перекрываются со стенами в грунте",
    "roof_upstand": "у стен дворов может повторяться завод кровельного ковра",
    "slope_overlaps_kept": "наложения соседних скосов плиты не вычтены",
    "parts_absent": "стен или краёв здесь по проекту нет, так отметил человек",
}


@dataclass(frozen=True, slots=True)
class UndergroundObjects:
    """Подземная часть объекта: части есть, хотя бы и непринятые."""

    rows: list[UndergroundRow]
    warnings: list[CadUndergroundWarningRead]
    incomplete: bool
    labels: Mapping[tuple[uuid.UUID, int], str]
    # Принятые части на листах документов, убранных из расчёта: лист - число частей.
    left_out: Mapping[str, int]


async def _documents(
    session: AsyncSession, revisions: Collection[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, bool]]:
    """Документ ревизии: название и убран ли он из расчёта."""
    rows = await session.execute(
        select(DocumentRevision.id, Document.display_name, Document.include_in_calc_override)
        .join(Document, Document.id == DocumentRevision.document_id)
        .where(DocumentRevision.id.in_(revisions))
    )
    return {revision_id: (name, override is False) for revision_id, name, override in rows}


async def _without(
    session: AsyncSession,
    ledger: CadUndergroundRead,
    *,
    revisions: Collection[uuid.UUID],
    templates: Sequence[CadWaterproofingTemplateRead],
) -> CadUndergroundRead:
    """Ведомость без листов документов вне расчёта - заново, а не отбором из готовой.

    Без убранного листа контур плиты остаётся без его стен и краёв, а стык с ним больше не режет.
    """
    state = await cad_underground.load_state(session, ledger.project_id)
    joints = [
        joint
        for joint in state.settings.joints
        if not {joint.first.revision_id, joint.second.revision_id} & set(revisions)
    ]
    return await asyncio.to_thread(
        build_underground,
        project_id=ledger.project_id,
        settings=state.settings.model_copy(update={"joints": joints}),
        parts=[
            part for part in state.parts if part.sheet is None or part.sheet[0] not in revisions
        ],
        scales={sheet: scale for sheet, scale in state.scales.items() if sheet[0] not in revisions},
        templates={template.id: template for template in templates},
        roof_upstands=[
            name
            for warning in ledger.warnings
            if warning.code == "roof_upstand"
            for name in warning.names
        ],
    )


async def load(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    templates: Sequence[CadWaterproofingTemplateRead],
) -> UndergroundObjects | None:
    """Подземная часть проекта; ни одной части в расчёте - `None`, и сборка о ней молчит.

    Раздел документа не важен, в отличие от планов этажей: место каждой части указал человек.
    """
    found = await cad_underground.load_underground(
        session, project_id=project_id, templates=templates
    )
    ledger = found.ledger
    if not ledger.parts:
        return None
    revisions = {part.sheet.revision_id for part in ledger.parts if part.sheet is not None}
    for joint in ledger.settings.joints:
        revisions |= {joint.first.revision_id, joint.second.revision_id}
    documents = await _documents(session, revisions)
    labels = {
        (part.sheet.revision_id, part.sheet.page_index): (
            f"{documents[part.sheet.revision_id][0]} · лист {part.sheet.page_index + 1}"
        )
        for part in ledger.parts
        if part.sheet is not None
    }
    excluded = {revision_id for revision_id, (_, out) in documents.items() if out}
    if not excluded:
        return UndergroundObjects(found.rows, ledger.warnings, ledger.incomplete, labels, {})
    left_out = Counter(
        labels[(part.sheet.revision_id, part.sheet.page_index)]
        for part in ledger.parts
        if part.sheet is not None and part.sheet.revision_id in excluded and part.counted
    )
    kept = await _without(session, ledger, revisions=excluded, templates=templates)
    if not kept.parts and not left_out:
        return None
    return UndergroundObjects(
        underground_rows(kept, templates), kept.warnings, kept.incomplete, labels, left_out
    )


def _source(
    sheet: CadUndergroundSheetRef, labels: Mapping[tuple[uuid.UUID, int], str]
) -> VorObjectSourceRead:
    """Часть проведена на листе документа: задания CAD и вида у неё нет."""
    return VorObjectSourceRead(
        label=labels[(sheet.revision_id, sheet.page_index)],
        revision_id=sheet.revision_id,
        job_id=None,
        page_index=sheet.page_index,
        view=None,
        note=None,
    )


def build_underground_objects(underground: UndergroundObjects | None) -> list[VorObjectRead]:
    if underground is None:
        return []
    return [
        VorObjectRead(
            group_key=row.group_key,
            kind="underground",
            title=row.title,
            quantities=[VorQuantityRead(unit="m2", value=round(row.area_m2, 4))],
            incomplete=underground.incomplete,
            sources=[_source(sheet, underground.labels) for sheet in row.sheets],
            # Основание с площадью: в позиции ВОР с двумя связями видно, сколько в ней допущения.
            note=f"{BASIS_TITLES[row.basis]}: {vor_fill._m2(row.area_m2)} м², {row.note}",
        )
        for row in underground.rows
    ]


def by_sheet(
    underground: UndergroundObjects | None,
) -> dict[tuple[uuid.UUID, int], dict[str, VorObjectRead]]:
    """Те же строки по одному листу: вклад каждого листа."""
    found: dict[tuple[uuid.UUID, int], dict[str, VorObjectRead]] = {}
    if underground is None:
        return found
    for row, obj in zip(underground.rows, build_underground_objects(underground), strict=True):
        for sheet, area in zip(row.sheets, row.sheet_areas_m2, strict=True):
            page = (sheet.revision_id, sheet.page_index)
            found.setdefault(page, {})[obj.group_key] = obj.model_copy(
                update={
                    "quantities": [VorQuantityRead(unit="m2", value=round(area, 4))],
                    # Неполна вся ведомость объекта, а не этот лист.
                    "incomplete": False,
                }
            )
    return found


def underground_unavailable(
    underground: UndergroundObjects | None,
) -> list[VorKindUnavailableRead]:
    """Почему строк нет, хотя части есть; подземную часть не начинали - пусто."""
    if underground is None or underground.rows:
        return []
    reason = (
        "части подземной гидроизоляции не приняты, не определены или без состава"
        if underground.warnings or not underground.left_out
        else "части подземной гидроизоляции - на листах документов вне расчёта"
    )
    return [VorKindUnavailableRead(kind="underground", reason=reason)]


def underground_warnings(underground: UndergroundObjects | None) -> list[str]:
    """Что не вошло или требует проверки. Площадь непринятого не называется."""
    if underground is None:
        return []
    by_code = {warning.code: warning for warning in underground.warnings}
    result: list[str] = []
    for code, text in WARNING_TEXTS.items():
        warning = by_code.get(code)
        if warning is None:
            continue
        details = [f"частей: {len(warning.part_ids)}"] if warning.part_ids else []
        if warning.value_m is not None:
            details.append(f"{vor_fill._m2(warning.value_m)} м")
        if warning.names:
            details.append("составы: " + ", ".join(warning.names))
        suffix = f" ({'; '.join(details)})" if details else ""
        result.append(f"Подземная гидроизоляция: {text}{suffix}.")
    return result


def skipped_sheets(underground: UndergroundObjects | None) -> list[str]:
    """Принятое на листах вне расчёта не теряется молча."""
    if underground is None:
        return []
    return [
        f"{label}: документ убран из расчёта, принятые части подземной гидроизоляции "
        f"в объёмы не вошли: {count}"
        for label, count in underground.left_out.items()
    ]
