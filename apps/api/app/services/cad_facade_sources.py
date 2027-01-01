"""Действующие источники для автоматической привязки фасадов и высот окон."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import DocumentKind
from app.models import Document, DocumentRevision
from app.services.document_sections import effective_include_in_calc


async def latest_included_revisions(session: AsyncSession, project_id: UUID) -> list[UUID]:
    """Последние ревизии включённых PDF, даже если на новой ещё нет результатов разбора."""
    rows = await session.execute(
        select(
            DocumentRevision.id,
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
    return [
        revision_id
        for revision_id, name, kind, override in rows
        if effective_include_in_calc(name, kind, override)
    ]
