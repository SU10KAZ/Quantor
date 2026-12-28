"""Мокрые помещения вида листа с решениями человека: чтение (ADR-0072).

Помещения берутся из `walls.json` последнего удачного прогона; количества считаются при чтении.
Сборке ВОР и «Объёмов» нужна `load_wet_sheet`; запись решений - `cad_waterproofing_write`.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_waterproofing import (
    CadWaterproofingTemplateRead,
    CadWetSheetRead,
)
from app.models import CadWetRoomDecision, Job
from app.services import cad_finishes, cad_waterproofing_templates
from app.services import cad_waterproofing_rooms as rooms_service
from app.services import cad_waterproofing_views as views_service
from app.services.cad_finishes import FinishFrame
from app.services.cad_waterproofing_sheet import WetSheetKey, build_wet_sheet
from app.storage.base import ObjectStorage


async def _page_decisions(session: AsyncSession, key: WetSheetKey) -> list[CadWetRoomDecision]:
    """Решения всех видов страницы: двойной счёт между видами виден только вместе."""
    rows = await session.scalars(
        select(CadWetRoomDecision)
        .where(
            CadWetRoomDecision.project_id == key.project_id,
            CadWetRoomDecision.revision_id == key.revision_id,
            CadWetRoomDecision.page_index == key.page_index,
        )
        .order_by(CadWetRoomDecision.created_at, CadWetRoomDecision.id)
    )
    return list(rows)


async def load_decisions(session: AsyncSession, key: WetSheetKey) -> list[CadWetRoomDecision]:
    return [row for row in await _page_decisions(session, key) if row.view == key.view]


async def sheet_frame(
    session: AsyncSession, storage: ObjectStorage, *, parent: Job, key: WetSheetKey
) -> FinishFrame | None:
    """Подтверждённый кадр вида - тот же, по которому считается отделка.

    Читает хранилище: записи вызывают до блокировки.
    """
    return await cad_finishes._sheet_frame(
        session,
        storage,
        parent=parent,
        revision_id=key.revision_id,
        page_index=key.page_index,
        view=key.view,
    )


async def stored_wet_sheet(
    session: AsyncSession,
    *,
    parent: Job,
    key: WetSheetKey,
    document: WallsDocument,
    walls_sha256: str,
    frame: FinishFrame | None,
    templates: Sequence[CadWaterproofingTemplateRead] | None = None,
    page_decisions: Sequence[CadWetRoomDecision] | None = None,
) -> CadWetSheetRead:
    """Ведомость по уже прочитанным расчёту и кадру: только база, без хранилища."""
    if page_decisions is None:
        page_decisions = await _page_decisions(session, key)
    # Вида больше нет в итоге преобразования - его решения ни на что не влияют.
    views = views_service.page_views(parent, key.page_index)
    if templates is None:
        templates = await cad_waterproofing_templates.read_templates(
            session, project_id=key.project_id
        )
    return build_wet_sheet(
        key=key,
        rooms=document.rooms,
        frame=frame,
        decisions=[row for row in page_decisions if row.view == key.view],
        templates=templates,
        walls_sha256=walls_sha256,
        other_views=[
            row
            for row in page_decisions
            if row.view != key.view and row.view in views and row.source in ("engine", "manual")
        ],
        floor_plan=rooms_service.is_floor_plan(document),
    )


async def load_wet_sheet(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    parent: Job,
    key: WetSheetKey,
    document: WallsDocument,
    walls_sha256: str,
    templates: Sequence[CadWaterproofingTemplateRead] | None = None,
) -> CadWetSheetRead:
    """Ведомость для чтения; кадр берётся из хранилища, только когда есть что сопоставлять."""
    found = await _page_decisions(session, key)
    own = any(row.view == key.view for row in found)
    frame = await sheet_frame(session, storage, parent=parent, key=key) if own else None
    return await stored_wet_sheet(
        session,
        parent=parent,
        key=key,
        document=document,
        walls_sha256=walls_sha256,
        frame=frame,
        templates=templates,
        page_decisions=found,
    )
