"""Решения проверяющего по коллизиям АР и КР. Транзакцию фиксирует вызывающий."""

from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from typing import Final, Protocol

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad import MAX_COMMENT_LENGTH, CadBboxPt, CadRemarkType, CadRemarkWrite
from app.contracts.cad_clashes import (
    ClashDecisionState,
    ClashItemRead,
    ClashReportRead,
    ClashStatus,
    ClashType,
)
from app.contracts.cad_remark_threads import CadRemarkActionWrite
from app.domain import JobStatus, JobType
from app.models import CadClashDecision, CadRemark, Document, DocumentRevision, Job
from app.services import cad, cad_pipeline, cad_remark_list, cad_remark_threads, cad_remarks

MAX_REASON_LENGTH: Final = 4000
_UNIQUE: Final = "uq_cad_clash_decisions_project_fingerprint"


class _RemarkUpsert(Protocol):
    async def __call__(
        self,
        session: AsyncSession,
        *,
        job: Job,
        attempt: int,
        page_index: int,
        view: int,
        remark_key: str,
        body: CadRemarkWrite,
        user_id: uuid.UUID,
    ) -> CadRemark: ...


async def attach_decisions(
    session: AsyncSession, project_id: uuid.UUID, report: ClashReportRead
) -> ClashReportRead:
    """Сохранённый отчёт остаётся неизменным. Отпечаток уже включает ревизии АР и КР."""
    if not report.clashes:
        return report
    rows = await session.execute(
        select(CadClashDecision.clash_fingerprint, CadClashDecision.state).where(
            CadClashDecision.project_id == project_id
        )
    )
    states = {key: ClashDecisionState(state) for key, state in rows.tuples()}
    clashes = []
    for item in report.clashes:
        state = states.get(item.clash_fingerprint, ClashDecisionState.DRAFT)
        if item.decision_state != state:
            item = item.model_copy(update={"decision_state": state})
        clashes.append(item)
    return report.model_copy(update={"clashes": clashes})


async def dismiss_clash(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    fingerprint: str,
    reason: str,
    user_id: uuid.UUID,
) -> CadClashDecision:
    reason = reason.strip()
    if not reason or len(reason) > MAX_REASON_LENGTH or "\x00" in reason:
        raise ValueError(f"Укажите причину отклонения от 1 до {MAX_REASON_LENGTH} символов")
    values = {
        "state": ClashDecisionState.DISMISSED,
        "dismiss_reason": reason,
        "decided_by": user_id,
        "decided_at": func.now(),
    }
    statement = (
        insert(CadClashDecision)
        .values(project_id=project_id, clash_fingerprint=fingerprint, **values)
        .on_conflict_do_update(constraint=_UNIQUE, set_={**values, "updated_at": func.now()})
        .returning(CadClashDecision)
        .execution_options(populate_existing=True)
    )
    return (await session.scalars(statement)).one()


def _promotion_box(status: ClashStatus, box: Sequence[float] | None) -> CadBboxPt:
    if status != ClashStatus.CONFIRMED:
        raise ValueError("Замечание можно создать только по подтверждённой коллизии")
    if not box or len(box) != 4:
        raise ValueError("Не удалось определить рамку коллизии на листе АР")
    x0, y0, x1, y1 = box
    if not all(map(math.isfinite, box)) or x0 < 0 or y0 < 0 or x1 <= x0 or y1 <= y0:
        raise ValueError("Некорректная рамка коллизии на листе АР")
    return x0, y0, x1, y1


def _remark_type(kind: ClashType) -> CadRemarkType:
    if kind in (ClashType.DOOR_IN_KR_CONCRETE, ClashType.DOOR_OPENING_MISMATCH):
        return "door_geometry"
    if kind in (
        ClashType.MONOLITH_CONCRETE_OFFSET,
        ClashType.MASONRY_IN_KR_CONCRETE,
        ClashType.LEVEL_OR_SLAB_THICKNESS_MISMATCH,
    ):
        return "monolith"
    return "other"


async def _target(
    session: AsyncSession, project_id: uuid.UUID, sheet_ref: str | None
) -> tuple[Job, int, int, str | None]:
    """В отчёте номер страницы с единицы. Замечание относится к показанному прогону."""
    try:
        revision, page, key = (sheet_ref or "").split(":")
        revision_id, page_index, view = uuid.UUID(revision), int(page) - 1, int(key)
        folder = cad.view_folder(page_index, view)
    except ValueError as error:
        raise ValueError("Не определены ревизия, страница и вид АР") from error

    jobs = await session.scalars(
        select(Job)
        .join(Document, Document.project_id == Job.project_id)
        .join(DocumentRevision, DocumentRevision.document_id == Document.id)
        .where(
            Job.project_id == project_id,
            DocumentRevision.id == revision_id,
            Job.payload["revision_id"].astext == str(revision_id),
            Job.payload["params"]["pages"].contains([page_index]),
            Job.job_type == JobType.CAD_PDF_CONVERT,
            Job.status == JobStatus.SUCCEEDED,
        )
    )
    job = cad_pipeline.shown_runs(jobs.all()).converts.get(page_index)
    if job is None or not any(r["view"] == view for r in cad_pipeline._view_rows(job, page_index)):
        raise ValueError("Вид АР отсутствует в текущем результате обработки листа")
    artifact = cad.find_artifact(job, f"{folder}/plan_candidates.dxf")
    if artifact is not None and not artifact.get("sha256"):
        raise ValueError("У результата обработки вида АР отсутствует хеш DXF")
    return job, page_index, view, None if artifact is None else str(artifact["sha256"])


async def _create_remark(
    session: AsyncSession,
    project_id: uuid.UUID,
    clash: ClashItemRead,
    box: CadBboxPt,
    actor: cad_remark_threads.Actor,
    remark_upsert_fn: _RemarkUpsert,
) -> CadRemark:
    job, page_index, view, dxf = await _target(session, project_id, clash.ar_sheet_ref)
    comment = f"[{clash.clash_id}] {clash.description}. {clash.recommendation}"
    metadata = clash.model_dump_json(
        include={"clash_fingerprint", "kr_sheet_ref", "global_id_ar", "global_id_kr"}
    )
    try:
        body = CadRemarkWrite(
            type=_remark_type(clash.clash_type),
            comment=comment.replace("\x00", "")[:MAX_COMMENT_LENGTH],
            reviewer=actor.name,
            status="open",
            bbox_pt=box,
            dxf_sha256=dxf,
        )
        entry = CadRemarkActionWrite(action="comment", text=metadata)
    except ValidationError as error:
        raise ValueError("Данные коллизии не подходят для замечания") from error
    remark = await remark_upsert_fn(
        session,
        job=job,
        attempt=job.attempt,
        page_index=page_index,
        view=view,
        remark_key=str(uuid.uuid4()),
        body=body,
        user_id=actor.id,
    )
    await cad_remark_threads.apply_action(
        session,
        workspace_id=remark.workspace_id,
        project_id=project_id,
        revision_id=remark.revision_id,
        remark_key=remark.remark_key,
        body=entry,
        actor=actor,
    )
    return remark


async def promote_clash(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    clash: ClashItemRead,
    user_id: uuid.UUID,
    remark_upsert_fn: _RemarkUpsert = cad_remarks.upsert_remark,
    display_name: str | None = None,
) -> CadClashDecision:
    box = _promotion_box(clash.status, clash.ar_bbox_pt)
    fingerprint = clash.clash_fingerprint
    async with session.begin_nested():
        # Блокируем и первое решение. При двух одновременных запросах второй ждёт первого.
        await session.execute(
            insert(CadClashDecision)
            .values(
                project_id=project_id,
                clash_fingerprint=fingerprint,
                state=ClashDecisionState.DRAFT,
            )
            .on_conflict_do_nothing(constraint=_UNIQUE)
        )
        rows = await session.scalars(
            select(CadClashDecision)
            .where(
                CadClashDecision.project_id == project_id,
                CadClashDecision.clash_fingerprint == fingerprint,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        decision = rows.one()
        if decision.state == ClashDecisionState.PROMOTED:
            return decision
        # Отклонение коллизии не удаляет замечание и не меняет его статус.
        if decision.remark_key is None:
            actor = cad_remark_threads.Actor(user_id, cad_remark_list.person_name(display_name))
            remark = await _create_remark(session, project_id, clash, box, actor, remark_upsert_fn)
            decision.remark_revision_id = remark.revision_id
            decision.remark_key = remark.remark_key
        decision.state = ClashDecisionState.PROMOTED
        decision.dismiss_reason = None
        decision.decided_by = user_id
        decision.decided_at = func.now()
        await session.flush()
        await session.refresh(decision)
        return decision
