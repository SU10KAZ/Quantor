"""Диагностический режим «Здания»: базовые плиты по маскам КР."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.contracts.cad_monolith import CadMonolithSheetRead


class CadSlabFloorRead(BaseModel):
    grid: str
    floor: int
    view: str
    section_page: int
    top_mm: int
    thickness_mm: int
    area_m2: float
    volume_m3: float
    holes: int


class CadSlabPreviewRead(BaseModel):
    revision_id: UUID
    document_id: UUID
    filename: str
    source_sha256: str
    snapshot_sha256: str
    inputs_sha256: str
    mode: Literal["assumed_masks_only"]
    accepted: Literal[False]
    floors: list[CadSlabFloorRead]
    # Вид → части плиты → внешнее кольцо и отверстия → точки в метрах от осей корпуса.
    shapes_m: dict[str, list[list[list[tuple[float, float]]]]]
    excluded: dict[str, list[str]]
    by_grid_m3: dict[str, float]
    total_m3: float


class CadMaskSourceRead(BaseModel):
    revision_id: UUID
    filename: str
    sha256: str
    sheets: list[CadMonolithSheetRead]


class CadBuildingMasksRead(BaseModel):
    project_id: UUID
    sources: list[CadMaskSourceRead]
    preview: CadSlabPreviewRead | None
