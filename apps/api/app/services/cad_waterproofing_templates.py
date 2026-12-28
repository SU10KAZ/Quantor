"""Составы гидроизоляции проекта (ADR-0072): хранение и проверки.

Состав вводит человек, готовых значений нет. Доступ к проекту проверяет вызывающий; состав чужого
проекта не находится. Удаление состава снимает его у решений (внешний ключ SET NULL).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_waterproofing import (
    CadWaterproofingTemplatePatch,
    CadWaterproofingTemplateRead,
    CadWaterproofingTemplateWrite,
)
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadWaterproofingTemplate


def template_read(row: CadWaterproofingTemplate) -> CadWaterproofingTemplateRead:
    return CadWaterproofingTemplateRead.model_validate(row, from_attributes=True)


async def list_templates(
    session: AsyncSession, *, project_id: uuid.UUID
) -> list[CadWaterproofingTemplate]:
    # Всегда из базы: под блокировкой прочитанное раньше могло устареть.
    rows = await session.scalars(
        select(CadWaterproofingTemplate)
        .where(CadWaterproofingTemplate.project_id == project_id)
        .order_by(CadWaterproofingTemplate.name, CadWaterproofingTemplate.id)
        .execution_options(populate_existing=True)
    )
    return list(rows)


async def read_templates(
    session: AsyncSession, *, project_id: uuid.UUID
) -> list[CadWaterproofingTemplateRead]:
    return [template_read(row) for row in await list_templates(session, project_id=project_id)]


async def get_template(
    session: AsyncSession, *, project_id: uuid.UUID, template_id: uuid.UUID
) -> CadWaterproofingTemplate | None:
    row = await session.get(CadWaterproofingTemplate, template_id, populate_existing=True)
    if row is None or row.project_id != project_id:
        return None
    return row


async def lock_waterproofing(session: AsyncSession, project_id: uuid.UUID) -> None:
    """Записи гидроизоляции проекта (составы и решения) идут по очереди до конца транзакции.

    Блокировка своя, не строка проекта: всё, что на проект ссылается, её не ждёт.
    """
    await session.execute(
        select(
            func.pg_advisory_xact_lock(func.hashtextextended(f"cad_waterproofing:{project_id}", 0))
        )
    )


async def _lock_and_reread(
    session: AsyncSession, row: CadWaterproofingTemplate
) -> CadWaterproofingTemplate:
    """Пока ждали блокировку, состав могли изменить или удалить."""
    template_id, project_id = row.id, row.project_id
    await lock_waterproofing(session, project_id)
    found = await get_template(session, project_id=project_id, template_id=template_id)
    if found is None:
        raise not_found("Состав гидроизоляции")
    return found


def _check_name(
    rows: Sequence[CadWaterproofingTemplate], name: str, *, exclude_id: uuid.UUID | None
) -> None:
    if any(other.id != exclude_id and other.name == name for other in rows):
        raise DomainError(ErrorCode.CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN)


async def create_template(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    body: CadWaterproofingTemplateWrite,
    user_id: uuid.UUID | None,
) -> CadWaterproofingTemplate:
    await lock_waterproofing(session, project_id)
    _check_name(await list_templates(session, project_id=project_id), body.name, exclude_id=None)
    row = CadWaterproofingTemplate(project_id=project_id, created_by=user_id, **body.model_dump())
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return row


async def update_template(
    session: AsyncSession, *, row: CadWaterproofingTemplate, body: CadWaterproofingTemplatePatch
) -> CadWaterproofingTemplate:
    row = await _lock_and_reread(session, row)
    stored = template_read(row).model_dump(include=set(CadWaterproofingTemplateWrite.model_fields))
    try:
        # Связи полей проверяются на составе целиком, а не на одной правке.
        merged = CadWaterproofingTemplateWrite.model_validate(
            stored | body.model_dump(exclude_unset=True)
        )
    except ValidationError as error:
        message = str(error.errors()[0]["msg"]).removeprefix("Value error, ")
        raise DomainError(ErrorCode.VALIDATION_FAILED, message) from error
    _check_name(
        await list_templates(session, project_id=row.project_id), merged.name, exclude_id=row.id
    )
    for field in body.model_fields_set:
        setattr(row, field, getattr(merged, field))
    await session.flush()
    await session.refresh(row)
    return row


async def delete_template(session: AsyncSession, *, row: CadWaterproofingTemplate) -> None:
    await session.delete(await _lock_and_reread(session, row))
    await session.flush()
