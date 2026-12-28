"""Действия над замечанием CAD: ответить, назначить, «Исправлено», закрыть, открыть (ADR-0066).

Статус замечания живёт в `cad_remarks` (`open` / `resolved`), нить `(revision_id, remark_key)`
хранит исполнителя, отметку «Исправлено» и события. Изменяют замечание под блокировкой: сначала
строка `cad_remarks`, потом нить - один порядок у всех писателей, иначе взаимная блокировка.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_remark_threads import CadRemarkActionWrite, CadRemarkListItem
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadRemark, CadRemarkEvent, CadRemarkThread, Job
from app.services.cad_remark_list import (
    STATUS_OPEN,
    STATUS_RESOLVED,
    assignees,
    current_remarks,
    list_items,
)


@dataclass(frozen=True, slots=True)
class Actor:
    """Автор действия: только из сеанса."""

    id: uuid.UUID
    name: str


async def lock_status(
    session: AsyncSession,
    *,
    job: Job,
    attempt: int,
    page_index: int,
    view: int,
    remark_key: str,
) -> str | None:
    """Статус строки замечания под блокировкой до конца транзакции; нет строки - `None`."""
    found: str | None = await session.scalar(
        select(CadRemark.status)
        .where(
            CadRemark.job_id == job.id,
            CadRemark.attempt == attempt,
            CadRemark.page_index == page_index,
            CadRemark.view == view,
            CadRemark.remark_key == remark_key,
        )
        .with_for_update()
    )
    return found


async def _lock_thread(session: AsyncSession, row: CadRemark) -> CadRemarkThread:
    await session.execute(
        insert(CadRemarkThread)
        .values(
            id=uuid.uuid4(),
            workspace_id=row.workspace_id,
            project_id=row.project_id,
            revision_id=row.revision_id,
            remark_key=row.remark_key,
        )
        .on_conflict_do_nothing(constraint="uq_cad_remark_threads_revision_key")
    )
    found = await session.scalars(
        select(CadRemarkThread)
        .where(
            CadRemarkThread.revision_id == row.revision_id,
            CadRemarkThread.remark_key == row.remark_key,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return found.one()


def _add_event(
    session: AsyncSession, thread: CadRemarkThread, kind: str, text: str | None, actor: Actor
) -> None:
    session.add(
        CadRemarkEvent(
            thread_id=thread.id, kind=kind, text=text, author_id=actor.id, author_name=actor.name
        )
    )


def _clear_fixed(thread: CadRemarkThread) -> None:
    thread.fixed_at = None
    thread.fixed_by_name = None


async def record_status_change(session: AsyncSession, row: CadRemark, actor: Actor) -> None:
    """Статус сменили прежним `PUT`: событие и снятие отметки в той же транзакции.

    Строку замечания уже заблокировал вызывающий (`lock_status`).
    """
    thread = await _lock_thread(session, row)
    _clear_fixed(thread)
    kind = "closed" if row.status == STATUS_RESOLVED else "reopened"
    _add_event(session, thread, kind, None, actor)
    await session.flush()


def _refuse(detail: str) -> DomainError:
    return DomainError(ErrorCode.CAD_REMARK_TRANSITION_INVALID, detail)


def _set_status(row: CadRemark, status: str, actor: Actor) -> None:
    row.status = status
    row.updated_by = actor.id


async def apply_action(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    remark_key: str,
    body: CadRemarkActionWrite,
    actor: Actor,
) -> CadRemarkListItem:
    """Действие над действующей строкой замечания; фиксирует транзакцию вызывающий."""
    found = await current_remarks(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        revision_id=revision_id,
        remark_key=remark_key,
    )
    if not found:
        raise not_found("Замечание")
    # Один ключ ревизии - одна действующая строка.
    current = found[0]
    row = await session.scalar(
        select(CadRemark)
        .where(CadRemark.id == current.row.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise not_found("Замечание")
    # Нить читается после блокировки: повторный клик видит итог первого.
    thread = await _lock_thread(session, row)
    is_open = row.status == STATUS_OPEN
    text = body.text

    match body.action:
        case "comment":
            _add_event(session, thread, "comment", text, actor)
        case "assign":
            name: str | None = None
            if body.assignee_id is not None:
                allowed = await assignees(
                    session, workspace_id=workspace_id, user_id=body.assignee_id
                )
                if not allowed:
                    raise DomainError(ErrorCode.CAD_REMARK_ASSIGNEE_INVALID)
                name = allowed[0].name
            if thread.assignee_id != body.assignee_id:
                thread.assignee_id = body.assignee_id
                thread.assignee_name = name
                _add_event(session, thread, "assigned", name, actor)
        case "fixed":
            if not is_open:
                raise _refuse("Замечание закрыто: отмечать исправление нечему")
            if thread.fixed_at is not None:
                raise _refuse("Замечание уже отмечено исправленным")
            thread.fixed_at = func.now()
            thread.fixed_by_name = actor.name
            _add_event(session, thread, "fixed", text, actor)
        case "returned":
            if not is_open or thread.fixed_at is None:
                raise _refuse("Вернуть можно только замечание с отметкой «Исправлено»")
            _clear_fixed(thread)
            _add_event(session, thread, "returned", text, actor)
        case "close":
            if not is_open:
                raise _refuse("Замечание уже закрыто")
            _set_status(row, STATUS_RESOLVED, actor)
            _clear_fixed(thread)
            _add_event(session, thread, "closed", text, actor)
        case "reopen":
            if is_open:
                raise _refuse("Замечание уже открыто")
            if not current.shown:
                # Открытая строка прежнего прогона не видна в списке и не держит одобрение.
                raise _refuse(
                    "Замечание закрыто на прежнем расчёте листа: поставьте новое на текущем"
                )
            _set_status(row, STATUS_OPEN, actor)
            _clear_fixed(thread)
            _add_event(session, thread, "reopened", text, actor)

    await session.flush()
    fresh = await current_remarks(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        revision_id=revision_id,
        remark_key=remark_key,
    )
    items = await list_items(session, fresh)
    if not items:
        raise not_found("Замечание")
    return items[0]
