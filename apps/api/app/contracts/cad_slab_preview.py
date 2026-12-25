"""Диагностический режим «Здания»: базовые плиты и вертикали по маскам КР."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.contracts.cad_draft_heights import CadDraftHeightEvidence, CadDraftHeightsRead
from app.contracts.cad_monolith import CadMonolithSheetRead
from app.contracts.cad_sheet_volumes import CadSheetVolumesRead


class CadSlabFloorRead(BaseModel):
    grid: str
    floor: int
    view: str
    section_page: int | None
    level_source: Literal["plan", "table", "section"] | None = None
    top_mm: int
    thickness_mm: int
    area_m2: float
    volume_m3: float
    holes: int
    # Только для показа: низ следующей плиты того же корпуса, без пропуска этажа.
    vertical_top_mm: int | None
    contact_hold: str | None = Field(default=None, exclude_if=lambda v: v is None)


class CadMaskVerticalRead(BaseModel):
    id: str
    kind: str
    polygons_m: list[list[list[tuple[float, float]]]]


class CadStairRead(BaseModel):
    """Условные поверхности между этажами. Не задают вырез или толщину марша."""

    grid: str
    floor: int
    view: str
    top_mm: int
    lower_m: list[tuple[tuple[float, float], tuple[float, float]]]
    upper_m: list[tuple[tuple[float, float], tuple[float, float]]]
    landing_m: list[tuple[float, float]]
    inferred: list[int]
    accepted: Literal[False] = False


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
    stairs: list[CadStairRead] = Field(default_factory=list, exclude_if=lambda v: not v)
    excluded: dict[str, list[str]]
    by_grid_m3: dict[str, float]
    total_m3: float


class CadMaskSourceRead(BaseModel):
    job_id: UUID
    revision_id: UUID
    filename: str
    sha256: str
    sheets: list[CadMonolithSheetRead]


class CadSiteViewRead(BaseModel):
    """Маски одного вида в общей системе осей, без количеств."""

    slabs_m: list[list[list[tuple[float, float]]]]
    verticals_m: list[list[list[tuple[float, float]]]]
    residual_mm: float


class CadSiteLevelRead(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    zone: Literal["underground", "podium", "tower"]
    vertical_zone: Literal["underground", "podium", "tower"] | None = None
    separate: bool = False
    grid: str | None = Field(max_length=32)
    slab_view: str = Field(pattern=r"^[1-9]\d{0,5}\.[1-9]\d{0,2}$")
    vertical_view: str | None = Field(pattern=r"^[1-9]\d{0,5}\.[1-9]\d{0,2}$")
    top_mm: int = Field(ge=-1000000, le=1000000)
    thickness_mm: int | None = Field(gt=0, le=10000)
    vertical_top_mm: int | None = Field(ge=-1000000, le=1000000)
    note: str = Field(max_length=256)
    height_evidence: CadDraftHeightEvidence | None = Field(
        default=None, exclude_if=lambda v: v is None
    )


class CadSitePatchRead(BaseModel):
    parts_m: list[list[list[tuple[float, float]]]] = Field(min_length=1)
    top_mm: int
    thickness_mm: int | None
    source: Literal["fill", "frame", "opening", "closed_fill", "remainder_assumed", "surface"]


class CadSiteSupportRead(BaseModel):
    id: str
    parts_m: list[list[list[tuple[float, float]]]] = Field(min_length=1)
    kind: Literal["column", "vertical", "unresolved"]
    peer: str | None
    overlap: float
    below: float
    above: float


class CadSiteProbeRead(BaseModel):
    patches: list[CadSitePatchRead] = Field(default_factory=list)
    supports: list[CadSiteSupportRead] = Field(default_factory=list)
    spans_mm: list[tuple[int, int] | None] = Field(default_factory=list)
    labels_mm: list[int] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    pages: list[int] = Field(default_factory=list)


class CadSiteTrialRead(BaseModel):
    accepted: Literal[False]
    sha256: str
    views: dict[str, CadSiteProbeRead]


class CadMaskSiteRead(BaseModel):
    revision_id: UUID
    job_id: UUID
    masks_sha256: str
    reference: str
    levels: list[CadSiteLevelRead]
    views: dict[str, CadSiteViewRead]
    accepted: Literal[False]
    trial: CadSiteTrialRead | None = None


class CadSiteDraftRead(BaseModel):
    """Независимая сетка или набор видов без общей привязки."""

    key: str = Field(pattern=r"^[a-z0-9-]{1,64}$")
    title: str = Field(min_length=1, max_length=100)
    isolated: bool
    site: CadMaskSiteRead


class CadVolumeViewRead(BaseModel):
    """Ключ вида в исходном томе и его проекция на общие оси."""

    revision_id: UUID
    job_id: UUID
    masks_sha256: str
    pdf_sha256: str
    view: str
    offset_mm: tuple[float, float]
    mm_per_pt: float
    pdf_turn: int
    size_pt: tuple[float, float]
    geometry: CadSiteViewRead


class CadVolumeAssemblyRead(BaseModel):
    """Межтомовая проба. Ключи видов включают публикацию, номера листов локальны."""

    grid: str
    reference: str
    views: dict[str, CadVolumeViewRead]
    levels: list[CadSlabFloorRead]
    accepted: Literal[False] = False


class CadBuildingMasksRead(BaseModel):
    project_id: UUID
    sources: list[CadMaskSourceRead]
    preview: CadSlabPreviewRead | None
    site: CadMaskSiteRead | None = None
    drafts: list[CadSiteDraftRead] = Field(default_factory=list)
    draft_heights: dict[str, CadDraftHeightsRead] = Field(default_factory=dict)
    assemblies: list[CadVolumeAssemblyRead] = Field(default_factory=list)
    assembly_holds: dict[str, str] = Field(default_factory=dict)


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
    level_source: Literal["plan", "table", "section"] | None = None
    section_page: int | None = None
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
    gross_m3: float | None = None
    gross_only: bool = False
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
    sheet_volumes: CadSheetVolumesRead | None = None


class CadSlabExportRequest(BaseModel):
    """Ревизия → опубликованное задание. Количества клиент не передаёт."""

    publications: dict[UUID, UUID] = Field(min_length=1, max_length=32)
