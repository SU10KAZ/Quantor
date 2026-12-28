"""Сборка пробного здания по маскам. На входе — срез CAD, без готовых объёмов."""

from __future__ import annotations

import asyncio
import hashlib
import math
from itertools import pairwise
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_slab_preview import CadMaskVerticalRead, CadSlabFloorRead, CadSlabPreviewRead
from app.errors import DomainError, ErrorCode
from app.models import DocumentRevision, Project
from app.services import cad
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

MAX_BYTES = 8 * 1024 * 1024
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
ViewKey = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,5}\.[1-9][0-9]{0,3}$")]
Coord = Annotated[float, Field(ge=-1e8, le=1e8)]
Ring = Annotated[list[tuple[Coord, Coord]], Field(min_length=4)]
Part = Annotated[list[Ring], Field(min_length=1)]


class _Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class _Level(_Input):
    floor: int = Field(ge=-1000, le=1000)
    top_mm: int | None = Field(ge=-10000000, le=10000000)
    checked: bool


class _View(_Input):
    grid: str = Field(pattern=r"^[\p{L}0-9][\p{L}0-9_-]{0,31}$")
    grid_count: int = Field(ge=1)
    mask_sha256: Digest
    axes_ok: bool
    scale_ok: bool
    mm_per_pt: float = Field(gt=0, le=100000)
    offset_mm: tuple[Coord, Coord]
    rings_pt: list[Part] = Field(min_length=1)
    control_m2: float = Field(gt=0)
    section: int | None = Field(gt=0)
    thickness_mm: list[Annotated[int, Field(gt=0, le=100000)]]
    floors: list[_Level] = Field(max_length=1000)

    def point_m(self, x: float, y: float) -> tuple[float, float]:
        dx, dy = self.offset_mm
        return (x * self.mm_per_pt + dx) / 1000, (dy - y * self.mm_per_pt) / 1000

    def reasons(self) -> list[str]:
        reasons = []
        if self.grid_count != 1:
            reasons.append("Несколько сеток")
        if not self.axes_ok:
            reasons.append("Замечания к осям")
        if not self.scale_ok:
            reasons.append("Масштаб")
        if len(self.thickness_mm) != 1:
            reasons.append("Зоны толщины")
        if (
            not self.section
            or not self.floors
            or any(not row.checked or row.top_mm is None for row in self.floors)
        ):
            reasons.append("Нет единой проверенной отметки")
        return reasons


class SlabInputs(_Input):
    version: Literal["slab_inputs.v1"]
    pdf: Digest
    snapshot: Digest
    evidence: Digest
    alignment: Digest
    views: dict[ViewKey, _View] = Field(min_length=1, max_length=1000)


def _area(ring: Ring) -> float:
    if ring[0] != ring[-1]:
        raise ValueError("Контур не замкнут")
    area = abs(math.fsum(x * v - y * u for (x, y), (u, v) in pairwise(ring))) / 2
    if area <= 0:
        raise ValueError("Пустое кольцо")
    return area


def assemble(data: bytes, revision: DocumentRevision) -> CadSlabPreviewRead:
    if len(data) > MAX_BYTES:
        raise ValueError("Превышен размер среза")
    bundle = SlabInputs.model_validate_json(data)
    if bundle.pdf != revision.source_sha256 or revision.source_mime != "application/pdf":
        raise ValueError("Маски от другого PDF")
    shapes: dict[str, list[Part]] = {}
    levels: list[CadSlabFloorRead] = []
    excluded: dict[str, list[str]] = {}
    for key, view in bundle.views.items():
        if reasons := view.reasons():
            excluded[key] = reasons
            continue
        parts = [
            [[view.point_m(x, y) for x, y in ring] for ring in polygon] for polygon in view.rings_pt
        ]
        areas = [_area(p[0]) - math.fsum(_area(h) for h in p[1:]) for p in parts]
        net = math.fsum(areas)
        if min(areas) <= 0 or abs(net - view.control_m2) > 1e-5:
            raise ValueError(f"Расхождение с проекцией {key}")
        shapes[key] = parts
        thickness = view.thickness_mm[0]
        for row in view.floors:
            if row.top_mm is None or view.section is None:
                raise ValueError("Не проверена отметка")
            levels.append(
                CadSlabFloorRead(
                    grid=view.grid,
                    floor=row.floor,
                    view=key,
                    section_page=view.section,
                    top_mm=row.top_mm,
                    thickness_mm=thickness,
                    area_m2=net,
                    volume_m3=net * thickness / 1000,
                    holes=sum(len(p) - 1 for p in parts),
                    vertical_top_mm=None,
                )
            )
    return floor_preview(
        revision,
        bundle.snapshot,
        hashlib.sha256(data).hexdigest(),
        levels,
        shapes,
        {},
        excluded,
    )


def floor_preview(
    revision: DocumentRevision,
    snapshot_sha: str,
    inputs_sha: str,
    levels: list[CadSlabFloorRead],
    shapes: dict[str, list[Part]],
    verticals: dict[str, list[CadMaskVerticalRead]],
    excluded: dict[str, list[str]],
) -> CadSlabPreviewRead:
    if not levels or len(levels) > 2000:
        raise ValueError("Недопустимое число этажей")
    levels.sort(key=lambda item: (item.grid, item.floor))
    # При пересборке состав соседей мог измениться, а прежний отказ остаётся в силе.
    for level in levels:
        level.vertical_top_mm = None
    for lo, hi in pairwise(levels):
        if lo.grid == hi.grid and (
            lo.floor == hi.floor or lo.top_mm >= hi.top_mm - hi.thickness_mm
        ):
            raise ValueError("Повтор этажа или конфликт отметок")
        if lo.grid == hi.grid and hi.floor == lo.floor + 1 and not lo.contact_hold:
            lo.vertical_top_mm = hi.top_mm - hi.thickness_mm
    return CadSlabPreviewRead(
        revision_id=revision.id,
        document_id=revision.document_id,
        filename=revision.source_filename,
        source_sha256=revision.source_sha256,
        snapshot_sha256=snapshot_sha,
        inputs_sha256=inputs_sha,
        mode="assumed_masks_only",
        accepted=False,
        floors=levels,
        shapes_m=shapes,
        verticals_m=verticals,
        excluded=excluded,
        total_m3=math.fsum(item.volume_m3 for item in levels),
        by_grid_m3={
            g: math.fsum(item.volume_m3 for item in levels if item.grid == g)
            for g in sorted({item.grid for item in levels})
        },
    )


def _prefix(project: Project) -> str:
    return f"workspaces/{project.workspace_id}/projects/{project.id}/cad_building3d/slabs"


async def _bytes(storage: ObjectStorage, key: str, limit: int) -> bytes:
    data = bytearray()
    async for chunk in storage.iter_stream(key):
        if len(data) + len(chunk) > limit:
            raise ValueError("Размер среза")
        data.extend(chunk)
    return bytes(data)


async def current_revision(
    session: AsyncSession, project: Project, revision_id: UUID
) -> DocumentRevision:
    revision = await cad.revision_in_project(session, project=project, revision_id=revision_id)
    if revision is None:
        raise ValueError("Файл недоступен")
    latest = await session.scalar(
        select(DocumentRevision.id)
        .where(DocumentRevision.document_id == revision.document_id)
        .order_by(DocumentRevision.created_at.desc(), DocumentRevision.id.desc())
        .limit(1)
    )
    if latest != revision_id:
        raise ValueError("Есть новая версия PDF")
    return revision


async def read(
    storage: ObjectStorage, project: Project, revision: DocumentRevision, sha256: str
) -> CadSlabPreviewRead:
    try:
        key = f"{_prefix(project)}/{revision.id}/{sha256}.json"
        data = await _bytes(storage, key, MAX_BYTES)
        if hashlib.sha256(data).hexdigest() != sha256:
            raise ValueError("Срез повреждён")
        return await asyncio.to_thread(assemble, data, revision)
    except (ValueError, ObjectNotFoundError) as exc:
        raise DomainError(
            ErrorCode.CAD_RESULT_NOT_READY,
            "Не удалось прочитать контуры КР: проверьте версию PDF или повторите расчёт",
        ) from exc
    except StorageUnavailableError as exc:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc


async def publish(
    storage: ObjectStorage,
    project: Project,
    revision: DocumentRevision,
    data: bytes,
) -> CadSlabPreviewRead:
    """Адрес по содержимому. Видимость переключается транзакцией публикации масок."""
    result = assemble(data, revision)
    key = f"{_prefix(project)}/{revision.id}/{result.inputs_sha256}.json"
    await storage.put_bytes(key, data, content_type="application/json")
    if await _bytes(storage, key, MAX_BYTES) != data:
        raise ValueError("Ошибка проверки сохранённого среза")
    return result
