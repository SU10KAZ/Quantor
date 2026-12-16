"""Результаты бенчмарка — иммутабельные dataclass, сериализуются в metrics.json."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Stat:
    """Число конструкций, длина оси (м) и площадь в плане (м²)."""

    count: int
    length_m: float
    area_m2: float


@dataclass(frozen=True)
class RejectStat:
    count: int
    length_m: float


@dataclass(frozen=True)
class DoorStats:
    count: int
    by_status: dict[str, int]
    door_without_gap: int


@dataclass(frozen=True)
class WallsMetrics:
    generator: str | None
    classes: dict[str, Stat]
    kinds: dict[str, Stat]
    nominals: dict[str, dict[str, Stat]]
    masonry_no_nominal: Stat
    ai_rejected: RejectStat
    ai_rejected_by_reason: dict[str, RejectStat]
    doors: DoorStats
    openings_by_kind: dict[str, int]
    warnings: dict[str, int]
    slab_area_m2: float | None
    slab_holes: int


@dataclass(frozen=True)
class ValueDiff:
    pred: float
    ref: float
    delta: float
    abs_err: float
    rel_err: float | None


@dataclass(frozen=True)
class WallConnectivity:
    expected: int
    observed: int
    split: int
    joined: int
    missing: int
    extra: int


@dataclass(frozen=True)
class IouResult:
    iou: float | None
    pred_area_m2: float
    ref_area_m2: float
    inter_area_m2: float
    union_area_m2: float
    connectivity: WallConnectivity


@dataclass(frozen=True)
class DoorSlice:
    tolerance_mm: float
    matched: int
    recall: float | None
    precision: float | None
    total_distance_mm: float


@dataclass(frozen=True)
class DoorMatch:
    ref_count: int
    pred_count: int
    matched: int
    recall: float | None
    precision: float | None
    tolerance_mm: float
    slices: list[DoorSlice]
    metric_version: str = "doors.v2"


@dataclass(frozen=True)
class Comparison:
    grid_mm: float
    lengths_by_class: dict[str, ValueDiff]
    lengths_by_nominal: dict[str, dict[str, ValueDiff]]
    masonry_no_nominal: ValueDiff
    iou_by_class: dict[str, IouResult]
    doors: DoorMatch
    slab_area_m2: ValueDiff | None


@dataclass(frozen=True)
class TypeCompare:
    """Строка сравнения с растровым эталоном: тип легенды, группа, «не различён» или «вне легенды».

    kind: type | group | undistinguished | outside. Площади — м²; «метры» — площадь,
    делённая на номинальную толщину. У типа, который у pred не различён, IoU, точность и
    полнота — None, а `coverage` (доля эталона типа, покрытая pred всей группы) считается.
    """

    key: str
    label: str
    kind: str
    nominal_mm: float | None
    distinguished: bool
    pred_area_m2: float | None = None
    ref_area_m2: float | None = None
    inter_area_m2: float | None = None
    union_area_m2: float | None = None
    iou: float | None = None
    precision: float | None = None
    recall: float | None = None
    coverage: float | None = None
    pred_m: float | None = None
    ref_m: float | None = None


@dataclass(frozen=True)
class UnmatchedDoor:
    """Дверь без пары: id, центр в мм системы walls.json и в pt PDF, ширина."""

    id: str
    center_mm: list[float]
    center_pt: list[float]
    width_mm: float | None


@dataclass(frozen=True, kw_only=True)
class DoorsCompare(DoorMatch):
    """Двери эталона и walls.json, сопоставленные «один к одному» по центру проёма.

    Ошибка ширины — ширина движка минус ширина эталона по совпавшим (мм). `without_gap` —
    совпавшие двери движка с предупреждением door_without_gap. `ambiguous_matched` —
    совпавшие двери эталона с неопределённым по маске полотном (подошёл любой из двух центров).
    """

    width_err_mean_mm: float | None
    width_err_mean_abs_mm: float | None
    width_err_max_abs_mm: float | None
    without_gap: int
    ambiguous_matched: int
    excluded_ref: int
    excluded_pred: int
    unmatched_ref: list[UnmatchedDoor]
    unmatched_pred: list[UnmatchedDoor]


@dataclass(frozen=True)
class RasterComparison:
    grid_mm: float
    ref_file: str
    ref_sha256: str
    ignore_regions_pt: list[list[float]]
    ignored_area_m2: float
    rows: list[TypeCompare]
    notes: list[str]
    connectivity: WallConnectivity
    doors: DoorsCompare | None = None


@dataclass(frozen=True)
class ScaleInfo:
    mm_per_pt: float | None
    source: str | None
    status: str | None
    fitted_mm_per_pt: float | None
    final_view_frame_mm_per_pt: float | None


@dataclass(frozen=True)
class ChainResult:
    root_job_id: str
    model: str | None
    jobs_by_type: dict[str, int]
    cost_usd: float
    cost_by_role: dict[str, float]
    minutes: float
    corrector_rounds: int
    verifier_runs: int
    stop_reason: str | None
    progress_status: str | None
    final_walls_job_id: str | None
    scale: ScaleInfo | None


@dataclass(frozen=True)
class SheetResult:
    id: str
    chain: ChainResult | None
    metrics: WallsMetrics | None
    comparison: Comparison | None
    notes: list[str] = field(default_factory=list)
    raster_comparison: RasterComparison | None = None
