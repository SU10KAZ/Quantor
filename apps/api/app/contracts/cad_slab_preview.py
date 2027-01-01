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


# `building` — мм сетки здания из выпуска базы, общие для всех томов; `volume` — свои у тома.
SheetFrame = Literal["building", "volume"]


class CadSheetVerticalRead(CadMaskVerticalRead):
    height_mm: int
    counted_share: float | None = Field(
        default=None,
        description="Доля сечения, вошедшая в объём: остальное на другом листе или без высоты, "
        "контур целый. null — сечение посчитано целиком",
    )
    height_note: str | None = Field(
        default=None, description="Почему высота на этом этаже может быть меньше, чем на чертеже"
    )


class CadSheetViewRead(BaseModel):
    """Вид, посаженный на общие оси."""

    view: str
    title: str | None
    common_axes: tuple[int, int] = Field(description="Согласные марки осей по X и по Y")
    residual_mm: float
    frame: SheetFrame = Field(
        description="`building` — на сетке здания, `volume` — на опорном виде тома: "
        "координаты разных систем, вместе не показывать"
    )
    frame_note: str | None = Field(
        description="Почему вид не на сетке здания, через какие виды посажен, какие марки спорят"
    )
    sheet_accepted: bool = Field(
        default=False, description="Маски листа приняты человеком: вид входит в принятую часть"
    )


class CadSheetSlabRead(BaseModel):
    shape: str = Field(description="Ключ `shapes_m`")
    beam_deduction_m3: float = Field(
        default=0.0,
        ge=0.0,
        description="Часть бетона плиты, уже отнесённая к полному сечению балок",
    )
    kind: Literal["slab", "foundation"]
    top_mm: int
    thickness_mm: int
    area_m2: float
    volume_m3: float
    holes: int
    repeated_m2: float | None = Field(
        default=None,
        description="Посчитано на более раннем листе: в `volume_m3` не входит, контур целый",
    )


class CadSheetVerticalGapRead(BaseModel):
    """Вертикали этажа, поставленные ниже, чем на чертеже."""

    reason: str
    count: int
    volume_gap_m3: float | None = Field(
        description="Подтверждённый, но не поставленный объём; null — высоты нет, объём неизвестен"
    )


class CadSheetBeamRead(BaseModel):
    """Часть балки в той же сетке, что и плита. Сечение включает толщину перекрытия."""

    id: str
    polygons_m: list[list[list[tuple[float, float]]]]
    top_mm: int
    bottom_mm: int
    width_mm: int = Field(gt=0)
    height_mm: int = Field(gt=0)
    volume_m3: float = Field(gt=0, allow_inf_nan=False)
    source: str


class CadSheetFloorRead(BaseModel):
    """Один этаж вида: плиты и вертикали, идущие от отметки `top_mm` вверх."""

    view: str
    frame: SheetFrame = Field(description="Система координат тел этажа, как у его вида")
    floor: int | None = Field(description="Номер из заголовка; нет однозначного — null")
    top_mm: int
    slabs: list[CadSheetSlabRead]
    beams: list[CadSheetBeamRead] = Field(default_factory=list)
    verticals: str | None = Field(description="Ключ `verticals_m`")
    vertical_gaps: list[CadSheetVerticalGapRead]


class CadSheetOmittedRead(BaseModel):
    """Что есть на листах, а телами не нарисовано."""

    count: int
    volume_m3: float = Field(
        description="Без повторов; у участка — разница с его плитой, бывает < 0"
    )
    without_volume: int = Field(
        description="Сколько из `count` без объёма: движок его не определил"
    )


class CadSheetBuildingSplitRead(BaseModel):
    """Объёмы модели по приёмке листов; null — тел этого вида в части нет."""

    slabs_accepted_m3: float | None
    slabs_review_m3: float | None
    verticals_accepted_m3: float | None
    verticals_review_m3: float | None
    beams_accepted_m3: float | None = None
    beams_review_m3: float | None = None


class CadSheetLocalPreviewRead(BaseModel):
    """Отдельная сетка для просмотра. В смету, общие координаты и IFC не входит."""

    reference: str
    views: list[CadSheetViewRead]
    floors: list[CadSheetFloorRead]
    shapes_m: dict[str, list[list[list[tuple[float, float]]]]]
    verticals_m: dict[str, list[CadSheetVerticalRead]]


class CadSheetPlanPreviewRead(BaseModel):
    """План без высотной привязки. Координаты XY в метрах только в осях листа."""

    view: str
    title: str | None
    floor: int | None
    outlines_m: list[list[list[tuple[float, float]]]]


class CadSheetBuildingRead(BaseModel):
    """Черновая 3D-модель одного тома по маскам КР. Корпус не назначается."""

    revision_id: UUID
    job_id: UUID
    document_id: UUID
    filename: str
    source_sha256: str
    masks_sha256: str
    generator_version: str
    accepted: Literal[False] = False
    note: str
    grid_release_id: UUID | None = Field(
        description="Выпуск базы, чья сетка — система `building`. Тома с разным выпуском вместе "
        "не показывать; null — сетки нет, все виды `volume`"
    )
    views_total: int = Field(
        description="Все схемы тома: посаженные, непосаженные и без масок. Схема без масок и "
        "непостроенная рамка одного листа движком не связаны и могут считаться дважды"
    )
    views_seated: int
    reference: str | None = Field(
        description="Опорный вид системы `volume`; без отметки его нет в `views`. "
        "null — все посаженные виды на сетке здания"
    )
    residual_mm: float | None = Field(description="Худшая невязка осей посаженных видов")
    views: list[CadSheetViewRead]
    floors: list[CadSheetFloorRead]
    # Ключ → части → внешнее кольцо и отверстия → точки в метрах системы `frame` своего вида.
    shapes_m: dict[str, list[list[list[tuple[float, float]]]]]
    verticals_m: dict[str, list[CadSheetVerticalRead]]
    excluded: dict[str, list[str]]
    slabs_m3: float
    verticals_m3: float
    beams_m3: float = 0.0
    split: CadSheetBuildingSplitRead | None = Field(
        default=None, description="`slabs_m3` и `verticals_m3`: принято и на проверке"
    )
    volume_gap_m3: float = Field(description="Сумма известных `vertical_gaps` этажей")
    omitted_zones: CadSheetOmittedRead = Field(description="Участки плит другой толщины")
    omitted_beams: CadSheetOmittedRead
    omitted_capitals: CadSheetOmittedRead
    local_previews: list[CadSheetLocalPreviewRead] = Field(default_factory=list)
    plan_previews: list[CadSheetPlanPreviewRead] = Field(default_factory=list)
