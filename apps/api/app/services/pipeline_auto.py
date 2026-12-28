"""Автозапуск после загрузки файлов: у пилотных проектов (S0-A) и у всех (ADR-0075).

Пилот (`PIPELINE_AUTO`): загрузка -> паспорта -> ответы на вопросы и CAD листов-планов. Все
проекты (`PIPELINE_AUTO_SCOPE=all`, пространства с флагом `cad.export`): загрузка -> паспорта новых
файлов -> CAD планов АР, и только у версий файлов, загруженных после `PIPELINE_AUTO_SINCE`.
Проект пилота живёт по правилам пилота, проект пилота ИИ (`CAD_AI_LOOP`) в режим «все» не входит:
там за преобразованием сами идут платные вызовы.

Хуки вызываются из исполнителей в транзакции записи успеха родительского задания, как
`cad_walls.enqueue_after_convert`. Постановка идёт сервисом от системы (без пользователя), любая
ошибка постановки родителя не роняет. Масштаб листа определяет только движок (`auto_scale`,
ADR-0045): сервис масштаб не читает и не вычисляет. Дубли отсекают сами функции постановки
(активное задание проекта, ключ идемпотентности) и проверка существующих преобразований листа.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Collection
from datetime import datetime
from typing import Final

from pydantic import ValidationError
from sqlalchemy import Text, cast, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.pipeline_auto import PipelineAutoPilot
from app.core.config import Settings
from app.core.logging import get_logger
from app.domain import AUTO_START_KEY, GeometryStatus, JobStatus, JobType
from app.errors import DomainError
from app.models import Document, DocumentRevision, Job, Project, SheetPassport
from app.services import ai_loop, cad_pipeline, cad_summary, doc_questions, feature_flags
from app.services import cad as cad_service
from app.services.consistency.dictionaries import SheetKind
from app.services.document_sections import SectionId

log = get_logger(__name__)

# Разделы, планы которых сами уходят в расчёт. Том КР строится целиком (`cad_monolith`), а не по
# листам, планы ИОС нужны трассам - их запускает человек.
AUTO_SECTIONS: Final[frozenset[SectionId]] = frozenset({"ar"})
_ACTIVE: Final = (JobStatus.QUEUED, JobStatus.RUNNING)
_LIMIT_LOCK: Final = "pipeline_auto.limit"


def pilot(settings: Settings) -> PipelineAutoPilot | None:
    """Пилот из настройки; пусто - выключено, невалидный JSON - выключено и ошибка в журнале."""
    if not settings.pipeline_auto.strip():
        return None
    try:
        return PipelineAutoPilot.model_validate_json(settings.pipeline_auto)
    except ValidationError:
        log.error("pipeline_auto_pilot_invalid")
        return None


def enabled_for(project_id: uuid.UUID | None, settings: Settings) -> bool:
    if project_id is None:
        return False
    current = pilot(settings)
    return current is not None and project_id in current.project_ids


async def _project_of(session: AsyncSession, job: Job, settings: Settings) -> Project | None:
    if not enabled_for(job.project_id, settings) or job.project_id is None:
        return None
    return await session.get(Project, job.project_id)


async def after_revision_ready(session: AsyncSession, job: Job, settings: Settings) -> None:
    """Успех геометрии PDF или импорта пакета: ставит разбор паспортов листов проекта."""
    from app.services import sheet_passports  # позже верхнего уровня: цикл с sheet_passports

    project = await _project_of(session, job, settings)
    if project is None:
        await _new_revision_ready(session, job, settings)
        return
    # Разбор паспортов один на пачку загрузок: ставит его последнее завершившееся задание загрузки.
    pending = await session.scalar(
        select(Job.id)
        .where(
            Job.project_id == job.project_id,
            Job.id != job.id,
            Job.job_type.in_((JobType.LEGACY_IMPORT, JobType.PDF_GEOMETRY_EXTRACT)),
            Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
        )
        .limit(1)
    )
    if pending is not None:
        return
    try:
        async with session.begin_nested():
            await sheet_passports.schedule_extract(session, project=project)
    except (DomainError, SQLAlchemyError):
        log.warning("pipeline_auto_passports_failed", job_id=str(job.id))


async def after_passports(session: AsyncSession, job: Job, settings: Settings) -> None:
    """Успех паспортов: поиск ответов на вопросы и CAD листов-планов (в пределах лимита)."""
    project = await _project_of(session, job, settings)
    current = pilot(settings)
    if project is None or current is None:
        await _new_passports_ready(session, job, settings)
        return
    try:
        async with session.begin_nested():
            await doc_questions.schedule_search(session, project=project)
    except (DomainError, SQLAlchemyError):
        log.warning("pipeline_auto_search_failed", job_id=str(job.id))
    try:
        await _schedule_cad(session, job, project, settings, current.max_cad_sheets_per_project)
    except (DomainError, SQLAlchemyError):
        log.warning("pipeline_auto_cad_failed", job_id=str(job.id))


def _pages_of(payload: dict[str, object]) -> list[int]:
    params = payload.get("params")
    pages = params.get("pages") if isinstance(params, dict) else None
    return [page for page in pages if type(page) is int] if isinstance(pages, list) else []


async def _schedule_cad(
    session: AsyncSession, job: Job, project: Project, settings: Settings, limit: int
) -> None:
    payloads = list(
        await session.scalars(
            select(Job.payload).where(
                Job.job_type == JobType.CAD_PDF_CONVERT, Job.project_id == project.id
            )
        )
    )
    budget = limit - len(payloads)
    if budget <= 0:
        return
    done = {
        (str(payload.get("revision_id")), page)
        for payload in payloads
        for page in _pages_of(payload)
    }
    from app.services import sheet_passports  # позже верхнего уровня: цикл с sheet_passports

    revisions = await sheet_passports.latest_pdf_revisions(session, project_id=project.id)
    for revision in revisions:
        if budget <= 0:
            return
        pages = await _plan_pages(session, revision)
        for page in pages:
            if budget <= 0:
                return
            if (str(revision.id), page) in done:
                continue
            try:
                async with session.begin_nested():
                    await cad_service.schedule_convert(
                        session,
                        project=project,
                        revision=revision,
                        pages=[page],
                        settings=settings,
                        auto_scale=True,
                    )
            except (DomainError, SQLAlchemyError):
                log.warning("pipeline_auto_convert_failed", job_id=str(job.id), page_index=page)
                continue
            budget -= 1


async def _plan_pages(session: AsyncSession, revision: DocumentRevision) -> list[int]:
    """Страницы с паспортом `floor_plan` (не отклонённым), по номеру."""
    rows = await session.scalars(
        select(SheetPassport.page_index)
        .where(
            SheetPassport.revision_id == revision.id,
            SheetPassport.sheet_kind == SheetKind.FLOOR_PLAN.value,
            SheetPassport.status != "rejected",
        )
        .order_by(SheetPassport.page_index)
    )
    return [int(page) for page in rows]


# --------------------------------------------------------------------------- все проекты


async def auto_since(
    session: AsyncSession, project: Project, settings: Settings
) -> datetime | None:
    """Порог загрузки, с которого листы проекта считаются сами; `None` - режим «все» не для него."""
    if settings.pipeline_auto_scope != "all":
        return None
    since = settings.pipeline_auto_since
    if since is None:
        log.error("pipeline_auto_since_missing")
        return None
    if enabled_for(project.id, settings) or ai_loop.pilot_for_project(project.id, settings):
        return None
    flags = await feature_flags.evaluate_all(
        session, settings, feature_flags.EvaluationContext(workspace_id=project.workspace_id)
    )
    return since if flags["cad.export"].value else None


async def _new_revision_ready(session: AsyncSession, job: Job, settings: Settings) -> None:
    """Готова геометрия новой версии файла: ставит разбор паспортов новых файлов проекта.

    Остальные загрузки не ждём: разбор встаёт в очередь за ними и прочитает всё, что к его началу
    загружено, а отказ последнего файла пачки остальные не остановит. Импорт пакета сам ставит
    геометрию нового PDF, поэтому отдельно не учитывается.
    """
    from app.services import sheet_passports  # цикл с sheet_passports

    if settings.pipeline_auto_scope != "all" or job.job_type is not JobType.PDF_GEOMETRY_EXTRACT:
        return
    if job.project_id is None:
        return
    project = await session.get(Project, job.project_id)
    if project is None or (since := await auto_since(session, project, settings)) is None:
        return
    try:
        async with session.begin_nested():
            revision = await session.get(
                DocumentRevision, uuid.UUID(str(job.payload.get("revision_id")))
            )
            if revision is not None and revision.created_at >= since:
                await sheet_passports.schedule_extract(
                    session, project=project, created_since=since
                )
    except (DomainError, SQLAlchemyError, ValueError):
        log.warning("pipeline_auto_passports_failed", job_id=str(job.id))


async def _new_passports_ready(session: AsyncSession, job: Job, settings: Settings) -> None:
    """Паспорта разобраны: ставит расчёт планов новых файлов в пределах лимитов."""
    from app.services import sheet_passports  # цикл с sheet_passports

    if settings.pipeline_auto_scope != "all" or job.project_id is None:
        return
    project = await session.get(Project, job.project_id)
    if project is None or (since := await auto_since(session, project, settings)) is None:
        return
    try:
        async with session.begin_nested():
            # Та же блокировка, что у `schedule_extract`: файл, готовый во время этого разбора,
            # видит либо он сам (новое задание), либо этот запрос.
            await session.execute(
                select(Project.id).where(Project.id == project.id).with_for_update()
            )
            if await _missed_revision(session, job, since):
                await sheet_passports.schedule_extract(
                    session, project=project, created_since=since
                )
    except (DomainError, SQLAlchemyError):
        log.warning("pipeline_auto_passports_failed", job_id=str(job.id))
    try:
        async with session.begin_nested():
            await _start_new_plans(session, job, project, settings, since)
    except (DomainError, SQLAlchemyError):
        log.warning("pipeline_auto_cad_failed", job_id=str(job.id))


async def _missed_revision(session: AsyncSession, job: Job, since: datetime) -> bool:
    """Есть новый файл, листы которого появились уже во время этого разбора паспортов.

    Сравнивается конец его геометрии, а не время загрузки: `created_at` ревизии - начало
    транзакции приёма, у большого файла оно на минуты раньше. Повтор без паспортов не
    зацикливается: следующий разбор начнётся уже после этой геометрии.
    """
    if job.started_at is None:
        return False
    parsed = select(SheetPassport.id).where(SheetPassport.revision_id == DocumentRevision.id)
    geometry = select(Job.id).where(
        Job.project_id == job.project_id,
        Job.job_type == JobType.PDF_GEOMETRY_EXTRACT,
        Job.payload["revision_id"].astext == cast(DocumentRevision.id, Text),
        Job.finished_at > job.started_at,
    )
    found = await session.scalar(
        select(DocumentRevision.id)
        .join(Document, Document.id == DocumentRevision.document_id)
        .where(
            Document.project_id == job.project_id,
            DocumentRevision.created_at >= since,
            DocumentRevision.geometry_status == GeometryStatus.READY,
            geometry.exists(),
            ~parsed.exists(),
        )
        .limit(1)
    )
    return found is not None


async def _start_new_plans(
    session: AsyncSession, job: Job, project: Project, settings: Settings, since: datetime
) -> None:
    revisions = await _new_revisions(session, project, since)
    if not revisions:
        return
    # Два проекта одного пространства не должны одновременно насчитать один и тот же остаток.
    lock = f"{_LIMIT_LOCK}:{project.workspace_id}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock, 0))))
    budget = await _free_slots(session, project, settings)
    started = await _converted_pages(session, project, [item.id for item in revisions])
    sheets = await cad_pipeline.load_sheets(session, revision_ids=[item.id for item in revisions])
    left = 0
    for revision in revisions:
        plans = cad_pipeline.plan_pages_of(
            sheets.rows.get(revision.id, []),
            sheets.stamp_titles,
            sheets.passports.get(revision.id, {}),
        )
        for page in sorted(plans):
            if (str(revision.id), page) in started:
                continue
            if budget <= 0:
                left += 1
                continue
            try:
                async with session.begin_nested():
                    await cad_service.schedule_convert(
                        session,
                        project=project,
                        revision=revision,
                        pages=[page],
                        settings=settings,
                        auto_scale=True,
                        auto_start=True,
                    )
            except (DomainError, SQLAlchemyError):
                log.warning("pipeline_auto_convert_failed", job_id=str(job.id), page_index=page)
                continue
            budget -= 1
    if left:
        log.info("pipeline_auto_limit_reached", project_id=str(project.id), sheets_left=left)


async def _new_revisions(
    session: AsyncSession, project: Project, since: datetime
) -> list[DocumentRevision]:
    """Последние версии томов АР, загруженные после порога, с готовыми листами, по имени файла."""
    from app.services import sheet_passports  # цикл с sheet_passports

    openable = {
        item.revision_id
        for item in await cad_summary._latest_openable(session, project_ids=[project.id])
        if item.section in AUTO_SECTIONS
    }
    latest = await sheet_passports.latest_pdf_revisions(session, project_id=project.id)
    return [item for item in latest if item.id in openable and item.created_at >= since]


async def _free_slots(session: AsyncSession, project: Project, settings: Settings) -> int:
    """Сколько ещё листов можно поставить: меньший из остатков проекта и пространства."""
    rows = await session.execute(
        select(Job.project_id, func.count())
        .where(
            Job.workspace_id == project.workspace_id,
            Job.job_type == JobType.CAD_PDF_CONVERT,
            Job.status.in_(_ACTIVE),
            Job.payload[AUTO_START_KEY].astext == "true",
        )
        .group_by(Job.project_id)
    )
    active: Counter[uuid.UUID | None] = Counter(dict(rows.tuples().all()))
    return min(
        settings.pipeline_auto_max_sheets_per_project - active[project.id],
        settings.pipeline_auto_max_sheets_per_workspace - active.total(),
    )


async def _converted_pages(
    session: AsyncSession, project: Project, revision_ids: Collection[uuid.UUID]
) -> set[tuple[str, int]]:
    """Листы, которые уже запускали: статус не важен, упавший и отменённый сам не повторяется."""
    revision = Job.payload["revision_id"].astext
    rows = await session.execute(
        select(revision, Job.payload["params"]["pages"]).where(
            Job.project_id == project.id,
            Job.job_type == JobType.CAD_PDF_CONVERT,
            revision.in_([str(item) for item in revision_ids]),
        )
    )
    return {
        (revision_id, page)
        for revision_id, pages in rows.tuples()
        if isinstance(pages, list)
        for page in pages
        if type(page) is int
    }
