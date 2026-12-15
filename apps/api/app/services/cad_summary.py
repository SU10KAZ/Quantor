"""Сводка распознавания CAD по проекту: листы последних открываемых ревизий по состоянию.

Источник истины - общий вид конвейера (`cad_pipeline.build_pipelines`): те же листы и те же
последние задания этапов, что видит страница ревизии, одним набором запросов на весь проект.
Состояние листа считается по этапам конвертации, конструкций, зон и трасс; необязательный
3D DXF в итог не входит (как в `sheetSummary` веб-клиента). Этап отказал, если его последнее
задание не `succeeded` (в том числе отменено) или итог попытки - `failed`.
"""

from __future__ import annotations

import uuid
from typing import Final, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_pipeline import CadPipelineSheetRead, CadPipelineStageRead
from app.contracts.cad_summary import CadDocumentSummaryRead, CadProjectSummaryRead
from app.domain import DocumentKind, GeometryStatus, JobStatus
from app.models import Document, DocumentRevision, Sheet
from app.models.cad_monolith import CadMonolithSheet
from app.services import cad_pipeline
from app.services.document_sections import effective_include_in_calc

SheetState = Literal["done", "review", "running", "failed", "idle"]

_NOT_READY: Final = (GeometryStatus.PENDING, GeometryStatus.EXTRACTING, GeometryStatus.FAILED)
_ACTIVE: Final = (JobStatus.QUEUED, JobStatus.RUNNING)


def _stages(sheet: CadPipelineSheetRead) -> list[CadPipelineStageRead]:
    """Последние задания основных этапов листа; необязательный 3D DXF не входит."""
    stages = [sheet.convert] if sheet.convert is not None else []
    for view in sheet.views:
        stages.extend(stage for stage in (view.walls, view.zones, view.routes) if stage is not None)
    return stages


def _is_failed(stage: CadPipelineStageRead) -> bool:
    return stage.status is not JobStatus.SUCCEEDED or stage.result_status == "failed"


def sheet_state(sheet: CadPipelineSheetRead) -> SheetState:
    stages = _stages(sheet)
    if any(stage.status in _ACTIVE for stage in stages):
        return "running"
    if any(_is_failed(stage) for stage in stages):
        return "failed"
    # Порог качества конструкций: лист с замечаниями готовым не считается.
    if any(stage.quality_status == "review" for stage in stages):
        return "review"
    return "done" if stages else "idle"


def _monolith_sheet_state(mask_status: str) -> SheetState:
    if mask_status in ("ready", "approved"):
        return "done"
    if mask_status == "needs_review":
        return "review"
    if mask_status == "pending":
        return "running"
    if mask_status == "failed":
        return "failed"
    return "idle"


async def _latest_openable_by_document(
    session: AsyncSession, *, project_id: uuid.UUID
) -> dict[uuid.UUID, uuid.UUID]:
    """Последняя открываемая ревизия каждого PDF-документа проекта (как в веб-клиенте).

    Открываемая: геометрия не готовится и не отказала, листы есть.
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
            DocumentRevision.document_id,
            DocumentRevision.id,
            Document.display_name,
            Document.document_kind,
            Document.include_in_calc_override,
        )
        .join(Document, Document.id == DocumentRevision.document_id)
        .where(
            Document.project_id == project_id,
            Document.document_kind == DocumentKind.PDF,
            Document.include_in_calc_override.is_not(False),
            DocumentRevision.geometry_status.not_in(_NOT_READY),
            has_sheets,
        )
        .order_by(DocumentRevision.created_at.asc(), DocumentRevision.id.asc())
    )
    # Порядок возрастающий: последняя запись документа перезаписывает предыдущие.
    latest: dict[uuid.UUID, uuid.UUID] = {}
    for document_id, revision_id, display_name, document_kind, override in rows.tuples().all():
        if effective_include_in_calc(display_name, document_kind, override):
            latest[document_id] = revision_id
    return latest


async def latest_openable_revisions(
    session: AsyncSession, *, project_id: uuid.UUID
) -> list[uuid.UUID]:
    """Список id последних открываемых ревизий PDF-документов расчёта."""
    return list((await _latest_openable_by_document(session, project_id=project_id)).values())


async def build_summary(
    session: AsyncSession, *, workspace_id: uuid.UUID, project_id: uuid.UUID
) -> CadProjectSummaryRead:
    by_document = await _latest_openable_by_document(session, project_id=project_id)
    revision_ids = list(by_document.values())
    pipelines = await cad_pipeline.build_pipelines(
        session, workspace_id=workspace_id, project_id=project_id, revision_ids=revision_ids
    )
    monolith_by_rev: dict[uuid.UUID, list[tuple[int, str]]] = {}
    if revision_ids:
        monolith_rows = await session.execute(
            select(
                CadMonolithSheet.revision_id,
                CadMonolithSheet.page_index,
                CadMonolithSheet.mask_status,
            ).where(
                CadMonolithSheet.workspace_id == workspace_id,
                CadMonolithSheet.project_id == project_id,
                CadMonolithSheet.revision_id.in_(revision_ids),
            )
        )
        for rev_id, page_index_1based, mask_status in monolith_rows.tuples().all():
            monolith_by_rev.setdefault(rev_id, []).append((page_index_1based, mask_status))

    counts: dict[SheetState, int] = {"done": 0, "review": 0, "running": 0, "failed": 0, "idle": 0}
    documents: list[CadDocumentSummaryRead] = []
    for doc_id, rev_id in by_document.items():
        pipeline = pipelines.get(rev_id)
        page_states: dict[int, SheetState] = (
            {sheet.page_index: sheet_state(sheet) for sheet in pipeline.sheets}
            if pipeline is not None
            else {}
        )
        for page_index_1based, mask_status in monolith_by_rev.get(rev_id, ()):
            page_states[page_index_1based - 1] = _monolith_sheet_state(mask_status)

        doc_counts: dict[SheetState, int] = {
            "done": 0,
            "review": 0,
            "running": 0,
            "failed": 0,
            "idle": 0,
        }
        for state in page_states.values():
            doc_counts[state] += 1
            counts[state] += 1

        documents.append(
            CadDocumentSummaryRead(
                document_id=doc_id,
                sheets_total=sum(doc_counts.values()),
                sheets_done=doc_counts["done"],
                sheets_review=doc_counts["review"],
                sheets_running=doc_counts["running"],
                sheets_failed=doc_counts["failed"],
                sheets_idle=doc_counts["idle"],
            )
        )

    return CadProjectSummaryRead(
        sheets_total=sum(counts.values()),
        sheets_done=counts["done"],
        sheets_review=counts["review"],
        sheets_running=counts["running"],
        sheets_failed=counts["failed"],
        sheets_idle=counts["idle"],
        documents_total=len(revision_ids),
        documents=documents,
    )
