"""Замечания CAD проекта на чтение: действующие строки, список, история, исполнители (ADR-0066).

Действующая строка замечания - строка показываемого сейчас прогона листа (правило
`cad_pipeline.shown_runs`); нет её - самая новая по прогонам, и только закрытая: открытая
строка старого прогона означает, что на новом замечание удалено или не перенесено.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.permissions import Permission, permissions_for
from app.contracts.cad_remark_threads import (
    CadRemarkAssigneeRead,
    CadRemarkCounts,
    CadRemarkEventRead,
    CadRemarkListItem,
    CadRemarkListRead,
)
from app.domain import WORKSPACE_ROLES, ApprovalStatus, JobStatus, JobType
from app.errors import not_found
from app.models import (
    CadRemark,
    CadRemarkEvent,
    CadRemarkThread,
    Document,
    DocumentRevision,
    Job,
    UserIdentity,
    WorkspaceMembership,
)
from app.services import cad as cad_service
from app.services import cad_pipeline, cad_remarks

NO_NAME: Final = "Без имени"


MAX_NAME_LENGTH: Final = 200


STATUS_OPEN: Final = "open"


STATUS_RESOLVED: Final = "resolved"


# (revision_id, remark_key)
_Key = tuple[uuid.UUID, str]


def person_name(display_name: str | None) -> str:
    """Имя для показа; e-mail вместо пустого имени не подставляется."""
    return (display_name or "").strip()[:MAX_NAME_LENGTH] or NO_NAME


@dataclass(frozen=True, slots=True)
class CurrentRemark:
    row: CadRemark
    job: Job
    # Строка показываемого прогона; иначе это закрытое замечание прежнего.
    shown: bool


def _route_attempt(job: Job) -> int:
    """Попытка трасс, замечания которой действуют.

    Есть итог - его попытка, как в конвейере. Пока идёт пересчёт (или он отказал), итога нет, а
    открытые замечания уже скопированы в новую попытку: у задания в очереди это `attempt + 1`.
    """
    attempt = cad_service.current_result(job).get("attempt")
    if type(attempt) is int:
        return attempt
    return job.attempt + 1 if job.status is JobStatus.QUEUED else job.attempt


def current_rows(rows: Sequence[CadRemark], jobs: Sequence[Job]) -> list[CurrentRemark]:
    """Действующие строки замечаний ОДНОЙ ревизии по её строкам и заданиям (без запросов)."""
    runs = cad_pipeline.shown_runs(jobs)
    by_id = {job.id: job for job in jobs}

    def is_shown(row: CadRemark) -> bool:
        convert = runs.converts.get(row.page_index)
        if convert is None:
            return False
        if row.job_id == convert.id:
            return row.attempt == cad_pipeline.shown_attempt(convert)
        route = runs.children.get(row.page_index, {}).get(JobType.CAD_MEP_ROUTE, {}).get(row.view)
        return route is not None and row.job_id == route.id and row.attempt == _route_attempt(route)

    def order(row: CadRemark) -> tuple[datetime, int, datetime]:
        # Порядок прогонов, а не замечаний: перенос сохраняет `created_at`, а правка старой
        # строки освежает `updated_at`.
        return by_id[row.job_id].created_at, row.attempt, row.updated_at

    by_key: dict[str, list[CadRemark]] = defaultdict(list)
    for row in rows:
        if row.job_id in by_id:
            by_key[row.remark_key].append(row)

    found: list[CurrentRemark] = []
    for candidates in by_key.values():
        shown = [row for row in candidates if is_shown(row)]
        row = max(shown or candidates, key=order)
        # Сначала последняя строка ключа, потом проверка статуса: иначе из-под удалённого
        # открытого всплыло бы старое закрытое.
        if shown or row.status == STATUS_RESOLVED:
            found.append(CurrentRemark(row, by_id[row.job_id], bool(shown)))
    return found


async def current_remarks(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID | None = None,
    remark_key: str | None = None,
) -> list[CurrentRemark]:
    """Действующие строки проекта или одного замечания: два запроса при любом их числе."""
    query = select(CadRemark).where(
        CadRemark.workspace_id == workspace_id, CadRemark.project_id == project_id
    )
    if revision_id is not None:
        query = query.where(CadRemark.revision_id == revision_id)
    if remark_key is not None:
        query = query.where(CadRemark.remark_key == remark_key)
    rows_by_revision: dict[uuid.UUID, list[CadRemark]] = defaultdict(list)
    for row in await session.scalars(query.execution_options(populate_existing=True)):
        rows_by_revision[row.revision_id].append(row)
    if not rows_by_revision:
        return []
    jobs = await cad_pipeline.load_jobs(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        revision_ids=list(rows_by_revision),
    )
    return [
        item
        for revision, rows in rows_by_revision.items()
        for item in current_rows(rows, jobs.get(str(revision), []))
    ]


async def list_items(
    session: AsyncSession, current: Sequence[CurrentRemark]
) -> list[CadRemarkListItem]:
    """Строки списка: число запросов не зависит от числа замечаний, листов и документов."""
    if not current:
        return []
    revision_ids = list(dict.fromkeys(item.row.revision_id for item in current))

    documents: dict[uuid.UUID, str] = dict(
        (
            await session.execute(
                select(DocumentRevision.id, Document.display_name)
                .join(Document, Document.id == DocumentRevision.document_id)
                .where(DocumentRevision.id.in_(revision_ids))
            )
        )
        .tuples()
        .all()
    )
    sheets = await cad_pipeline.load_sheets(session, revision_ids=revision_ids)
    titles = {
        revision_id: cad_pipeline.sheet_titles_by_page(
            sheets.rows.get(revision_id, []),
            sheets.stamp_titles,
            sheets.passports.get(revision_id, {}),
        )
        for revision_id in revision_ids
    }

    threads: dict[_Key, CadRemarkThread] = {
        (thread.revision_id, thread.remark_key): thread
        for thread in await session.scalars(
            select(CadRemarkThread)
            .where(CadRemarkThread.revision_id.in_(revision_ids))
            .execution_options(populate_existing=True)
        )
    }
    stats: dict[uuid.UUID, tuple[int, datetime]] = {}
    if threads:
        rows = await session.execute(
            select(
                CadRemarkEvent.thread_id,
                func.count().filter(CadRemarkEvent.kind == "comment"),
                func.max(CadRemarkEvent.created_at),
            )
            .where(CadRemarkEvent.thread_id.in_([thread.id for thread in threads.values()]))
            .group_by(CadRemarkEvent.thread_id)
        )
        stats = {thread_id: (count, last) for thread_id, count, last in rows.tuples()}

    items: list[CadRemarkListItem] = []
    for entry in current:
        row = entry.row
        thread = threads.get((row.revision_id, row.remark_key))
        count, last = stats.get(thread.id, (0, None)) if thread else (0, None)
        # Отметка действует только у открытого: статус могли сменить мимо нити (импорт, CLI).
        fixed = thread is not None and row.status == STATUS_OPEN and thread.fixed_at is not None
        items.append(
            CadRemarkListItem.model_validate(
                {
                    "revision_id": row.revision_id,
                    "document": documents.get(row.revision_id, ""),
                    "page_index": row.page_index,
                    "view": row.view,
                    "job_id": row.job_id,
                    "attempt": row.attempt,
                    "sheet_label": titles[row.revision_id].get(row.page_index)
                    or f"Стр. {row.page_index + 1}",
                    "remark_key": row.remark_key,
                    "type": row.type,
                    "comment": row.comment,
                    "reviewer": row.reviewer or "",
                    "status": row.status,
                    "bbox_pt": (row.bbox_x0, row.bbox_y0, row.bbox_x1, row.bbox_y1),
                    "created_at": row.created_at,
                    "updated_at": row.updated_at,
                    "carried": cad_remarks.is_carried(row, entry.job),
                    "assignee": {
                        "id": thread.assignee_id,
                        "name": thread.assignee_name or NO_NAME,
                    }
                    if thread is not None and thread.assignee_id is not None
                    else None,
                    "fixed_at": thread.fixed_at if fixed and thread else None,
                    "fixed_by_name": thread.fixed_by_name if fixed and thread else None,
                    "comments_count": count,
                    "last_event_at": last,
                }
            )
        )
    items.sort(
        key=lambda item: (
            item.document,
            item.revision_id,
            item.page_index,
            item.view,
            item.created_at,
            item.remark_key,
        )
    )
    return items


async def list_project(
    session: AsyncSession, *, workspace_id: uuid.UUID, project_id: uuid.UUID, user_id: uuid.UUID
) -> CadRemarkListRead:
    current = await current_remarks(session, workspace_id=workspace_id, project_id=project_id)
    items = await list_items(session, current)
    open_items = [i for i in items if i.status == STATUS_OPEN and i.fixed_at is None]
    return CadRemarkListRead(
        items=items,
        counts=CadRemarkCounts(
            open=len(open_items),
            fixed=sum(i.fixed_at is not None for i in items),
            closed=sum(i.status == STATUS_RESOLVED for i in items),
            mine_open=sum(i.assignee is not None and i.assignee.id == user_id for i in open_items),
        ),
    )


async def list_events(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    remark_key: str,
) -> list[CadRemarkEventRead]:
    """История замечания; переживает удаление строки. Нет ни нити, ни замечания - 404."""
    thread_id = await session.scalar(
        select(CadRemarkThread.id).where(
            CadRemarkThread.workspace_id == workspace_id,
            CadRemarkThread.project_id == project_id,
            CadRemarkThread.revision_id == revision_id,
            CadRemarkThread.remark_key == remark_key,
        )
    )
    if thread_id is None:
        if not await current_remarks(
            session,
            workspace_id=workspace_id,
            project_id=project_id,
            revision_id=revision_id,
            remark_key=remark_key,
        ):
            raise not_found("Замечание")
        return []
    events = await session.scalars(
        select(CadRemarkEvent)
        .where(CadRemarkEvent.thread_id == thread_id)
        .order_by(CadRemarkEvent.created_at, CadRemarkEvent.id)
    )
    return [CadRemarkEventRead.model_validate(event, from_attributes=True) for event in events]


async def last_replies(
    session: AsyncSession, *, project_id: uuid.UUID
) -> dict[tuple[uuid.UUID, str], str]:
    """Последний текст человека по каждой нити проекта (для выгрузки)."""
    rows = await session.execute(
        select(CadRemarkThread.revision_id, CadRemarkThread.remark_key, CadRemarkEvent.text)
        .join(CadRemarkEvent, CadRemarkEvent.thread_id == CadRemarkThread.id)
        .where(
            CadRemarkThread.project_id == project_id,
            CadRemarkEvent.kind != "assigned",
            CadRemarkEvent.text.is_not(None),
        )
        .distinct(CadRemarkThread.id)
        .order_by(CadRemarkThread.id, CadRemarkEvent.created_at.desc(), CadRemarkEvent.id.desc())
    )
    return {(revision_id, key): text or "" for revision_id, key, text in rows.tuples()}


async def assignees(
    session: AsyncSession, *, workspace_id: uuid.UUID, user_id: uuid.UUID | None = None
) -> list[CadRemarkAssigneeRead]:
    """Действующие участники пространства, чья роль там даёт право на замечания."""
    roles = [role for role in WORKSPACE_ROLES if Permission.CAD_REMARK in permissions_for(role)]
    query = (
        select(UserIdentity.id, UserIdentity.display_name)
        .join(WorkspaceMembership, WorkspaceMembership.user_id == UserIdentity.id)
        .where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.role.in_(roles),
            UserIdentity.is_active.is_(True),
            UserIdentity.approval_status == ApprovalStatus.APPROVED,
        )
    )
    if user_id is not None:
        query = query.where(UserIdentity.id == user_id)
    found = [
        CadRemarkAssigneeRead(id=identity, name=person_name(name))
        for identity, name in (await session.execute(query)).tuples()
    ]
    return sorted(found, key=lambda item: (item.name.casefold(), item.id))
