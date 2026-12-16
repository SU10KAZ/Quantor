"""Отдельный вариант общей сцены. Источник высот — только текущий комплект КР."""

import hashlib
import math
import re
from collections.abc import Iterable
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_slab_preview import CadMaskSiteRead, CadSiteProbeRead, CadSiteTrialRead
from app.models import Project, Region, Sheet
from app.services import cad_floor_text, cad_mask_site, cad_slab_preview
from app.storage.base import ObjectStorage

MAX_BYTES = 16 * 1024 * 1024


class TrialFile(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    version: Literal["site_trial.v1"] = "site_trial.v1"
    revision: UUID
    publication: UUID
    pdf: cad_slab_preview.Digest
    masks: cad_slab_preview.Digest
    layout: cad_slab_preview.Digest
    inputs: cad_slab_preview.Digest
    views: dict[cad_slab_preview.ViewKey, CadSiteProbeRead]

    def bind(self, site: CadMaskSiteRead, layout: cad_mask_site.SiteLayout) -> CadSiteTrialRead:
        if (
            self.revision != site.revision_id
            or self.publication != site.job_id
            or self.pdf != layout.pdf
            or self.masks != layout.masks
            or self.masks != site.masks_sha256
            or self.layout != layout_digest(layout)
            or site.levels != layout.levels
            or site.reference != layout.reference
            or not self.views
            or self.views.keys() - site.views.keys()
        ):
            raise ValueError("Проба не соответствует схеме КР")
        for key, view in self.views.items():
            if view.patches and not site.views[key].slabs_m:
                raise ValueError("Нет исходной плиты")
            if view.supports and (not site.views[key].verticals_m or not view.spans_mm):
                raise ValueError("Нет привязки вертикалей")
            if len({s.id for s in view.supports}) != len(view.supports):
                raise ValueError("Повтор вертикали")
            for support in view.supports:
                if (
                    support.peer is not None
                    and (support.peer == key or support.peer not in site.views)
                ) or not all(0 <= v <= 1 for v in (support.overlap, support.above, support.below)):
                    raise ValueError("Неверная сверка вертикали")
            for patch in view.patches:
                if (patch.source == "surface") != (patch.thickness_mm is None) or (
                    patch.thickness_mm is not None and not 0 < patch.thickness_mm <= 10000
                ):
                    raise ValueError("Неверная толщина зоны")
            if view.spans_mm and (
                len(view.spans_mm) != len(site.views[key].verticals_m) + len(view.supports)
                or any(pair and pair[0] >= pair[1] for pair in view.spans_mm)
            ):
                raise ValueError("Неверные отметки вертикалей")
            for parts in [p.parts_m for p in view.patches] + [s.parts_m for s in view.supports]:
                for part in parts:
                    if not part:
                        raise ValueError("Нет контура")
                    for ring in part:
                        if len(ring) < 4 or not all(
                            math.isfinite(x) and math.isfinite(y) for x, y in ring
                        ):
                            raise ValueError("Неверные точки контура")
                        cad_slab_preview._area(ring)
        digest = hashlib.sha256(self.model_dump_json().encode()).hexdigest()
        return CadSiteTrialRead(accepted=False, sha256=digest, views=self.views)


def layout_digest(layout: cad_mask_site.SiteLayout) -> str:
    return hashlib.sha256(layout.model_dump_json().encode()).hexdigest()


def key(project: Project, site: CadMaskSiteRead) -> str:
    return cad_mask_site.layout_key(project, site.revision_id, site.job_id) + ".trial.v1"


async def read(
    storage: ObjectStorage,
    project: Project,
    site: CadMaskSiteRead,
    layout: cad_mask_site.SiteLayout,
) -> CadSiteTrialRead:
    path = key(project, site)
    stat = await storage.stat(path)
    raw = await cad_slab_preview._bytes(storage, path, MAX_BYTES)
    if hashlib.sha256(raw).hexdigest() != stat.metadata.get("sha256"):
        raise ValueError("Нарушена целостность пробной сцены")
    return TrialFile.model_validate_json(raw).bind(site, layout)


_COLUMN_LIST = re.compile(
    r"Размеры (фасадных|внутренних) колонн:\s*"
    r"\d{3,4}\s*[xх×]\s*\d{3,4}(?:(?:\s*,\s*|\s+и\s+)\d{3,4}\s*[xх×]\s*\d{3,4})*\s*мм\.?",
    re.I,
)


def _column_notes(blocks: Iterable[cad_floor_text.Block]) -> list[dict[str, object]]:
    """Перечни надземной части. Заголовок может остаться на предыдущей странице."""
    notes: list[dict[str, object]] = []
    scope: tuple[str, int] | None = None
    vertical = False
    for page, uid, kind, body in blocks:
        if kind not in ("text", "table"):
            continue
        if scope and page - scope[1] not in (0, 1):
            scope = None
        for raw in cad_floor_text._PAGE.split(body, 1)[0].splitlines():
            if len(raw) > 500 or raw.lstrip().startswith(">"):
                continue
            line = raw.replace("**", "").strip()
            heading = line.lstrip("# ").rstrip(":").casefold()
            if match := cad_floor_text._HEADER.fullmatch(heading):
                scope = (match[1], page)
                vertical = False
            elif re.match(r"стилобат\b", heading):
                scope = ("podium", page)
                vertical = False
            elif heading == "вертикальные несущие элементы":
                vertical = True
            elif line.startswith("#"):
                vertical = False
            elif scope and vertical and (schedule := _COLUMN_LIST.fullmatch(line)):
                notes.append(
                    {
                        "page": page,
                        "region": str(uid),
                        "heading_page": scope[1],
                        "grid": scope[0],
                        "group": schedule[1].casefold(),
                        "quote": line,
                        "sizes": sorted(
                            {
                                tuple(sorted((int(a), int(b))))
                                for a, b in re.findall(r"(\d{3,4})\s*[xх×]\s*(\d{3,4})", line, re.I)
                            }
                        ),
                    }
                )
    return notes


def evidence(blocks: Iterable[cad_floor_text.Block]) -> dict[str, object]:
    """Штампы отдельно от автопересказов. Сечение колонны — фильтр, не доказательство."""
    titles: dict[int, set[str]] = {}
    sizes: set[tuple[int, int]] = set()
    sections: dict[int, set[int]] = {}
    notes: list[dict[str, object]] = []
    rows = list(blocks)
    for page, uid, kind, body in rows:
        local = cad_floor_text._PAGE.split(body, 1)[0].replace("−", "-")
        for title in cad_floor_text._TITLE.findall(local):
            titles.setdefault(page, set()).add(title.strip().casefold())
        grid = None
        for line in local.splitlines():
            if line.startswith("**Entities:") and re.search(
                r"\bразрез\s+\d+\s*[-–]\s*\d+", line, re.I
            ):
                for mark in re.findall(r"[+-]\d{1,3}[.,]\d{3}\b", line):
                    sections.setdefault(cad_floor_text._mm(mark), set()).add(page)
            if kind not in ("text", "table") or line.startswith(">") or len(line) > 500:
                continue
            heading = line.replace("**", "").lstrip("# ").strip()
            if match := cad_floor_text._HEADER.fullmatch(heading):
                grid = match[1]
                continue
            if re.match("стилобат", heading, re.I):
                grid = None
            if re.match(r"Колонны предусмотрены сечением:", line, re.I):
                for short, long in re.findall(r"(\d{3,4})\s*[xх×]\s*(\d{3,4})", line):
                    a, b = int(short), int(long)
                    sizes.add((min(a, b), max(a, b)))
            elif not re.search(
                r"плиты покрытий на отм|толщина плиты (?:перекрытия|покрытия)|"
                r"плита в уровне .*капител|плита технического подполья на отм|"
                r"плиты перекрытия с \+?\d+го по|^наружная стена\s*[-–—]\s*толщина|"
                r"^толщина фундаментной плиты|^отметка верха фундаментных плит|"
                r"^-\s*-\d+[.,]\d{3} .*для плиты толщиной",
                line,
                re.I,
            ):
                continue
            notes.append({"page": page, "region": str(uid), "quote": line, "grid": grid})
    return {
        "titles": {p: sorted(t) for p, t in titles.items()},
        "sizes": sorted(sizes),
        "sections": {z: sorted(pages) for z, pages in sections.items()},
        "notes": notes,
        "column_notes": _column_notes(rows),
    }


async def recognition(session: AsyncSession, revision: UUID, pages: set[int]) -> dict[str, object]:
    md = Region.raw_content_md
    result = await session.execute(
        select(Sheet.page_index, Region.id, Region.block_type, func.left(md, 32768))
        .join(Sheet, Sheet.id == Region.sheet_id)
        .where(
            Sheet.revision_id == revision,
            Region.recognition_status == "recognized",
            md.is_not(None),
            or_(
                Sheet.page_index.in_([p - 1 for p in pages]),
                md.ilike("%толщин%плит%"),
                md.ilike("%колонны предусмотрены сечением%"),
                Region.block_type.in_(("text", "table"))
                & or_(
                    md.ilike("%размеры%колонн:%"),
                    md.ilike("%#%корпус%"),
                    md.ilike("%#%стилобат%"),
                    md.ilike("%вертикальные несущие элементы%"),
                ),
                md.ilike("%фундаментн%плит%"),
                md.ilike("%наружная стена%толщина%"),
                md.ilike("%разрез%entities%"),
            ),
        )
        .order_by(Sheet.page_index, Region.ordinal, Region.id)
        .limit(513)
    )
    rows = result.all()
    if len(rows) > 512:
        raise ValueError("Превышен лимит блоков проверки площадки")
    return evidence((idx + 1, uid, kind, body) for idx, uid, kind, body in rows)
