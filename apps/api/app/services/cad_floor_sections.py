"""Подписи разрезов для прежних публикаций КР. Только для контроля на PDF."""

import hashlib
from dataclasses import replace
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.cad_monolith import MonolithSectionFile
from app.contracts.cad_slab_preview import CadMaskSourceRead, CadSlabPreviewRead
from app.errors import DomainError, ErrorCode
from app.models import Project
from app.services.cad_mask_site import Projection
from app.services.cad_slab_preview import Digest, _bytes
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

MAX_BYTES = 2 * 1024 * 1024


class SectionFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal["floor_sections.v1"] = "floor_sections.v1"
    revision: UUID
    publication: UUID
    pdf: Digest
    masks: Digest
    sections: dict[str, MonolithSectionFile] = Field(min_length=1, max_length=512)


def key(project: Project, source: CadMaskSourceRead) -> str:
    prefix = f"workspaces/{project.workspace_id}/projects/{project.id}/cad_building3d/sections"
    return f"{prefix}/{source.revision_id}/{source.job_id}.v1.json"


async def read(
    storage: ObjectStorage, project: Project, source: CadMaskSourceRead, data: CadSlabPreviewRead
) -> SectionFile | None:
    path = key(project, source)
    try:
        try:
            stat = await storage.stat(path)
        except ObjectNotFoundError:
            return None
        raw = await _bytes(storage, path, MAX_BYTES)
        if hashlib.sha256(raw).hexdigest() != stat.metadata.get("sha256"):
            raise ValueError("Изменился файл разрезов")
        result = SectionFile.model_validate_json(raw)
        if (
            result.revision != data.revision_id
            or result.publication != source.job_id
            or result.pdf != data.source_sha256
            or result.masks != source.sha256
        ):
            raise ValueError("Другой комплект масок")
        return result
    except (ValueError, ObjectNotFoundError) as exc:
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте файл разрезов КР") from exc
    except StorageUnavailableError as exc:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc


async def supplement(
    storage: ObjectStorage,
    project: Project,
    source: CadMaskSourceRead,
    data: CadSlabPreviewRead,
    projections: dict[str, Projection],
    grid: str,
) -> None:
    views = {r.view for r in data.floors if r.grid == grid}
    if not views or any(projections[v].section is not None for v in views if v in projections):
        return
    file = await read(storage, project, source, data)
    if file and (section := file.sections.get(grid)):
        for view in views:
            if view in projections:
                projections[view] = replace(projections[view], section=section)
