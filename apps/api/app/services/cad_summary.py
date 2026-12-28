"""Сводка распознавания CAD по проекту: листы последних открываемых ревизий по состоянию.

Источник истины - общий вид конвейера (`cad_pipeline.build_pipelines`): те же листы, что видит
страница ревизии, и то же их состояние (`CadPipelineSheetRead.state`, правило - в
`cad_sheet_state`), одним набором запросов на весь проект. Со строкой маски КР состояние CAD сводит
`cad_sheet_state.merged_state`.

`revision_states` - единственное место, где собирается состояние каждого листа: по нему считаются
сводка, этажи (`cad_floor_states`) и разбивка объёмов «принято / на проверке» (`project_volumes`).
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.contracts.cad_pipeline import CadPipelineRead
from app.contracts.cad_summary import (
    CadDocumentSummaryRead,
    CadProjectCountsRead,
    CadProjectSummaryRead,
    CadSheetCountsRead,
)
from app.domain import DocumentKind, GeometryStatus, JobStatus, JobType
from app.models import Document, DocumentRevision, Job, Project, Sheet
from app.models.cad_monolith import CadMonolithSheet
from app.services import cad_monolith, cad_pipeline
from app.services.cad_sheet_state import SheetState, merged_state
from app.services.document_sections import SectionId, document_section, effective_include_in_calc

_NOT_READY: Final = (GeometryStatus.PENDING, GeometryStatus.EXTRACTING, GeometryStatus.FAILED)


@dataclass(frozen=True, slots=True)
class _Openable:
    project_id: uuid.UUID
    document_id: uuid.UUID
    revision_id: uuid.UUID
    section: SectionId


async def _latest_openable(
    session: AsyncSession, *, project_ids: Collection[uuid.UUID], any_section: bool = False
) -> list[_Openable]:
    """Последняя открываемая ревизия каждого PDF-документа проектов (как в веб-клиенте).

    Открываемая: геометрия не готовится и не отказала, листы есть. `any_section` - вместе с
    документами, чей раздел по названию в расчёт не входит.
    """
    has_sheets = (
        select(func.count(Sheet.id))
        .where(Sheet.revision_id == DocumentRevision.id)
        .correlate(DocumentRevision)
        .scalar_subquery()
        > 0
    )
    rows = await session.execute(
        select(
            Document.project_id,
            DocumentRevision.document_id,
            DocumentRevision.id,
            Document.display_name,
            Document.document_kind,
            Document.include_in_calc_override,
        )
        .join(Document, Document.id == DocumentRevision.document_id)
        .where(
            Document.project_id.in_(project_ids),
            Document.document_kind == DocumentKind.PDF,
            Document.include_in_calc_override.is_not(False),
            DocumentRevision.geometry_status.not_in(_NOT_READY),
            has_sheets,
        )
        .order_by(DocumentRevision.created_at.asc(), DocumentRevision.id.asc())
    )
    # Порядок возрастающий: последняя запись документа перезаписывает предыдущие.
    latest: dict[uuid.UUID, _Openable] = {}
    for project_id, document_id, revision_id, name, kind, override in rows.tuples().all():
        if any_section or effective_include_in_calc(name, kind, override):
            section = document_section(name, kind)
            latest[document_id] = _Openable(project_id, document_id, revision_id, section)
    return list(latest.values())


async def latest_openable_revisions(
    session: AsyncSession, *, project_id: uuid.UUID
) -> list[uuid.UUID]:
    """Список id последних открываемых ревизий PDF-документов расчёта."""
    return [row.revision_id for row in await _latest_openable(session, project_ids=[project_id])]


async def _monolith_rows(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_ids: Collection[uuid.UUID],
    revision_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, list[CadMonolithSheet]]:
    """Строки КР по ревизиям: поля правила `has_masks` и название, контуры лежат в хранилище."""
    by_revision: dict[uuid.UUID, list[CadMonolithSheet]] = {}
    if not revision_ids:
        return by_revision
    rows = await session.scalars(
        select(CadMonolithSheet)
        .where(
            CadMonolithSheet.workspace_id == workspace_id,
            CadMonolithSheet.project_id.in_(project_ids),
            CadMonolithSheet.revision_id.in_(revision_ids),
        )
        .options(
            load_only(
                CadMonolithSheet.revision_id,
                CadMonolithSheet.page_index,
                CadMonolithSheet.mask_status,
                CadMonolithSheet.polygons_storage_key,
                CadMonolithSheet.counts,
                CadMonolithSheet.areas_m2,
                CadMonolithSheet.title,
            )
        )
    )
    for row in rows:
        by_revision.setdefault(row.revision_id, []).append(row)
    return by_revision


async def _running_volumes(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_ids: Collection[uuid.UUID],
    revision_ids: Sequence[uuid.UUID],
) -> set[str]:
    """Ревизии, у которых задание тома КР в очереди или идёт."""
    if not revision_ids:
        return set()
    revision = Job.payload["revision_id"].astext
    return set(
        await session.scalars(
            select(revision).where(
                Job.job_type == JobType.CAD_MONOLITH,
                Job.workspace_id == workspace_id,
                Job.project_id.in_(project_ids),
                Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
                revision.in_([str(item) for item in revision_ids]),
            )
        )
    )


@dataclass(frozen=True, slots=True)
class RevisionStates:
    """Листы последней открываемой ревизии документа и их единое состояние."""

    project_id: uuid.UUID
    document_id: uuid.UUID
    revision_id: uuid.UUID
    section: SectionId
    pipeline: CadPipelineRead | None
    # Страница с 0 -> состояние по CAD и маскам КР вместе; «принят» - это `done`.
    states: dict[int, SheetState]
    # Названия листов КР по странице с 0: в конвейер CAD эти листы могут не входить.
    mask_titles: dict[int, str | None]


async def revision_states(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_ids: Collection[uuid.UUID],
    any_section: bool = False,
) -> list[RevisionStates]:
    """Состояние листов проектов пространства; число запросов не зависит от числа проектов.

    Принадлежность проектов пространству проверяет вызывающий.
    """
    openable = await _latest_openable(session, project_ids=project_ids, any_section=any_section)
    revision_ids = [row.revision_id for row in openable]
    pipelines = await cad_pipeline.build_pipelines(
        session, workspace_id=workspace_id, project_id=project_ids, revision_ids=revision_ids
    )
    monolith_by_rev = await _monolith_rows(
        session, workspace_id=workspace_id, project_ids=project_ids, revision_ids=revision_ids
    )
    running_volumes = await _running_volumes(
        session,
        workspace_id=workspace_id,
        project_ids=project_ids,
        revision_ids=list(monolith_by_rev),
    )
    result: list[RevisionStates] = []
    for item in openable:
        pipeline = pipelines.get(item.revision_id)
        states: dict[int, SheetState] = (
            {sheet.page_index: sheet.state for sheet in pipeline.sheets}
            if pipeline is not None
            else {}
        )
        titles: dict[int, str | None] = {}
        volume_running = str(item.revision_id) in running_volumes
        for row in monolith_by_rev.get(item.revision_id, ()):
            page_index = row.page_index - 1  # КР нумерует страницы с 1, CAD - с 0
            titles[page_index] = row.title
            states[page_index] = merged_state(
                cad=states.get(page_index),
                mask_status=row.mask_status,
                has_masks=cad_monolith._row_has_masks(row),
                volume_running=volume_running,
            )
        result.append(
            RevisionStates(
                item.project_id,
                item.document_id,
                item.revision_id,
                item.section,
                pipeline,
                states,
                titles,
            )
        )
    return result


@dataclass(frozen=True, slots=True)
class PageStates:
    """Ключ - ревизия и страница с 0; листов прежних ревизий здесь нет."""

    states: dict[tuple[uuid.UUID, int], SheetState]
    # Показываемое преобразование листа: приёмка относится к нему, а не к прежним.
    converts: dict[tuple[uuid.UUID, int], uuid.UUID]


async def page_states(
    session: AsyncSession, *, workspace_id: uuid.UUID, project_id: uuid.UUID
) -> PageStates:
    """Состояние листов проекта и задания, по которым листы показаны.

    В объёмы входит и документ без опознанного раздела («План.pdf»), которого в сводке нет: без
    него принятый лист такого документа навсегда остался бы на проверке.
    """
    revisions = await revision_states(
        session, workspace_id=workspace_id, project_ids=[project_id], any_section=True
    )
    return PageStates(
        states={(row.revision_id, page): s for row in revisions for page, s in row.states.items()},
        converts={
            (row.revision_id, sheet.page_index): sheet.convert.job_id
            for row in revisions
            if row.pipeline is not None
            for sheet in row.pipeline.sheets
            if sheet.convert is not None
        },
    )


def count_states(states: Iterable[SheetState]) -> CadSheetCountsRead:
    counts = Counter(states)
    return CadSheetCountsRead(
        sheets_total=counts.total(),
        sheets_done=counts["done"],
        sheets_review=counts["review"],
        sheets_failed=counts["failed"],
        sheets_running=counts["running"],
        sheets_idle=counts["idle"],
    )


async def build_summary(
    session: AsyncSession, *, workspace_id: uuid.UUID, project_id: uuid.UUID
) -> CadProjectSummaryRead:
    revisions = await revision_states(session, workspace_id=workspace_id, project_ids=[project_id])
    total = count_states(state for item in revisions for state in item.states.values())
    return CadProjectSummaryRead(
        **total.model_dump(),
        documents_total=len(revisions),
        documents=[
            CadDocumentSummaryRead(
                document_id=item.document_id, **count_states(item.states.values()).model_dump()
            )
            for item in revisions
        ],
    )


async def project_counts(
    session: AsyncSession, *, workspace_id: uuid.UUID, project_ids: Sequence[uuid.UUID]
) -> list[CadProjectCountsRead]:
    """Счётчики проектов в порядке запроса; чужих и удалённых проектов в ответе нет."""
    known = set(
        await session.scalars(
            select(Project.id).where(
                Project.workspace_id == workspace_id, Project.id.in_(project_ids)
            )
        )
    )
    by_project: dict[uuid.UUID, list[SheetState]] = {
        item: [] for item in project_ids if item in known
    }
    if by_project:
        for revision in await revision_states(
            session, workspace_id=workspace_id, project_ids=list(by_project)
        ):
            by_project[revision.project_id].extend(revision.states.values())
    return [
        CadProjectCountsRead(project_id=item, **count_states(states).model_dump())
        for item, states in by_project.items()
    ]
