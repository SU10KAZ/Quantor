"""Диагностический режим «Здания»: базовые плиты и вертикали по маскам КР."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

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
    # Только для показа: низ следующей плиты того же корпуса, без пропуска этажа.
    vertical_top_mm: int | None


class CadMaskVerticalRead(BaseModel):
    id: str
    kind: str
    polygons_m: list[list[list[tuple[float, float]]]]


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
    verticals_m: dict[str, list[CadMaskVerticalRead]]
    excluded: dict[str, list[str]]
    by_grid_m3: dict[str, float]
    total_m3: float


class CadMaskSourceRead(BaseModel):
    job_id: UUID
    revision_id: UUID
    filename: str
    sha256: str
    sheets: list[CadMonolithSheetRead]


class CadBuildingMasksRead(BaseModel):
    project_id: UUID
    sources: list[CadMaskSourceRead]
    preview: CadSlabPreviewRead | None


class CadMonolithVolumeRead(BaseModel):
    """Актуальный PDF. Признак КР — подсказка для выбора томов."""

    revision_id: UUID
    filename: str
    source_sha256: str
    suggested: bool
    can_start: bool
    status: str | None
    published_job_id: UUID | None
    sheet_count: int


class CadBaseSlabRead(BaseModel):
    page: int
    view: str
    mask_id: str | None = None
    grid: str | None
    floor: int | None
    top_mm: int
    thickness_mm: int
    holes: int
    area_m2: float
    volume_m3: float


class CadFloorJointRead(BaseModel):
    """Капители на своей плите и вертикали до следующей плиты того же корпуса."""

    grid: str
    floor: int
    view: str
    capital_count: int
    recovered_count: int
    capital_extra_m3: float | None
    upper_view: str | None
    gap_mm: int | None
    vertical_count: int
    gross_m3: float | None
    overlap_m3: float | None
    vertical_net_m3: float | None
    upper_net_m3: float | None


class CadJointScenarioRead(BaseModel):
    floors: list[CadFloorJointRead]
    capital_extra_m3: float | None
    vertical_net_m3: float | None
    overlap_m3: float | None
    upper_net_m3: float | None


class CadSlabEstimateRead(BaseModel):
    revision_id: UUID
    job_id: UUID
    source_sha256: str
    inputs_sha256: str
    mode: Literal["single_plan", "floor_assembly"]
    accepted: Literal[False]
    rows: list[CadBaseSlabRead]
    excluded: dict[str, str]
    subtotal_m3: float | None
    joints: CadJointScenarioRead | None = None
    review_plans: list[CadBaseSlabRead] = Field(default_factory=list)


class CadSlabExportRequest(BaseModel):
    """Ревизия → опубликованное задание. Количества клиент не передаёт."""

    publications: dict[UUID, UUID] = Field(min_length=1, max_length=32)
