"""Автозапуск после загрузки файлов: у пилотных проектов (S0-A) и у всех (ADR-0075).

Готовая геометрия нового тома КР запускает модель целиком до полистового CAD.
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
from app.domain import AUTO_START_KEY, DocumentKind, GeometryStatus, JobStatus, JobType
from app.errors import DomainError
from app.models import Document, DocumentRevision, Job, Project, Sheet, SheetPassport
from app.services import (
    ai_loop,
    cad_facades,
    cad_monolith,
    cad_pipeline,
    cad_summary,
    doc_questions,
    feature_flags,
)
from app.services import cad as cad_service
from app.services.consistency.dictionaries import SheetKind
from app.services.document_sections import (
    SectionId,
    document_section,
    is_monolith_volume,
    is_text_volume,
)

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
    return project_id is not None and _pilot_limit(project_id, settings) is not None


def _pilot_limit(project_id: uuid.UUID, settings: Settings) -> int | None:
    # При явном переводе в общий режим применяем границу новых загрузок и общий
    # бюджет очереди. Накопленный лимит старого пилота может быть давно исчерпан.
    if (
        settings.pipeline_auto_scope == "all"
        and settings.pipeline_auto_since is not None
        and ai_loop.automatic_profile(project_id, settings) is not None
    ):
        return None
    current = pilot(settings)
    if current is None or project_id not in current.project_ids:
        return None
    return current.max_cad_sheets_per_project


def _new_kr(settings: Settings) -> bool:
    return (
        settings.pipeline_auto_kr_all
        and settings.pipeline_auto_scope == "all"
        and settings.pipeline_auto_since is not None
    )


async def after_revision_ready(session: AsyncSession, job: Job, settings: Settings) -> None:
    """Каждый новый PDF получает шанс на сборку, даже при отказе последнего файла пачки."""
    from app.services import sheet_passports  # цикл с sheet_passports

    if job.project_id is None:
        return
    limit = _pilot_limit(job.project_id, settings)
    geometry = job.job_type == JobType.PDF_GEOMETRY_EXTRACT
    if limit is None and (settings.pipeline_auto_scope != "all" or not geometry):
        return
    try:
        async with session.begin_nested():
            project = await session.get(Project, job.project_id)
            if project is None or project.workspace_id != job.workspace_id:
                return
            since = None
            if limit is None:
                since = await auto_since(session, project, settings)
                if since is None and not _new_kr(settings):
                    return
            # Импорт пакета сам ставит геометрию для нового PDF. Привязка пакета
            # к уже готовой ревизии не повод строить старый том.
            if geometry:
                raw = job.payload.get("revision_id")
                revision = await session.get(DocumentRevision, uuid.UUID(str(raw))) if raw else None
                if since is not None and (revision is None or revision.created_at < since):
                    return
                if revision is not None and revision.geometry_status == GeometryStatus.READY:
                    if _new_kr(settings):
                        threshold = settings.pipeline_auto_since
                        if (
                            threshold
                            and revision.created_at >= threshold
                            and await _cad_enabled(session, project, settings)
                        ):
                            await _start_volume(session, job, project, revision, settings, None)
                    else:
                        await _start_volume(session, job, project, revision, settings, limit)
            if limit is None and since is None:
                return
    except (DomainError, SQLAlchemyError, ValueError):
        log.warning("pipeline_auto_revision_failed", job_id=str(job.id))
        return

    try:
        async with session.begin_nested():
            # Пилот разбирает паспорта один раз на пачку. В режиме all разбор
            # подхватывает и файлы, готовые во время предыдущего разбора.
            if limit is not None and await session.scalar(
                select(Job.id)
                .where(
                    Job.project_id == project.id,
                    Job.id != job.id,
                    Job.job_type.in_((JobType.LEGACY_IMPORT, JobType.PDF_GEOMETRY_EXTRACT)),
                    Job.status.in_(_ACTIVE),
                )
                .limit(1)
            ):
                return
            await sheet_passports.schedule_extract(session, project=project, created_since=since)
    except (DomainError, SQLAlchemyError):
        log.warning("pipeline_auto_passports_failed", job_id=str(job.id))


async def _cad_enabled(session: AsyncSession, project: Project, settings: Settings) -> bool:
    flags = await feature_flags.evaluate_all(
        session, settings, feature_flags.EvaluationContext(workspace_id=project.workspace_id)
    )
    return flags["cad.export"].value


async def _eligible_volume(
    session: AsyncSession, project: Project, revision: DocumentRevision
) -> bool:
    if revision.geometry_status != GeometryStatus.READY:
        return False
    document = await session.get(Document, revision.document_id)
    if (
        document is None
        or document.project_id != project.id
        or document.document_kind != DocumentKind.PDF
        or not document.include_in_calc
        or not is_monolith_volume(document.display_name)
        or is_text_volume(revision.source_filename)
    ):
        return False
    name = revision.source_filename
    if (
        name != document.display_name
        and document_section(name, document.document_kind) != "other"
        and not is_monolith_volume(name)
    ):
        return False
    return (
        await session.scalar(select(Sheet.id).where(Sheet.revision_id == revision.id).limit(1))
        is not None
    )


async def volume_project(
    session: AsyncSession, job: Job, revision: DocumentRevision, settings: Settings
) -> Project | None:
    """Повторная проверка перед исполнением и прогревом. Место уже занято при постановке."""
    if job.project_id is None:
        return None
    project = await session.get(Project, job.project_id)
    if project is None or project.workspace_id != job.workspace_id:
        return None
    limit = _pilot_limit(project.id, settings)
    if limit is None or _new_kr(settings):
        if _new_kr(settings):
            if not await _cad_enabled(session, project, settings):
                return None
            since = settings.pipeline_auto_since
        else:
            since = await auto_since(session, project, settings)
        if since is None or revision.created_at < since:
            return None
        if (
            not settings.pipeline_auto_max_sheets_per_project
            or not settings.pipeline_auto_max_sheets_per_workspace
        ):
            return None
    elif not limit or not await _cad_enabled(session, project, settings):
        return None
    if not await _eligible_volume(session, project, revision):
        return None
    try:
        await cad_monolith._check_current_revision(session, revision)
    except DomainError:
        return None
    return project


async def _pilot_slots(session: AsyncSession, project: Project, limit: int) -> int:
    """В пилоте считаются все запуски за всё время, в том числе отказы и отмены."""
    used = await session.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            Job.project_id == project.id,
            (Job.job_type == JobType.CAD_PDF_CONVERT)
            | (
                (Job.job_type == JobType.CAD_MONOLITH)
                & (Job.payload["stage_mode"].astext == "auto_masks")
            ),
        )
    )
    return limit - (used or 0)


async def _start_volume(
    session: AsyncSession,
    job: Job,
    project: Project,
    revision: DocumentRevision,
    settings: Settings,
    pilot_limit: int | None,
) -> None:
    """Только событие геометрии своего PDF. Разбор паспортов не обходит старые тома КР."""
    try:
        async with session.begin_nested():
            if not await _eligible_volume(session, project, revision):
                return
            if pilot_limit is not None and not await _cad_enabled(session, project, settings):
                return
            # Тот же порядок блокировок, что после паспортов: проект, затем лимит пространства.
            await session.execute(
                select(Project.id).where(Project.id == project.id).with_for_update()
            )
            budget = (
                await _free_slots(session, project, settings)
                if pilot_limit is None
                else await _pilot_slots(session, project, pilot_limit)
            )
            if budget <= 0:
                log.info("pipeline_auto_limit_reached", project_id=str(project.id))
                return
            await cad_monolith.schedule(
                session,
                project=project,
                revision=revision,
                page_indexes=None,
                force=False,
                settings=settings,
                stage_mode="auto_masks",
                auto_start=True,
            )
    except Exception as error:
        log.warning("pipeline_auto_monolith_failed", job_id=str(job.id), kind=type(error).__name__)


async def after_passports(session: AsyncSession, job: Job, settings: Settings) -> None:
    """Успех паспортов: поиск ответов на вопросы и CAD листов-планов (в пределах лимита)."""
    if job.project_id is None:
        return
    limit = _pilot_limit(job.project_id, settings)
    if limit is None:
        await _new_passports_ready(session, job, settings)
        return
    project = await session.get(Project, job.project_id)
    if project is None or project.workspace_id != job.workspace_id:
        return
    try:
        async with session.begin_nested():
            await doc_questions.schedule_search(session, project=project)
    except (DomainError, SQLAlchemyError):
        log.warning("pipeline_auto_search_failed", job_id=str(job.id))
    try:
        async with session.begin_nested():
            await _schedule_cad(session, job, project, settings, limit)
    except (DomainError, SQLAlchemyError):
        log.warning("pipeline_auto_cad_failed", job_id=str(job.id))


async def _schedule_cad(
    session: AsyncSession, job: Job, project: Project, settings: Settings, limit: int
) -> None:
    budget = await _pilot_slots(session, project, limit)
    if budget <= 0:
        return
    from app.services import sheet_passports  # позже верхнего уровня: цикл с sheet_passports

    revisions = await sheet_passports.latest_pdf_revisions(session, project_id=project.id)
    done = await _converted_pages(session, project, [item.id for item in revisions])
    documents = await session.execute(
        select(Document.id, Document.display_name).where(
            Document.project_id == project.id, Document.document_kind == DocumentKind.PDF
        )
    )
    kr = {key for key, name in documents if document_section(name, DocumentKind.PDF) == "kr"}
    for revision in revisions:
        if budget <= 0:
            return
        if revision.document_id in kr:
            continue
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
                        auto_start=True,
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
    if enabled_for(project.id, settings) or (
        ai_loop.pilot_for_project(project.id, settings)
        and not ai_loop.automatic_profile(project.id, settings)
    ):
        return None
    return since if await _cad_enabled(session, project, settings) else None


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


def _facade_drawing(title: str | None) -> bool:
    if not title:
        return True
    name = " ".join(title.lower().split())
    if any(word in name for word in ("пояснительн", "оглавлени", "содержани тома")):
        return False
    return (
        len(name) <= 23
        or any(c.isdigit() for c in name)
        or any(token in name for token in ("осях", "оси ", "корпус", "стилобат", "развёртк"))
    )


async def _start_facades(
    session: AsyncSession,
    project: Project,
    settings: Settings,
    revisions: list[DocumentRevision],
    budget: int,
) -> int:
    """Отбираем новые АР по паспортам. Весь том нужен для легенд и смежных схем."""
    flags = await feature_flags.evaluate_all(
        session, settings, feature_flags.EvaluationContext(workspace_id=project.workspace_id)
    )
    if not flags["cad.facades_v2"].value:
        return 0
    rows = await session.execute(
        select(SheetPassport.revision_id, SheetPassport.title).where(
            SheetPassport.project_id == project.id,
            SheetPassport.revision_id.in_([r.id for r in revisions]),
            SheetPassport.status != "rejected",
            SheetPassport.sheet_kind == SheetKind.FACADE.value,
        )
    )
    # В записках встречается единственная фраза об отделке. Штамп чертежа
    # обычно содержит оси, номер корпуса, обозначение либо короткое название.
    candidates = {revision_id for revision_id, title in rows if _facade_drawing(title)}
    count = 0
    for revision in revisions:
        if count >= budget:
            break
        if revision.id not in candidates or is_text_volume(revision.source_filename):
            continue
        latest, _ = await cad_facades.latest_jobs(
            session,
            workspace_id=project.workspace_id,
            project_id=project.id,
            revision_id=revision.id,
        )
        if latest is not None:
            continue
        job = await cad_facades.schedule(
            session, project=project, revision=revision, page_indexes=None, settings=settings
        )
        if job.status == JobStatus.QUEUED:
            job.payload = {**job.payload, AUTO_START_KEY: True}
            count += 1
    return count


async def _start_new_plans(
    session: AsyncSession, job: Job, project: Project, settings: Settings, since: datetime
) -> None:
    revisions = await _new_revisions(session, project, since)
    if not revisions:
        return
    budget = await _free_slots(session, project, settings)
    started = await _converted_pages(session, project, [item.id for item in revisions])
    sheets = await cad_pipeline.load_sheets(session, revision_ids=[item.id for item in revisions])
    if settings.pipeline_auto_facades and budget > 0:
        try:
            async with session.begin_nested():
                budget -= await _start_facades(session, project, settings, revisions, budget)
        except (DomainError, SQLAlchemyError):
            log.warning("pipeline_auto_facades_failed", project_id=str(project.id))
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
    """Один том КР или один лист АР занимает одно место. Лимит общий для двух хуков."""
    lock = f"{_LIMIT_LOCK}:{project.workspace_id}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock, 0))))
    rows = await session.execute(
        select(Job.project_id, func.count())
        .where(
            Job.workspace_id == project.workspace_id,
            Job.job_type.in_((JobType.CAD_PDF_CONVERT, JobType.CAD_MONOLITH, JobType.CAD_FACADES)),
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
