"""Соответствие типа задания и того, кто его выполняет.

Отдельный реестр, а не цепочка `if job_type == ...` в цикле: тип заданий станет больше
на Stage 2, и разрастаться должен словарь, а не ветвление посреди исполнения.

Тела заданий сюда не переезжают. `execute_legacy_import` остаётся там же, где был, —
он принимает сессию, хранилище и настройки аргументами, и это ровно то, что нужно
и воркеру, и тесту, выполняющему импорт явно.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.domain import JobType
from app.models import Job
from app.services.cad_mask_ifc_job import execute_cad_mask_ifc
from app.services.cad_model_ifc_job import execute_cad_model_ifc
from app.services.doc_questions import execute_doc_questions_search
from app.services.job_runner import execute_legacy_import, execute_pdf_geometry_extract
from app.services.plan_alignments import execute_plan_align
from app.services.sheet_passports import execute_sheet_passport_extract
from app.services.sheet_registers import execute_sheet_register_extract
from app.services.tender_base_auto import execute_release
from app.storage.base import ObjectStorage
from app.worker.monolith_report import execute_monolith_report
from app.worker.project_volumes import execute_project_volumes

JobHandler = Callable[[AsyncSession, Job, ObjectStorage, Settings], Awaitable[Job]]


async def _legacy_import(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    return await execute_legacy_import(session, job, storage=storage, settings=settings)


async def _pdf_geometry_extract(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    return await execute_pdf_geometry_extract(session, job, storage=storage, settings=settings)


async def _sheet_passport_extract(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    return await execute_sheet_passport_extract(session, job, storage=storage, settings=settings)


async def _doc_questions_search(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    return await execute_doc_questions_search(session, job, storage=storage, settings=settings)


async def _sheet_register_extract(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    return await execute_sheet_register_extract(session, job, storage=storage, settings=settings)


async def _plan_align(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    return await execute_plan_align(session, job, storage=storage, settings=settings)


HANDLERS: dict[JobType, JobHandler] = {
    JobType.LEGACY_IMPORT: _legacy_import,
    JobType.PDF_GEOMETRY_EXTRACT: _pdf_geometry_extract,
    JobType.SHEET_PASSPORT_EXTRACT: _sheet_passport_extract,
    JobType.DOC_QUESTIONS_SEARCH: _doc_questions_search,
    JobType.SHEET_REGISTER_EXTRACT: _sheet_register_extract,
    JobType.PLAN_ALIGN: _plan_align,
    JobType.TENDER_BASE_RELEASE: execute_release,
    JobType.PROJECT_VOLUMES: execute_project_volumes,
    JobType.CAD_MODEL_IFC: execute_cad_model_ifc,
    JobType.CAD_MONOLITH_SOURCE: execute_monolith_report,
    JobType.CAD_MASK_IFC: execute_cad_mask_ifc,
}


def supported_types() -> list[str]:
    """Типы, которые этот процесс берётся исполнять."""
    return [job_type.value for job_type in HANDLERS]


def handler_for(job_type: JobType) -> JobHandler | None:
    return HANDLERS.get(job_type)
