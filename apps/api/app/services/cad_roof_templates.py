"""Шаблоны состава кровли проекта (ADR-0064): хранение и проверки.

Шаблон вводит человек. Доступ к проекту проверяет вызывающий; шаблон чужого проекта не находится.
Удаление шаблона, назначенного участкам, снимает состав у решений (внешний ключ SET NULL).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_roof import (
    CadRoofLayer,
    CadRoofTemplatePatch,
    CadRoofTemplateRead,
    CadRoofTemplateWrite,
)
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadRoofTemplate


def _dump_layers(layers: Sequence[CadRoofLayer]) -> list[dict[str, object]]:
    # Пустые поля не пишутся: состав без новых полей читает и прежняя версия портала (откат).
    return [layer.model_dump(mode="json", exclude_none=True) for layer in layers]


def template_read(row: CadRoofTemplate) -> CadRoofTemplateRead:
    return CadRoofTemplateRead.model_validate(
        {
            "id": row.id,
            "project_id": row.project_id,
            "name": row.name,
            "layers": row.layers,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
    )


async def list_templates(session: AsyncSession, *, project_id: uuid.UUID) -> list[CadRoofTemplate]:
    rows = await session.scalars(
        select(CadRoofTemplate)
        .where(CadRoofTemplate.project_id == project_id)
        .order_by(CadRoofTemplate.name, CadRoofTemplate.id)
    )
    return list(rows)


async def get_template(
    session: AsyncSession, *, project_id: uuid.UUID, template_id: uuid.UUID
) -> CadRoofTemplate | None:
    # Всегда из базы: под блокировкой кровли прочитанное раньше могло устареть.
    row = await session.get(CadRoofTemplate, template_id, populate_existing=True)
    if row is None or row.project_id != project_id:
        return None
    return row


async def lock_roof(session: AsyncSession, project_id: uuid.UUID) -> None:
    """Записи кровли проекта (составы и решения) идут по очереди до конца транзакции.

    Блокировка своя, не строка проекта: всё, что на проект ссылается, её не ждёт.
    """
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"cad_roof:{project_id}", 0)))
    )


async def _lock_and_reread(session: AsyncSession, row: CadRoofTemplate) -> CadRoofTemplate:
    """Пока ждали блокировку, состав могли изменить или удалить."""
    await lock_roof(session, row.project_id)
    found = await get_template(session, project_id=row.project_id, template_id=row.id)
    if found is None:
        raise not_found("Состав кровли")
    return found


async def _check_name(
    session: AsyncSession, *, project_id: uuid.UUID, name: str, exclude_id: uuid.UUID | None
) -> None:
    for other in await list_templates(session, project_id=project_id):
        if other.id != exclude_id and other.name == name:
            raise DomainError(ErrorCode.CAD_ROOF_TEMPLATE_NAME_TAKEN)


async def create_template(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    body: CadRoofTemplateWrite,
    user_id: uuid.UUID | None,
) -> CadRoofTemplate:
    await lock_roof(session, project_id)
    await _check_name(session, project_id=project_id, name=body.name, exclude_id=None)
    row = CadRoofTemplate(
        project_id=project_id,
        name=body.name,
        layers=_dump_layers(body.layers),
        created_by=user_id,
    )
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return row


async def update_template(
    session: AsyncSession, *, row: CadRoofTemplate, body: CadRoofTemplatePatch
) -> CadRoofTemplate:
    row = await _lock_and_reread(session, row)
    if body.name is not None:
        await _check_name(session, project_id=row.project_id, name=body.name, exclude_id=row.id)
        row.name = body.name
    if body.layers is not None:
        row.layers = _dump_layers(body.layers)
    await session.flush()
    await session.refresh(row)
    return row


async def delete_template(session: AsyncSession, *, row: CadRoofTemplate) -> None:
    await session.delete(await _lock_and_reread(session, row))
    await session.flush()
