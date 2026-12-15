"""Контроль совмещения поэтажных масок КР поверх исходного плана."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.cad_slab_preview import CadSlabFloorRead


class CadFloorCheckLayer(BaseModel):
    kind: Literal[
        "slab", "vertical", "slab_delta", "only_here", "only_there", "outside", "duplicate"
    ]
    # Вся площадь до отсечения по рамке PDF. Без исходных данных слой отсутствует.
    area_m2: float
    clipped: bool
    polygons_norm: list[list[list[tuple[float, float]]]]


class CadSectionCheckRead(BaseModel):
    page: int
    status: Literal["paired", "single", "source", "mismatch", "unresolved"]
    observed_mm: int | None
    delta_mm: int | None
    labels_norm: list[tuple[float, float, float, float]]
    # Разность двух парных отметок верха, а не просвет между плитами.
    interval_mm: int | None


class CadGapAxesRead(BaseModel):
    floor: int
    view: str
    common_axes: tuple[int, int]
    residual_mm: float


class CadFloorGapRead(BaseModel):
    """Источники для проверки пропуска, без добавления этажа в сборку."""

    floor: int
    plan_page: int | None
    reasons: list[str]
    thickness_mm: list[int]
    plan_top_mm: int | None
    axes: list[CadGapAxesRead]
    section_top_mm: int | None
    labels_norm: list[tuple[float, float, float, float]]


class CadFloorTextRead(BaseModel):
    page: int
    region_id: UUID
    kind: Literal["title", "level_table", "slab_note", "gap"]
    status: Literal["match", "conflict", "context"]
    quote: str
    floor: int
    top_mm: int | None = None
    thickness_mm: int | None = None


class CadFloorReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision_id: UUID
    publication_id: UUID
    inputs_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    candidate_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    grid: str = Field(min_length=1, max_length=64)
    floor: int = Field(strict=True)
    direction: Literal["above", "below"]
    previous_version: int = Field(strict=True, ge=0)
    approved: bool = Field(strict=True)
    comment: str = Field(min_length=1, max_length=1000)


class CadFloorReviewRead(BaseModel):
    version: int
    approved: bool
    comment: str
    decided_by: UUID
    decided_at: datetime


class CadFloorTrialRead(BaseModel):
    status: Literal["no_change", "shared_view", "conflict", "rejected", "review"]
    removed_ids: list[str]
    trimmed_ids: list[str]
    outside_count: int | None
    outside_m2: float | None
    vertical_iou: float | None
    opposite_iou_before: float | None
    opposite_iou_after: float | None
    candidate_sha256: str | None
    decision: CadFloorReviewRead | None = None
    layers: list[CadFloorCheckLayer]


class CadFloorCheckRead(BaseModel):
    revision_id: UUID
    inputs_sha256: str
    accepted: Literal[False]
    current: CadSlabFloorRead
    neighbor: CadSlabFloorRead | None
    comparison: Literal["independent_view", "repeated_view", "no_neighbor"]
    common_axes: tuple[int, int] | None
    residual_mm: float | None
    slab_iou: float | None
    slab_outer_delta_m2: float | None = None
    slab_holes_delta_m2: float | None = None
    vertical_iou: float | None
    vertical_count: int
    outside_count: int | None
    layers: list[CadFloorCheckLayer]
    section: CadSectionCheckRead | None = None
    gaps: list[CadFloorGapRead] = Field(default_factory=list)
    evidence: list[CadFloorTextRead] = Field(default_factory=list)
    trial: CadFloorTrialRead | None = None
