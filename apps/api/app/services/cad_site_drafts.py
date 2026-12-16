"""Проверенные CAD-исполнителем пробные сцены для замечаний на исходных листах."""

import asyncio
import hashlib
import math
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.cad_slab_preview import CadMaskSourceRead, CadSiteDraftRead
from app.models import Project
from app.services import cad_mask_site, cad_slab_preview
from app.storage.base import ObjectStorage

MAX_BYTES = 16 * 1024 * 1024


class DraftFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal["site_drafts.v1"]
    project_id: UUID
    pdf: cad_slab_preview.Digest
    register_sha256: cad_slab_preview.Digest
    drafts: list[CadSiteDraftRead] = Field(min_length=1, max_length=32)

    def bind(self, project_id: UUID, pdf: str, source: CadMaskSourceRead) -> list[CadSiteDraftRead]:
        if self.project_id != project_id or self.pdf != pdf:
            raise ValueError("Другой проект или PDF")
        pages = {s.page_index for s in source.sheets if s.has_masks}
        if len({d.key for d in self.drafts}) != len(self.drafts):
            raise ValueError("Повтор ключа сборки")
        for draft in self.drafts:
            site = draft.site
            if (
                site.revision_id != source.revision_id
                or site.job_id != source.job_id
                or site.masks_sha256 != source.sha256
                or site.reference not in site.views
                or not site.levels
                or len(site.levels) > 500
                or len({(r.slab_view, r.top_mm) for r in site.levels}) != len(site.levels)
            ):
                raise ValueError("Сборка не соответствует публикации")
            used = set()
            for row in site.levels:
                used.add(row.slab_view)
                if row.slab_view not in site.views or not site.views[row.slab_view].slabs_m:
                    raise ValueError("Нет контура плиты")
                if row.vertical_view:
                    used.add(row.vertical_view)
                    if row.vertical_view not in site.views:
                        raise ValueError("Нет вида вертикалей")
                if row.vertical_top_mm is not None and (
                    not row.vertical_view
                    or not row.thickness_mm
                    or row.vertical_top_mm <= row.top_mm
                ):
                    raise ValueError("Неверная связь уровней")
            if used != site.views.keys() or any(int(v.split(".")[0]) not in pages for v in used):
                raise ValueError("Нет маски на исходном листе")
            probes = site.trial.views if site.trial else {}
            if probes.keys() - used:
                raise ValueError("Зоны от другого вида")
            for key, view in site.views.items():
                parts = view.slabs_m + view.verticals_m
                probe = probes.get(key)
                if probe:
                    if probe.supports or probe.spans_mm:
                        raise ValueError("Независимые пробы опор не входят в сборку")
                    for patch in probe.patches:
                        if (patch.source == "surface") != (patch.thickness_mm is None) or (
                            patch.thickness_mm is not None and not 0 < patch.thickness_mm <= 10000
                        ):
                            raise ValueError("Неверная толщина участка")
                        parts.extend(patch.parts_m)
                if not 0 <= view.residual_mm <= 25:
                    raise ValueError("Проверьте оси")
                for part in parts:
                    if not part:
                        raise ValueError("Нет внешнего кольца")
                    for ring in part:
                        if len(ring) < 4 or not math.isfinite(cad_slab_preview._area(ring)):
                            raise ValueError("Неверный контур")
        return self.drafts


def key(project: Project, source: CadMaskSourceRead) -> str:
    return cad_mask_site.layout_key(project, source.revision_id, source.job_id) + ".drafts.v1"


async def read(
    storage: ObjectStorage, project: Project, pdf: str, source: CadMaskSourceRead
) -> list[CadSiteDraftRead]:
    path = key(project, source)
    stat = await storage.stat(path)
    raw = await cad_slab_preview._bytes(storage, path, MAX_BYTES)

    def parse() -> list[CadSiteDraftRead]:
        if hashlib.sha256(raw).hexdigest() != stat.metadata.get("sha256"):
            raise ValueError("Повреждена пробная сборка")
        return DraftFile.model_validate_json(raw).bind(project.id, pdf, source)

    return await asyncio.to_thread(parse)
