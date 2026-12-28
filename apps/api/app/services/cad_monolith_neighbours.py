"""Готовые маски соседних томов КР: по ним сценарий видов подтверждает край плиты.

Берётся только текущая публикация автообводки актуальной ревизии PDF того же проекта и рабочего
пространства. Хеши взятых файлов уходят в результат задания: по ним видно, что сосед обновился.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domain import JobType
from app.errors import DomainError
from app.models import DocumentRevision, Job
from app.services import cad, cad_mask_site, cad_monolith, sheet_passports
from app.storage.base import ObjectNotFoundError, ObjectStorage

log = get_logger(__name__)


@dataclass(frozen=True)
class NeighbourMasks:
    path: Path
    revision_id: str
    job_id: str
    sha256: str

    def source(self) -> dict[str, str]:
        return {"revision_id": self.revision_id, "job_id": self.job_id, "sha256": self.sha256}


async def _published(
    session: AsyncSession, job: Job, own: DocumentRevision
) -> list[tuple[DocumentRevision, Job]]:
    if job.project_id is None or job.workspace_id is None:
        return []
    revision_key = Job.payload["revision_id"].astext
    jobs = await session.scalars(
        select(Job)
        .where(
            Job.workspace_id == job.workspace_id,
            Job.project_id == job.project_id,
            Job.job_type == JobType.CAD_MONOLITH,
        )
        .distinct(revision_key)
        .order_by(revision_key, Job.created_at.desc(), Job.id.desc())
    )
    latest = {item.payload["revision_id"]: item for item in jobs}
    found: list[tuple[DocumentRevision, Job]] = []
    for revision in await sheet_passports.latest_pdf_revisions(session, project_id=job.project_id):
        # Копия того же файла в другом документе — не сосед, а тот же том.
        if revision.document_id == own.document_id or revision.source_sha256 == own.source_sha256:
            continue
        published = await cad_monolith.published_masks(session, latest.get(str(revision.id)))
        if published is not None and published.payload.get("stage_mode") == "auto_masks":
            found.append((revision, published))
    return found


async def fetch(
    session: AsyncSession,
    storage: ObjectStorage,
    job: Job,
    revision: DocumentRevision,
    folder: Path,
) -> list[NeighbourMasks]:
    """Скачать маски соседних томов в каталог попытки. Негодный сосед пропускается, том — нет."""
    found: list[NeighbourMasks] = []
    for index, (other, published) in enumerate(await _published(session, job, revision)):
        digest = cad.current_result(published).get("monolith_pages_sha256")
        try:
            if not isinstance(digest, str):
                raise ValueError("Нет масок соседнего тома")
            raw = await cad_mask_site.auto_artifact(storage, published, other.id, digest)
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("Изменились маски соседнего тома")
        except (ValueError, ObjectNotFoundError, DomainError) as error:
            log.warning(
                "cad_monolith_neighbour_skipped",
                job_id=str(job.id),
                neighbour_job_id=str(published.id),
                reason=type(error).__name__,
            )
            continue
        path = folder / f"neighbour_{index}.json"
        await asyncio.to_thread(path.write_bytes, raw)
        found.append(NeighbourMasks(path, str(other.id), str(published.id), digest))
    return found
