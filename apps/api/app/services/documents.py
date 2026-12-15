"""Сервис документов, ревизий, листов и областей.

Все выборки идут от проекта вниз по цепочке владения, поэтому обратиться к чужому документу
по прямому идентификатору нельзя: запрос всё равно проверит рабочее пространство.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import DocumentKind, GeometryStatus, ProcessingStatus
from app.models import (
    Document,
    DocumentRevision,
    PageGeometry,
    Project,
    RecognitionArtifact,
    Region,
    Sheet,
    SheetPassport,
)
from app.services.calc.adapters.recognized import is_stamp_placeholder, parse_stamp


@dataclass(frozen=True, slots=True)
class SheetWithCount:
    sheet: Sheet
    region_count: int


@dataclass(frozen=True, slots=True)
class SheetScope:
    """Лист вместе со всей цепочкой владения.

    Одним запросом: отчёт обязан назвать проект, документ и ревизию, а четыре обращения
    ради четырёх имён — тот же N+1, только развёрнутый вручную.
    """

    project: Project
    document: Document
    revision: DocumentRevision
    sheet: Sheet


@dataclass(frozen=True, slots=True)
class RevisionWithCount:
    """Ревизия со счётчиком листов.

    Листы — предусловие открытия рабочей области: документ без них нечего показывать.
    Счётчик едет вместе со списком ревизий, иначе клиенту пришлось бы запрашивать листы
    каждой ревизии по очереди только ради того, чтобы нарисовать кнопку «Открыть».
    """

    revision: DocumentRevision
    sheet_count: int


# --------------------------------------------------------------------------- документы


async def create_document(
    session: AsyncSession,
    *,
    project: Project,
    display_name: str,
    document_kind: DocumentKind,
    discipline: str | None = None,
) -> Document:
    document = Document(
        project_id=project.id,
        display_name=display_name,
        document_kind=document_kind,
        discipline=discipline,
    )
    session.add(document)
    await session.flush()
    await session.refresh(document)
    return document


async def get_document(
    session: AsyncSession, *, workspace_id: uuid.UUID, document_id: uuid.UUID
) -> Document | None:
    query = (
        select(Document)
        .join(Project, Document.project_id == Project.id)
        .where(Document.id == document_id, Project.workspace_id == workspace_id)
    )
    result = await session.execute(query)
    return result.scalar_one_or_none()


async def list_documents(
    session: AsyncSession, *, project_id: uuid.UUID, limit: int, offset: int
) -> list[Document]:
    query = (
        select(Document)
        .where(Document.project_id == project_id)
        .order_by(Document.created_at.asc())
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(query)
    return list(result.scalars().all())


async def count_documents(session: AsyncSession, *, project_id: uuid.UUID) -> int:
    result = await session.execute(
        select(func.count()).select_from(Document).where(Document.project_id == project_id)
    )
    return int(result.scalar_one())


async def update_document_calc_scope(
    session: AsyncSession, *, document: Document, include_in_calc: bool | None
) -> Document:
    """Обновляет ручное переопределение участия документа в расчёте."""
    document.include_in_calc_override = include_in_calc
    await session.flush()
    await session.refresh(document)
    return document


# --------------------------------------------------------------------------- ревизии


async def create_revision(
    session: AsyncSession,
    *,
    document: Document,
    revision_id: uuid.UUID,
    source_filename: str,
    source_mime: str,
    source_size: int,
    source_sha256: str,
    storage_key: str,
    processing_status: ProcessingStatus,
    revision_label: str | None = None,
    source_metadata: dict[str, object] | None = None,
    geometry_status: GeometryStatus = GeometryStatus.NOT_APPLICABLE,
) -> DocumentRevision:
    """Создаёт неизменяемую ревизию.

    Идентификатор передаётся снаружи: ключ объекта в хранилище строится из него ещё
    до записи в базу, иначе файл пришлось бы перекладывать после вставки.
    """
    revision = DocumentRevision(
        id=revision_id,
        document_id=document.id,
        revision_label=revision_label,
        source_filename=source_filename,
        source_mime=source_mime,
        source_size=source_size,
        source_sha256=source_sha256,
        storage_key=storage_key,
        processing_status=processing_status,
        geometry_status=geometry_status,
        source_metadata=dict(source_metadata or {}),
    )
    session.add(revision)
    await session.flush()
    await session.refresh(revision)
    return revision


async def get_revision(
    session: AsyncSession, *, workspace_id: uuid.UUID, revision_id: uuid.UUID
) -> DocumentRevision | None:
    query = (
        select(DocumentRevision)
        .join(Document, DocumentRevision.document_id == Document.id)
        .join(Project, Document.project_id == Project.id)
        .where(DocumentRevision.id == revision_id, Project.workspace_id == workspace_id)
    )
    result = await session.execute(query)
    return result.scalar_one_or_none()


async def find_revision_by_hash(
    session: AsyncSession, *, document_id: uuid.UUID, source_sha256: str
) -> DocumentRevision | None:
    """Тот же файл в том же документе — та же ревизия. Основа идемпотентности загрузки."""
    query = select(DocumentRevision).where(
        DocumentRevision.document_id == document_id,
        DocumentRevision.source_sha256 == source_sha256,
    )
    result = await session.execute(query)
    return result.scalar_one_or_none()


async def list_revisions(
    session: AsyncSession, *, document_id: uuid.UUID, limit: int, offset: int
) -> list[RevisionWithCount]:
    """Ревизии со счётчиком листов, от старой к новой.

    Порядок — часть контракта, а не подробность выборки: клиент выбирает «последнюю
    открываемую ревизию» и обязан опираться на гарантию, а не на случайный порядок.
    Вторичная сортировка по идентификатору делает результат однозначным и тогда, когда
    две ревизии созданы в одну миллисекунду.
    """
    sheet_count = (
        select(func.count(Sheet.id))
        .where(Sheet.revision_id == DocumentRevision.id)
        .correlate(DocumentRevision)
        .scalar_subquery()
    )
    query = (
        select(DocumentRevision, sheet_count)
        .where(DocumentRevision.document_id == document_id)
        .order_by(DocumentRevision.created_at.asc(), DocumentRevision.id.asc())
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(query)
    return [
        RevisionWithCount(revision=revision, sheet_count=count) for revision, count in result.all()
    ]


async def list_project_revisions(
    session: AsyncSession, *, project_id: uuid.UUID
) -> list[RevisionWithCount]:
    """Ревизии всех документов проекта одним запросом, со счётчиком листов.

    Заменяет N запросов `list_revisions` по одному на документ. Порядок — по документу,
    внутри документа от старой ревизии к новой, как и в `list_revisions`. Предохранитель
    ограничивает выдачу на случай аномально большого проекта.
    """
    sheet_count = (
        select(func.count(Sheet.id))
        .where(Sheet.revision_id == DocumentRevision.id)
        .correlate(DocumentRevision)
        .scalar_subquery()
    )
    query = (
        select(DocumentRevision, sheet_count)
        .join(Document, DocumentRevision.document_id == Document.id)
        .where(Document.project_id == project_id)
        .order_by(
            DocumentRevision.document_id.asc(),
            DocumentRevision.created_at.asc(),
            DocumentRevision.id.asc(),
        )
        .limit(5000)
    )
    result = await session.execute(query)
    return [
        RevisionWithCount(revision=revision, sheet_count=count) for revision, count in result.all()
    ]


async def count_revisions(session: AsyncSession, *, document_id: uuid.UUID) -> int:
    result = await session.execute(
        select(func.count())
        .select_from(DocumentRevision)
        .where(DocumentRevision.document_id == document_id)
    )
    return int(result.scalar_one())


async def set_processing_status(
    session: AsyncSession,
    *,
    revision: DocumentRevision,
    status: ProcessingStatus,
    error_code: str | None = None,
) -> DocumentRevision:
    """Единственное допустимое изменение ревизии: ход её обработки (ADR-0003)."""
    revision.processing_status = status
    revision.processing_error_code = error_code
    await session.flush()
    return revision


# --------------------------------------------------------------------------- артефакты


async def list_artifacts(
    session: AsyncSession, *, revision_id: uuid.UUID
) -> list[RecognitionArtifact]:
    query = (
        select(RecognitionArtifact)
        .where(RecognitionArtifact.revision_id == revision_id)
        .order_by(RecognitionArtifact.created_at.asc())
    )
    result = await session.execute(query)
    return list(result.scalars().all())


# --------------------------------------------------------------------------- листы


async def list_sheets(
    session: AsyncSession, *, revision_id: uuid.UUID, limit: int, offset: int
) -> list[SheetWithCount]:
    """Листы со счётчиком областей — одним запросом, без обхода связей по каждому листу."""
    region_count = (
        select(func.count(Region.id))
        .where(Region.sheet_id == Sheet.id)
        .correlate(Sheet)
        .scalar_subquery()
    )
    query = (
        select(Sheet, region_count)
        .where(Sheet.revision_id == revision_id)
        .order_by(Sheet.page_index.asc())
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(query)
    return [SheetWithCount(sheet=sheet, region_count=count) for sheet, count in result.all()]


async def sheet_titles(
    session: AsyncSession, *, sheet_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Названия листов: штамп распознавалки, а без него — название из паспорта листа.

    Штамп: один запрос на все листы страницы выборки; берётся первая по порядку область листа,
    где есть строка штампа. Для листов, у которых названия из штампа нет, одним дополнительным
    запросом берётся `SheetPassport.title` (связь по ревизии и странице); пустое название и
    заглушка «Не указано» не берутся. Штамп приоритетнее паспорта; нет ни того ни другого —
    листа в результате нет.
    """
    if not sheet_ids:
        return {}
    query = (
        select(Region.sheet_id, Region.raw_content_md)
        .where(Region.sheet_id.in_(sheet_ids), Region.raw_content_md.contains("**Stamp:**"))
        .distinct(Region.sheet_id)
        .order_by(Region.sheet_id, Region.ordinal.asc().nulls_last(), Region.id)
    )
    titles: dict[uuid.UUID, str] = {}
    for sheet_id, text in (await session.execute(query)).all():
        stamp = parse_stamp(text or "")
        if stamp is not None and stamp.name is not None:
            name = stamp.name.value.strip()
            if name:
                titles[sheet_id] = name

    missing = [sheet_id for sheet_id in sheet_ids if sheet_id not in titles]
    if not missing:
        return titles
    fallback = (
        select(Sheet.id, SheetPassport.title)
        .join(
            SheetPassport,
            (SheetPassport.revision_id == Sheet.revision_id)
            & (SheetPassport.page_index == Sheet.page_index),
        )
        .where(Sheet.id.in_(missing), SheetPassport.title.is_not(None))
    )
    for sheet_id, passport_title in (await session.execute(fallback)).all():
        name = (passport_title or "").strip()
        if name and not is_stamp_placeholder(name):
            titles[sheet_id] = name
    return titles


async def count_sheets(session: AsyncSession, *, revision_id: uuid.UUID) -> int:
    result = await session.execute(
        select(func.count()).select_from(Sheet).where(Sheet.revision_id == revision_id)
    )
    return int(result.scalar_one())


async def get_sheet_scope(
    session: AsyncSession, *, workspace_id: uuid.UUID, sheet_id: uuid.UUID
) -> SheetScope | None:
    """Лист и всё, чему он принадлежит. Чужое пространство сюда не попадает."""
    query = (
        select(Project, Document, DocumentRevision, Sheet)
        .join(Document, Document.project_id == Project.id)
        .join(DocumentRevision, DocumentRevision.document_id == Document.id)
        .join(Sheet, Sheet.revision_id == DocumentRevision.id)
        .where(Sheet.id == sheet_id, Project.workspace_id == workspace_id)
    )
    row = (await session.execute(query)).first()
    if row is None:
        return None

    project, document, revision, sheet = row
    return SheetScope(project=project, document=document, revision=revision, sheet=sheet)


async def get_sheet(
    session: AsyncSession, *, workspace_id: uuid.UUID, sheet_id: uuid.UUID
) -> Sheet | None:
    query = (
        select(Sheet)
        .join(DocumentRevision, Sheet.revision_id == DocumentRevision.id)
        .join(Document, DocumentRevision.document_id == Document.id)
        .join(Project, Document.project_id == Project.id)
        .where(Sheet.id == sheet_id, Project.workspace_id == workspace_id)
    )
    result = await session.execute(query)
    return result.scalar_one_or_none()


# --------------------------------------------------------------------------- области


async def list_regions(
    session: AsyncSession,
    *,
    sheet_id: uuid.UUID,
    limit: int,
    offset: int,
    block_type: str | None = None,
    recognition_status: str | None = None,
) -> list[Region]:
    query = select(Region).where(Region.sheet_id == sheet_id)
    if block_type:
        query = query.where(Region.block_type == block_type)
    if recognition_status:
        query = query.where(Region.recognition_status == recognition_status)
    query = query.order_by(Region.ordinal.asc().nullslast(), Region.external_block_id.asc())
    result = await session.execute(query.limit(limit).offset(offset))
    return list(result.scalars().all())


async def count_regions(
    session: AsyncSession,
    *,
    sheet_id: uuid.UUID,
    block_type: str | None = None,
    recognition_status: str | None = None,
) -> int:
    query = select(func.count()).select_from(Region).where(Region.sheet_id == sheet_id)
    if block_type:
        query = query.where(Region.block_type == block_type)
    if recognition_status:
        query = query.where(Region.recognition_status == recognition_status)
    result = await session.execute(query)
    return int(result.scalar_one())


async def get_page_geometry(
    session: AsyncSession, *, workspace_id: uuid.UUID, sheet_id: uuid.UUID
) -> PageGeometry | None:
    """Каноническая геометрия листа внутри своего пространства.

    Тот же путь владения, что и у листа: чужое не находится, а не запрещается — 404
    вместо 403, иначе ответ подтверждал бы существование объекта.
    """
    query = (
        select(PageGeometry)
        .join(Sheet, PageGeometry.sheet_id == Sheet.id)
        .join(DocumentRevision, Sheet.revision_id == DocumentRevision.id)
        .join(Document, DocumentRevision.document_id == Document.id)
        .join(Project, Document.project_id == Project.id)
        .where(PageGeometry.sheet_id == sheet_id, Project.workspace_id == workspace_id)
    )
    result = await session.execute(query)
    return result.scalar_one_or_none()
