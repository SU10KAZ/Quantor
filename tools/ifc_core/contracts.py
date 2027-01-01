"""Неизменяемые контракты ядра: источник -> кандидат -> решение -> IFC -> объём."""

import math
import re
import uuid
from dataclasses import dataclass, field
from typing import Final, Literal, get_args

ResolutionStatus = Literal["resolved", "ambiguous", "missing", "conflict", "error"]
ReviewStatus = Literal["ambiguous", "missing", "conflict", "error"]
# Кто определил данные: человек, детерминированный разбор, модель, утверждённое
# правило или допущение скилла. Допущение - не факт (ADR-0078).
ResolutionSource = Literal[
    "confirmed", "auto_parsed", "ai_resolved", "rule_derived", "skill_assumption"
]

# Менять нельзя: от пространства имён зависят GlobalId всех уже выпущенных моделей.
_GLOBAL_ID_NAMESPACE: Final = uuid.UUID("6f1d2c3a-8b4e-5f70-9a1b-2c3d4e5f6071")
_IFC_ALPHABET: Final = (
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
)


def _require_finite(name: str, *values: float) -> None:
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"{name}: число должно быть конечным")


def _require_page(page: int) -> None:
    if page < 1:
        raise ValueError("page: нумерация страниц начинается с 1")


def _require_elevations(bottom_mm: int, top_mm: int) -> None:
    _require_finite("elevations", bottom_mm, top_mm)
    if top_mm <= bottom_mm:
        raise ValueError("top_mm должен быть больше bottom_mm")


def _require_source(source: str) -> None:
    if source not in get_args(ResolutionSource):
        raise ValueError("resolution_source: недопустимое значение")


def map_cad_value_source(source: str) -> ResolutionSource:
    """Перевести источник параметра CAD в источник решения IFC."""
    match source:
        case "manual":
            return "confirmed"
        case "observed" | "document" | "facade":
            return "auto_parsed"
        case "derived" | "derived_stack":
            return "rule_derived"
        case "ai_resolved" | "ai_coordination":
            return "ai_resolved"
        case "assumption" | "norm_assumption" | "inferred" | "default":
            return "skill_assumption"
        case _:
            raise ValueError("Неизвестный источник параметра CAD")


def _require_sha256(name: str, value: str) -> None:
    if re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError(f"{name}: требуется 64 строчных шестнадцатеричных знака")


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """Место в документе, на которое опирается факт."""

    id: str
    document_sha256: str
    revision_id: str
    page: int
    bbox_pt: tuple[float, float, float, float]
    kind: str
    source_text: str | None = None

    def __post_init__(self) -> None:
        _require_page(self.page)
        _require_finite("bbox_pt", *self.bbox_pt)
        x0, y0, x1, y1 = self.bbox_pt
        if not (x0 < x1 and y0 < y1):
            raise ValueError("bbox_pt: требуется x0 < x1 и y0 < y1")


@dataclass(frozen=True, slots=True)
class AssumptionRef:
    """Допущение скилла: предположение с вопросом инженеру, а не место в документе."""

    id: str
    skill_id: str
    skill_version: str
    package_sha256: str
    rule_id: str
    rationale: str
    alternatives: tuple[str, ...]
    question_for_engineer: str
    volume_impact_note: str | None = None

    def __post_init__(self) -> None:
        for name, value in (
            ("id", self.id),
            ("skill_id", self.skill_id),
            ("skill_version", self.skill_version),
            ("rule_id", self.rule_id),
            ("rationale", self.rationale),
            ("question_for_engineer", self.question_for_engineer),
        ):
            if not value.strip():
                raise ValueError(f"{name}: пустая строка")
        _require_sha256("package_sha256", self.package_sha256)


@dataclass(frozen=True, slots=True)
class ParameterProvenance:
    """Источник каждого параметра элемента; `None` - отдельно не указан."""

    plan_polygon: ResolutionSource | None = None
    bottom_mm: ResolutionSource | None = None
    top_mm: ResolutionSource | None = None
    thickness_mm: ResolutionSource | None = None
    storey: ResolutionSource | None = None
    opening_height_mm: ResolutionSource | None = None
    sill_mm: ResolutionSource | None = None
    material: ResolutionSource | None = None
    door_type: ResolutionSource | None = None
    stair_geometry: ResolutionSource | None = None

    def __post_init__(self) -> None:
        for source in self.sources():
            _require_source(source)

    def sources(self) -> tuple[ResolutionSource, ...]:
        """Вернуть все указанные источники в порядке полей."""
        values = (
            self.plan_polygon,
            self.bottom_mm,
            self.top_mm,
            self.thickness_mm,
            self.storey,
            self.opening_height_mm,
            self.sill_mm,
            self.material,
            self.door_type,
            self.stair_geometry,
        )
        return tuple(value for value in values if value is not None)

    def has_source(self, source: ResolutionSource) -> bool:
        return source in self.sources()


@dataclass(frozen=True, slots=True)
class Segment2D:
    """Отрезок векторной графики листа."""

    x0: float
    y0: float
    x1: float
    y1: float
    evidence_id: str

    def __post_init__(self) -> None:
        _require_finite("segment", self.x0, self.y0, self.x1, self.y1)


@dataclass(frozen=True, slots=True)
class Polygon2D:
    """Многоугольник с отверстиями; единицы задаёт содержащее его поле."""

    outer: tuple[tuple[float, float], ...]
    holes: tuple[tuple[tuple[float, float], ...], ...]
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        for ring in (self.outer, *self.holes):
            for x, y in ring:
                _require_finite("polygon", x, y)


@dataclass(frozen=True, slots=True)
class ExtractedSheet:
    """Векторная геометрия одной страницы вместе с источниками."""

    document_sha256: str
    revision_id: str
    page: int
    width_pt: float
    height_pt: float
    segments: tuple[Segment2D, ...]
    polygons: tuple[Polygon2D, ...]
    evidences: tuple[EvidenceRef, ...]
    dropped_curves: int = 0
    raster_images: int = 0

    def __post_init__(self) -> None:
        _require_page(self.page)
        _require_finite("sheet", self.width_pt, self.height_pt)
        if self.width_pt <= 0 or self.height_pt <= 0:
            raise ValueError("sheet: размеры страницы должны быть положительными")
        if self.dropped_curves < 0 or self.raster_images < 0:
            raise ValueError(
                "dropped_curves и raster_images не могут быть отрицательными"
            )


@dataclass(frozen=True, slots=True)
class ElevationCandidate:
    """Возможная пара отметок низа и верха, прочитанная с разреза."""

    id: str
    mark: str | None
    top_mm: int
    bottom_mm: int
    thickness_mm: int
    evidence_ids: tuple[str, ...]
    rule_package_sha256: str | None = None
    assumptions: tuple[AssumptionRef, ...] = ()

    def __post_init__(self) -> None:
        _require_elevations(self.bottom_mm, self.top_mm)
        if self.thickness_mm != self.top_mm - self.bottom_mm:
            raise ValueError("thickness_mm должен равняться top_mm - bottom_mm")
        if self.rule_package_sha256 is not None:
            _require_sha256("rule_package_sha256", self.rule_package_sha256)


@dataclass(frozen=True, slots=True)
class ElementCandidate:
    """Элемент плана, для которого отметки ещё не выбраны.

    `resolution_source` обязателен: забытый источник не должен стать `confirmed`.
    """

    element_key: str
    kind: str
    mark: str
    storey: str | None
    plan_polygon_mm: Polygon2D
    elevation_candidates: tuple[ElevationCandidate, ...]
    evidence_ids: tuple[str, ...]
    extra_polygons: tuple[Polygon2D, ...] = ()
    resolution_source: ResolutionSource = field(kw_only=True)
    parameter_sources: ParameterProvenance = field(default_factory=ParameterProvenance)

    def __post_init__(self) -> None:
        _require_source(self.resolution_source)


@dataclass(frozen=True, slots=True)
class ResolutionDecision:
    """Решение резолвера: выбор одного кандидата либо причина отказа."""

    element_key: str
    status: ResolutionStatus
    chosen_candidate_id: str | None
    evidence_ids: tuple[str, ...]
    reason: str
    alternatives: tuple[str, ...] = ()
    resolution_source: ResolutionSource | None = None
    assumptions: tuple[AssumptionRef, ...] = ()
    rule_package_sha256: str | None = None

    def __post_init__(self) -> None:
        if (self.status == "resolved") != (self.chosen_candidate_id is not None):
            raise ValueError(
                "chosen_candidate_id задаётся тогда и только тогда, "
                "когда status == 'resolved'"
            )
        if self.resolution_source is not None:
            _require_source(self.resolution_source)
        if self.rule_package_sha256 is not None:
            _require_sha256("rule_package_sha256", self.rule_package_sha256)


@dataclass(frozen=True, slots=True)
class ResolvedElement:
    """Элемент с выбранными отметками, готовый к построению.

    `build_id` считается по repr, поэтому источник, допущения и пакет правил входят
    в repr: другое происхождение - другая сборка.
    """

    element_key: str
    global_id: str
    kind: str
    mark: str
    storey: str | None
    plan_polygon_mm: Polygon2D
    bottom_mm: int
    top_mm: int
    evidence_ids: tuple[str, ...]
    decision: ResolutionDecision
    extra_polygons: tuple[Polygon2D, ...] = ()
    resolution_source: ResolutionSource = field(kw_only=True)
    parameter_sources: ParameterProvenance = field(default_factory=ParameterProvenance)
    assumptions: tuple[AssumptionRef, ...] = ()
    rule_package_sha256: str | None = None

    def __post_init__(self) -> None:
        _require_elevations(self.bottom_mm, self.top_mm)
        _require_source(self.resolution_source)
        if self.rule_package_sha256 is not None:
            _require_sha256("rule_package_sha256", self.rule_package_sha256)

    @property
    def has_skill_assumption(self) -> bool:
        """Опирается ли элемент на допущение хотя бы в одном месте происхождения."""
        return (
            self.resolution_source == "skill_assumption"
            or bool(self.assumptions)
            or self.parameter_sources.has_source("skill_assumption")
            # Допущение решения не теряется, даже если его не перенесли в элемент.
            or self.decision.resolution_source == "skill_assumption"
            or bool(self.decision.assumptions)
        )


@dataclass(frozen=True, slots=True)
class ReviewItem:
    """Непостроенный элемент, который должен разобрать человек."""

    element_key: str
    status: ReviewStatus
    reason: str
    evidence_ids: tuple[str, ...]
    alternatives: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BuildResult:
    """Итог построения; полнота всегда указывается явно."""

    build_id: str
    ifc_path: str | None
    ifc_sha256: str | None
    elements: tuple[ResolvedElement, ...]
    review_queue: tuple[ReviewItem, ...]
    complete: bool

    def __post_init__(self) -> None:
        if self.complete and self.skill_assumption_count > 0:
            raise ValueError("complete не может быть True при наличии skill_assumption")

    @property
    def confirmed_count(self) -> int:
        return self._count("confirmed")

    @property
    def auto_parsed_count(self) -> int:
        return self._count("auto_parsed")

    @property
    def ai_resolved_count(self) -> int:
        return self._count("ai_resolved")

    @property
    def rule_derived_count(self) -> int:
        return self._count("rule_derived")

    @property
    def skill_assumption_count(self) -> int:
        """Элементы с любым допущением; могут входить и в другие счётчики."""
        return sum(item.has_skill_assumption for item in self.elements)

    def _count(self, source: ResolutionSource) -> int:
        return sum(item.resolution_source == source for item in self.elements)


@dataclass(frozen=True, slots=True)
class VerificationReport:
    """Независимая проверка файла IFC; ключ объёмов - GlobalId."""

    ifc_sha256: str
    ok: bool
    checked_elements: int
    issues: tuple[str, ...]
    measured_volumes_m3: dict[str, float]

    def __post_init__(self) -> None:
        _require_finite("measured_volumes_m3", *self.measured_volumes_m3.values())


@dataclass(frozen=True, slots=True)
class QuantityLine:
    """Строка ведомости; complete относится ко всей ведомости, а не к строке."""

    line_id: str
    element_key: str
    global_id: str
    kind: str
    mark: str
    net_volume_m3: float
    formula: str
    verified: bool
    complete: bool
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_finite("net_volume_m3", self.net_volume_m3)


def make_element_key(
    project: str, building: str, storey: str, kind: str, mark: str
) -> str:
    """Составить ключ элемента с учётом проекта, здания и этажа."""
    parts = (project, building, storey, kind, mark)
    if any(not part.strip() for part in parts):
        raise ValueError("Пустая часть ключа элемента")
    return ":".join(parts)


def stable_global_id(element_key: str) -> str:
    """Вернуть IfcGloballyUniqueId, зависящий только от ключа элемента.

    128 бит UUID делятся на 22 знака: старший несёт 2 бита, остальные - по 6.
    """
    value = uuid.uuid5(_GLOBAL_ID_NAMESPACE, element_key).int
    return "".join(_IFC_ALPHABET[(value >> shift) & 63] for shift in range(126, -1, -6))
