"""Экран «Считаем листы»: файлы загружены -> планы найдены -> контуры -> проверка человеком.

Второго определения состояния листа здесь нет: листы и состояния - из `cad_summary.revision_states`,
нехватка масштаба - из `cad_scale_needed`. Читается только база, число запросов от числа
документов и листов не зависит. Масштаб не определяется.

Состояние документа, первое подходящее: файл читается; не прочитан; в расчёт не входит; планы ищут;
листов расчёта нет (не искали или не нашли); лист считается; нужен масштаб; масштаб указан, нужен
повтор; ждёт проверки; ошибка; не посчитан; всё принято.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_first_run import (
    CadFirstRunCountsRead,
    CadFirstRunDocumentRead,
    CadFirstRunDocumentState,
    CadFirstRunRead,
    CadFirstRunStep,
)
from app.contracts.cad_scale_needed import CadScaleNeededItem
from app.core.config import Settings
from app.domain import DocumentKind, GeometryStatus, JobStatus, JobType
from app.models import Document, DocumentRevision, Job, Project, Sheet, SheetPassport
from app.services import cad_scale_needed, cad_summary, pipeline_auto, sheet_passports
from app.services.document_sections import document_section, effective_include_in_calc

_READING: Final = (GeometryStatus.PENDING, GeometryStatus.EXTRACTING)
_LABELS: Final[dict[CadFirstRunDocumentState, str]] = {
    "reading": "Читаем файл",
    "file_failed": "Файл не прочитан",
    "excluded": "Не участвует в расчёте",
    "finding_plans": "Ищем планы",
    "plans_unknown": "Планы ещё не искали",
    "no_plans": "Планов нет",
    "needs_scale": "Нужен масштаб",
    "needs_rerun": "Масштаб указан, посчитайте заново",
    "failed": "Ошибка",
    "idle": "Не посчитан",
    "done": "Принят",
}


async def _latest_documents(session: AsyncSession, project_id: uuid.UUID) -> list[Any]:
    """Последняя версия файла каждого PDF-документа, в любом состоянии, по имени."""
    rows = await session.execute(
        select(
            DocumentRevision.id,
            DocumentRevision.document_id,
            DocumentRevision.geometry_status,
            DocumentRevision.created_at,
            Document.display_name,
            Document.document_kind,
            Document.include_in_calc_override,
        )
        .join(Document, Document.id == DocumentRevision.document_id)
        .where(Document.project_id == project_id, Document.document_kind == DocumentKind.PDF)
        .distinct(DocumentRevision.document_id)
        .order_by(
            DocumentRevision.document_id,
            DocumentRevision.created_at.desc(),
            DocumentRevision.id.desc(),
        )
    )
    return sorted(rows.all(), key=lambda row: (row.display_name, str(row.document_id)))


async def _page_counts(
    session: AsyncSession, revision_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, int]:
    rows = await session.execute(
        select(Sheet.revision_id, func.count())
        .where(Sheet.revision_id.in_(revision_ids))
        .group_by(Sheet.revision_id)
    )
    return dict(rows.tuples().all())


async def _parsing_since(session: AsyncSession, project_id: uuid.UUID) -> list[datetime | None]:
    """Пороги идущих разборов паспортов; `None` в списке - разбирается весь проект."""
    payloads = await session.scalars(
        select(Job.payload).where(
            Job.project_id == project_id,
            Job.job_type == JobType.SHEET_PASSPORT_EXTRACT,
            Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
        )
    )
    return [sheet_passports.created_since_of(payload) for payload in payloads]


def _state_of(
    counts: CadFirstRunCountsRead,
    *,
    geometry: GeometryStatus,
    in_calc: bool,
    parsed: bool,
    parsing: bool,
    scale_items: Sequence[CadScaleNeededItem],
) -> CadFirstRunDocumentState:
    if not in_calc:
        return "excluded"
    if geometry in _READING:
        return "reading"
    if geometry is GeometryStatus.FAILED:
        return "file_failed"
    if not counts.plans_total:
        if parsed:
            return "no_plans"
        return "finding_plans" if parsing else "plans_unknown"
    if counts.plans_running:
        return "running"
    if any(item.reason != "rerun_needed" for item in scale_items):
        return "needs_scale"
    if scale_items:
        return "needs_rerun"
    if counts.plans_review:
        return "review"
    if counts.plans_failed:
        return "failed"
    return "idle" if counts.plans_idle else "done"


def _label(state: CadFirstRunDocumentState, counts: CadFirstRunCountsRead) -> str:
    if state == "running":
        return f"Считается, {counts.plans_built} из {counts.plans_total}"
    if state == "review":
        return f"Проверить {counts.plans_review}"
    return _LABELS[state]


def _step(documents: Sequence[CadFirstRunDocumentRead]) -> CadFirstRunStep:
    """Шаг проекта: самый ранний, где ещё идёт работа; работы нет - что ждёт человека."""
    states = {document.state for document in documents}
    if not documents or "reading" in states:
        return "files"
    if "finding_plans" in states:
        return "plans"
    if "running" in states:
        return "contours"
    if states & {"needs_scale", "needs_rerun", "review", "failed"}:
        return "review"
    if "idle" in states:
        return "contours"
    return "done" if "done" in states else "plans"


def _sum(documents: Sequence[CadFirstRunDocumentRead]) -> CadFirstRunCountsRead:
    return CadFirstRunCountsRead(
        **{
            name: sum(getattr(document, name) for document in documents)
            for name in CadFirstRunCountsRead.model_fields
        }
    )


async def build_first_run(
    session: AsyncSession, *, project: Project, settings: Settings
) -> CadFirstRunRead:
    rows = await _latest_documents(session, project.id)
    revision_ids = [row.id for row in rows]
    pages = await _page_counts(session, revision_ids)
    parsed = set(
        await session.scalars(
            select(SheetPassport.revision_id)
            .where(SheetPassport.revision_id.in_(revision_ids))
            .distinct()
        )
    )
    parsing = await _parsing_since(session, project.id)
    revisions = {
        item.revision_id: item
        for item in await cad_summary.revision_states(
            session, workspace_id=project.workspace_id, project_ids=[project.id]
        )
    }
    scale = await cad_scale_needed.build_scale_needed(
        session, workspace_id=project.workspace_id, project_id=project.id
    )
    since = await pipeline_auto.auto_since(session, project, settings)

    documents: list[CadFirstRunDocumentRead] = []
    for row in rows:
        section = document_section(row.display_name, row.document_kind)
        revision = revisions.get(row.id)
        in_calc = effective_include_in_calc(
            row.display_name, row.document_kind, row.include_in_calc_override
        )
        states = Counter(revision.states.values() if revision is not None else ())
        scale_items = [item for item in scale.items if item.revision_id == row.id]
        being_parsed = any(limit is None or row.created_at >= limit for limit in parsing)
        over_limit = 0
        # Пока паспорта разбирают, непоставленный лист ещё может уйти в очередь сам.
        if (
            since is not None
            and row.created_at >= since
            and section in pipeline_auto.AUTO_SECTIONS
            and revision is not None
            and revision.pipeline is not None
            and row.id in parsed
            and not being_parsed
        ):
            over_limit = sum(
                sheet.is_plan and sheet.convert is None for sheet in revision.pipeline.sheets
            )
        counts = CadFirstRunCountsRead(
            pages_total=pages.get(row.id, 0),
            plans_total=states.total(),
            plans_built=states["review"] + states["done"],
            plans_done=states["done"],
            plans_review=states["review"],
            plans_failed=states["failed"],
            plans_running=states["running"],
            plans_idle=states["idle"],
            plans_scale_needed=len(scale_items),
            plans_over_limit=over_limit,
        )
        state = _state_of(
            counts,
            geometry=row.geometry_status,
            in_calc=in_calc,
            parsed=row.id in parsed,
            parsing=being_parsed,
            scale_items=scale_items,
        )
        documents.append(
            CadFirstRunDocumentRead(
                **counts.model_dump(),
                document_id=row.document_id,
                revision_id=row.id,
                name=row.display_name,
                section=section,
                state=state,
                state_label=_label(state, counts),
                scale_sheet=min(
                    scale_items,
                    key=lambda item: (item.reason == "rerun_needed", item.page_index),
                    default=None,
                ),
            )
        )

    counted = [document for document in documents if document.state != "excluded"]
    return CadFirstRunRead(
        **_sum(counted).model_dump(),
        auto_start=since is not None or pipeline_auto.enabled_for(project.id, settings),
        documents_total=len(counted),
        documents_ready=sum(
            document.state not in ("reading", "file_failed") for document in counted
        ),
        step=_step(counted),
        documents=documents,
    )
