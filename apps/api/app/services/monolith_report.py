"""Отчёт «АР и КР» (ADR-0074): хранение, постановка задания и признак устаревания.

Сверку считает задание `cad_monolith_source` (`app.worker.monolith_report`): сборка «Здания» со
стенами и разбор томов КР для процесса API слишком тяжелы. Здесь ничего не считается.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_monolith_source import (
    CadMonolithSourceJobRead,
    CadMonolithSourceRead,
    CadMonolithSourceReport,
)
from app.domain import JobType
from app.models import (
    CadMonolithSheet,
    Document,
    DocumentRevision,
    Job,
    Project,
    RevisionPageText,
    SheetPassport,
)
from app.models.building_model import BuildingModelVersion
from app.models.cad_construction import CadSheetLevels
from app.models.cad_project_levels import CadProjectLevels
from app.models.cad_site_pin import CadSitePin
from app.services import cad_axis_coordination_jobs, stored_report
from app.storage.base import ObjectStorage

# Версия сохранённого JSON: другая версия читается как «ещё не сравнивали».
STORED_VERSION: Final = 1
# Задания, результат которых входит в отчёт: листы АР и КР, маски КР, штампы распознанного пакета.
SOURCE_JOB_TYPES: Final = (
    JobType.CAD_PDF_CONVERT,
    JobType.CAD_WALLS,
    JobType.CAD_MONOLITH,
    JobType.LEGACY_IMPORT,
)


class _Stored(BaseModel):
    version: Literal[1]
    computed_at: datetime
    report: CadMonolithSourceReport
    # Счётчики `input_counts` на начало сверки.
    inputs: list[int]


# --------------------------------------------------------------------------- хранение


def storage_key(project: Project) -> str:
    return f"workspaces/{project.workspace_id}/projects/{project.id}/monolith-source/latest.json"


async def save(
    storage: ObjectStorage,
    project: Project,
    report: CadMonolithSourceReport,
    *,
    computed_at: datetime,
    inputs: list[int],
) -> None:
    stored = _Stored(version=STORED_VERSION, computed_at=computed_at, report=report, inputs=inputs)
    await stored_report.write_json(
        storage,
        project,
        storage_key(project),
        stored.model_dump_json().encode(),
        filename="monolith-source.json",
    )


async def load(storage: ObjectStorage, project: Project) -> _Stored | None:
    """Последний сохранённый отчёт; нет, битый или другой версии - `None`."""
    data = await stored_report.read_json(storage, storage_key(project))
    if data is None:
        return None
    try:
        return _Stored.model_validate_json(data)
    except ValidationError:
        return None


# --------------------------------------------------------------------------- задание


async def schedule(session: AsyncSession, *, project: Project) -> Job:
    """Ставит сверку; уже есть активная - возвращает её (проект под блокировкой)."""
    return await stored_report.schedule(
        session, project=project, job_type=JobType.CAD_MONOLITH_SOURCE
    )


def _job_fields(job: Job) -> CadMonolithSourceJobRead:
    return CadMonolithSourceJobRead(
        job_id=job.id, status=job.status, error_message=job.error_message
    )


async def job_state(session: AsyncSession, project: Project) -> CadMonolithSourceJobRead | None:
    """Последнее задание сверки как есть, включая успешное; заданий не было - `None`."""
    job = await stored_report.latest_job(session, project, JobType.CAD_MONOLITH_SOURCE)
    return None if job is None else _job_fields(job)


async def view(
    session: AsyncSession, storage: ObjectStorage, project: Project
) -> CadMonolithSourceRead:
    """Сохранённый отчёт с признаком устаревания и состоянием сверки.

    Задание читается раньше отчёта: отчёт сохраняется до успеха задания, поэтому завершившееся
    между двумя чтениями задание не отдаст прежний отчёт без признака сверки.
    """
    job = await stored_report.latest_job(session, project, JobType.CAD_MONOLITH_SOURCE)
    stored = await load(storage, project)
    computed_at = None if stored is None else stored.computed_at
    shown = stored_report.shown_job(job, computed_at)
    state = None if shown is None else _job_fields(shown)
    if stored is None:
        return CadMonolithSourceRead(
            matched=0,
            diverged=0,
            unknown=0,
            floors=[],
            sheets=[],
            notes=[],
            computed_at=None,
            stale=False,
            job=state,
        )
    stale = await changed_after(session, project.id, stored.computed_at)
    stale = stale or await stored_report.counts_differ(session, _inputs(project.id), stored.inputs)
    return CadMonolithSourceRead(
        **dict(stored.report), computed_at=stored.computed_at, stale=stale, job=state
    )


# --------------------------------------------------------------------------- устаревание

current_moment = stored_report.current_moment


def _inputs(project_id: uuid.UUID) -> list[stored_report.Input]:
    """Входы сверки, кроме заданий: столбец отметки и условие «строки этого проекта».

    Берётся то, что читают `monolith_source_load` и сборка «Здания», если от этого зависят этажи,
    отметки, посадка, контуры бетона, подписи, даты или приёмка листа. Порядок важен: по нему
    сравниваются сохранённые счётчики.

    Не входят: параметры конструкций, зоны и ответы на вопросы (сборка берёт из них только высоты
    стен) и виды фасадов (только окна) - сверка идёт в плане и ни высот стен, ни окон не читает.
    """
    revisions = (
        select(DocumentRevision.id)
        .join(Document, Document.id == DocumentRevision.document_id)
        .where(Document.project_id == project_id)
    )
    return [
        # Приёмка листа КР: в отчёте есть `accepted`.
        (CadMonolithSheet.updated_at, CadMonolithSheet.project_id == project_id),
        (Document.updated_at, Document.project_id == project_id),
        (DocumentRevision.created_at, DocumentRevision.id.in_(revisions)),
        (SheetPassport.updated_at, SheetPassport.project_id == project_id),
        # Даты листов - из текста страниц; повторный разбор отметку обновляет.
        (RevisionPageText.created_at, RevisionPageText.project_id == project_id),
        (CadProjectLevels.updated_at, CadProjectLevels.project_id == project_id),
        (CadSheetLevels.updated_at, CadSheetLevels.revision_id.in_(revisions)),
        # Отзыв привязки строку не удаляет, поэтому у него своя отметка.
        (CadSitePin.created_at, CadSitePin.project_id == project_id),
        (CadSitePin.revoked_at, CadSitePin.project_id == project_id),
        # Утверждённая модель здания даёт сетку осей и отметки этажей.
        (BuildingModelVersion.approved_at, BuildingModelVersion.project_id == project_id),
    ]


async def changed_after(session: AsyncSession, project_id: uuid.UUID, moment: datetime) -> bool:
    """После `moment` завершилось задание, от которого зависит сверка, или менялся её вход.

    Удаления отметки времени не оставляют - их ловит сравнение `input_counts`.
    """
    # Из заданий ИИ сборка берёт только совмещение осей, проверка листа отчёт не меняет.
    coordination = and_(
        Job.job_type == JobType.CAD_AI_REVIEW,
        Job.payload["role"].astext == cad_axis_coordination_jobs.ROLE,
    )
    return await stored_report.changed_after(
        session,
        project_id,
        moment,
        inputs=_inputs(project_id),
        jobs=or_(Job.job_type.in_(SOURCE_JOB_TYPES), coordination),
    )


async def input_counts(session: AsyncSession, project_id: uuid.UUID) -> list[int]:
    """Число непустых отметок по каждой записи `_inputs`, в её порядке."""
    return await stored_report.input_counts(session, _inputs(project_id))
