"""Неизменяемые контракты скрининга плит: плита -> сетка -> аудит опор -> итог.

Единицы СИ: метры, кН, кН·м/м, кПа. Только стандартная библиотека.
"""

import hashlib
import json
import math
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from itertools import pairwise
from typing import Final, Literal, get_args

SCHEMA_VERSION: Final = 1
CORE_VERSION: Final = "0.1.0"
# Больший зазор между опорой и узлами сетки означает, что опора потеряна.
DEFAULT_SUPPORT_GAP_TOLERANCE_M: Final = 0.08
# Граница применимости линейной теории: w / L <= 1/100.
LINEAR_DEFLECTION_SPAN_LIMIT: Final = 1.0 / 100.0
LEGAL_DISCLAIMER: Final = (
    "Предварительный скрининг. Не является расчётом несущей способности, "
    "не заменяет расчёт в сертифицированном ПО и заключение ответственного "
    "конструктора, не предназначен для экспертизы."
)

SupportKind = Literal["wall", "pylon", "column", "edge_simple", "edge_clamped"]
SupportStatus = Literal["supported", "excluded_explicit", "hold_gap_exceeded"]
AuditStatus = Literal["ok", "hold_supports_incomplete", "out_of_linear_range", "error"]

Point2D = tuple[float, float]

# Контур меньшей площади считается вырожденным, м².
_MIN_AREA_M2: Final = 1e-9


def _require_finite(name: str, *values: float) -> None:
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"{name}: число должно быть конечным")


def _require_positive(name: str, value: float) -> None:
    _require_finite(name, value)
    if value <= 0:
        raise ValueError(f"{name}: число должно быть положительным")


def _require_non_negative(name: str, value: float) -> None:
    _require_finite(name, value)
    if value < 0:
        raise ValueError(f"{name}: число не может быть отрицательным")


def _require_text(name: str, value: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{name}: требуется строка")
    if not value.strip():
        raise ValueError(f"{name}: пустая строка")


def _require_unique(name: str, ids: Iterable[str]) -> None:
    repeated = sorted(key for key, count in Counter(ids).items() if count > 1)
    if repeated:
        raise ValueError(f"{name}: повторяются {', '.join(repeated)}")


def _require_points(name: str, points: tuple[Point2D, ...], minimum: int) -> None:
    if len(points) < minimum:
        raise ValueError(f"{name}: требуется точек не меньше {minimum}")
    for x, y in points:
        _require_finite(name, x, y)


def _require_polygon(name: str, points: tuple[Point2D, ...]) -> None:
    _require_points(name, points, 3)
    doubled = sum(
        x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in pairwise((*points, points[0]))
    )
    if abs(doubled) / 2.0 < _MIN_AREA_M2:
        raise ValueError(f"{name}: площадь контура равна нулю")


@dataclass(frozen=True, slots=True)
class OpeningSpec:
    """Отверстие в плите."""

    opening_id: str
    polygon_m: tuple[Point2D, ...]

    def __post_init__(self) -> None:
        _require_text("opening_id", self.opening_id)
        _require_polygon("polygon_m", self.polygon_m)


@dataclass(frozen=True, slots=True)
class SupportSpec:
    """Опора плиты.

    Одна точка - точечная опора (`column`, `pylon`), две - отрезок. Три и больше:
    для `wall`, `pylon`, `column` - замкнутый контур сечения, для `edge_*` -
    незамкнутая ломаная вдоль края. Ломаная ось стены передаётся отдельными отрезками.
    """

    support_id: str
    kind: SupportKind
    segment_or_polygon_m: tuple[Point2D, ...]
    excluded_reason: str | None = None

    def __post_init__(self) -> None:
        _require_text("support_id", self.support_id)
        if self.kind not in get_args(SupportKind):
            raise ValueError("kind: недопустимый вид опоры")
        if self.excluded_reason is not None and not isinstance(
            self.excluded_reason, str
        ):
            raise TypeError("excluded_reason: требуется строка")
        minimum = 1 if self.kind in ("column", "pylon") else 2
        _require_points("segment_or_polygon_m", self.segment_or_polygon_m, minimum)


@dataclass(frozen=True, slots=True)
class PlateProvenance:
    """Идентификаторы источника плиты и версия расчётного ядра."""

    revision_id: str | None = None
    masks_job_id: str | None = None
    global_id: str | None = None
    core_version: str = CORE_VERSION

    def __post_init__(self) -> None:
        for name, value in (
            ("revision_id", self.revision_id),
            ("masks_job_id", self.masks_job_id),
            ("global_id", self.global_id),
        ):
            if value is not None:
                _require_text(name, value)
        _require_text("core_version", self.core_version)

    def to_dict(self) -> dict[str, str | None]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class PlateSpec:
    """Плита с нагрузкой, опорами и отверстиями - вход скрининга."""

    plate_id: str
    outer_polygon_m: tuple[Point2D, ...]
    thickness_m: float
    e_modulus_kpa: float
    nu: float
    load_q_kpa: float
    span_l_m: float
    supports: tuple[SupportSpec, ...] = ()
    openings: tuple[OpeningSpec, ...] = ()
    winkler_k_kpa_m: float = 0.0

    def __post_init__(self) -> None:
        _require_text("plate_id", self.plate_id)
        _require_polygon("outer_polygon_m", self.outer_polygon_m)
        _require_positive("thickness_m", self.thickness_m)
        _require_positive("e_modulus_kpa", self.e_modulus_kpa)
        _require_finite("nu", self.nu)
        if not 0 <= self.nu < 0.5:
            raise ValueError("nu: требуется 0 <= nu < 0.5")
        _require_finite("load_q_kpa", self.load_q_kpa)
        _require_positive("span_l_m", self.span_l_m)
        _require_non_negative("winkler_k_kpa_m", self.winkler_k_kpa_m)
        _require_unique("supports", (item.support_id for item in self.supports))
        _require_unique("openings", (item.opening_id for item in self.openings))


@dataclass(frozen=True, slots=True)
class MeshSpec:
    """Шаг сетки и уровень её измельчения."""

    mesh_h_m: float
    refinement_level: int = 1

    def __post_init__(self) -> None:
        _require_positive("mesh_h_m", self.mesh_h_m)
        if self.refinement_level < 1:
            raise ValueError("refinement_level: уровень начинается с 1")


@dataclass(frozen=True, slots=True)
class SupportAuditEntry:
    """Результат проверки одной опоры."""

    support_id: str
    kind: SupportKind
    status: SupportStatus
    nearest_gap_m: float | None
    matched_node_count: int
    reason: str

    def __post_init__(self) -> None:
        _require_text("support_id", self.support_id)
        if self.kind not in get_args(SupportKind):
            raise ValueError("kind: недопустимый вид опоры")
        if self.status not in get_args(SupportStatus):
            raise ValueError("status: недопустимое состояние опоры")
        if self.nearest_gap_m is not None:
            _require_non_negative("nearest_gap_m", self.nearest_gap_m)
        _require_non_negative("matched_node_count", self.matched_node_count)
        if (self.status == "supported") != (self.matched_node_count > 0):
            raise ValueError(
                "matched_node_count больше нуля тогда и только тогда, "
                "когда status == 'supported'"
            )
        if self.status == "excluded_explicit":
            _require_text("reason", self.reason)


@dataclass(frozen=True, slots=True)
class SupportAuditReport:
    """Сводка аудита; счётчики обязаны совпадать со строками."""

    entries: tuple[SupportAuditEntry, ...]
    tolerance_m: float
    total_supports: int
    supported_count: int
    excluded_count: int
    hold_count: int
    ok: bool

    def __post_init__(self) -> None:
        _require_non_negative("tolerance_m", self.tolerance_m)
        _require_unique("entries", (item.support_id for item in self.entries))
        counts = Counter(item.status for item in self.entries)
        expected = (
            len(self.entries),
            counts["supported"],
            counts["excluded_explicit"],
            counts["hold_gap_exceeded"],
        )
        actual = (
            self.total_supports,
            self.supported_count,
            self.excluded_count,
            self.hold_count,
        )
        if actual != expected:
            raise ValueError("счётчики аудита не совпадают со строками entries")
        if self.ok and self.hold_count > 0:
            raise ValueError("ok не может быть True, если есть потерянные опоры")
        if self.ok and self.supported_count == 0:
            raise ValueError("ok не может быть True без подтверждённых опор")


@dataclass(frozen=True, slots=True)
class SolveMetrics:
    """Показатели решения; `solve_time_s` в хэш результата не входит."""

    max_deflection_m: float
    max_abs_mx_knm_m: float
    max_abs_my_knm_m: float
    max_abs_mxy_knm_m: float
    equilibrium_imbalance: float
    node_count: int
    element_count: int
    solve_time_s: float

    def __post_init__(self) -> None:
        _require_finite("max_deflection_m", self.max_deflection_m)
        _require_finite("equilibrium_imbalance", self.equilibrium_imbalance)
        for name, value in (
            ("max_abs_mx_knm_m", self.max_abs_mx_knm_m),
            ("max_abs_my_knm_m", self.max_abs_my_knm_m),
            ("max_abs_mxy_knm_m", self.max_abs_mxy_knm_m),
            ("node_count", self.node_count),
            ("element_count", self.element_count),
            ("solve_time_s", self.solve_time_s),
        ):
            _require_non_negative(name, value)


@dataclass(frozen=True, slots=True)
class StructuralAuditResult:
    """Итог скрининга; документом для сдачи не бывает никогда."""

    schema_version: int
    plate_id: str
    status: AuditStatus
    support_audit: SupportAuditReport
    metrics: SolveMetrics | None
    issues: tuple[str, ...] = ()
    disclaimer: str = LEGAL_DISCLAIMER
    submission_ready: Literal[False] = False

    def __post_init__(self) -> None:
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"schema_version: поддерживается только {SCHEMA_VERSION}")
        _require_text("plate_id", self.plate_id)
        if self.status not in get_args(AuditStatus):
            raise ValueError("status: недопустимое состояние результата")
        if self.status == "ok" and not self.support_audit.ok:
            raise ValueError("status 'ok' недопустим: аудит опор не пройден")
        if self.status == "ok" and self.metrics is None:
            raise ValueError("status 'ok' недопустим без показателей решения")
        if self.disclaimer != LEGAL_DISCLAIMER:
            raise ValueError("disclaimer: юридическую подпись менять нельзя")
        if self.submission_ready is not False:
            raise ValueError("submission_ready всегда False")

    def result_sha256(self) -> str:
        """Вернуть SHA-256 канонического JSON без времени решения."""
        payload = asdict(self)
        if payload["metrics"] is not None:
            del payload["metrics"]["solve_time_s"]
        canonical = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def check_linear_range(
    max_deflection_m: float,
    thickness_m: float,
    span_l_m: float,
    *,
    span_ratio_limit: float = LINEAR_DEFLECTION_SPAN_LIMIT,
) -> tuple[bool, str | None]:
    """Проверить, применима ли линейная теория; при отказе вернуть причину."""
    values = (max_deflection_m, thickness_m, span_l_m, span_ratio_limit)
    if not all(math.isfinite(value) for value in values):
        return False, "прогиб, толщина, пролёт или предел - не конечное число"
    if thickness_m <= 0 or span_l_m <= 0 or span_ratio_limit <= 0:
        return False, "толщина, пролёт и предел должны быть положительными"
    deflection = abs(max_deflection_m)
    if deflection > thickness_m:
        return False, f"w > h: прогиб {deflection:.4g} м, толщина {thickness_m:.4g} м"
    ratio = deflection / span_l_m
    if ratio > span_ratio_limit:
        return False, f"w / L = {ratio:.4g} больше предела {span_ratio_limit:.4g}"
    return True, None
