"""Привязка плана стадии П и относительных отметок к координатам эталона."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, fields, replace
from itertools import combinations
from statistics import fmean, median
from typing import TYPE_CHECKING

from .skill_registry import _number, _object, _string, _strings

if TYPE_CHECKING:
    from .reference_normalizer import NormalizedReferenceElement, Point
    from .stage_matcher import StagePElement

XY = tuple[float, float]
_MIN_SPAN_MM = 1000.0
_MIN_TRANSVERSE_MM = 500.0
_HOMOGLYPHS = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")
_ELEVATION = re.compile(r"(?<![+±-])([+±-]*)(?<![\d.,])(\d+)[.,](\d{3})(?!\d)")


class RegistrationError(ValueError):
    """Недостаточная или противоречивая привязка останавливает сверку."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"HOLD_DO_NOT_GUESS: {reason}")


def _finite(*values: float) -> None:
    if not all(math.isfinite(v) for v in values):
        raise RegistrationError("Неконечное число в данных привязки")


@dataclass(frozen=True, slots=True)
class AxisLine:
    label: str
    start_mm: XY
    end_mm: XY

    def __post_init__(self) -> None:
        label = " ".join(self.label.split()).upper().translate(_HOMOGLYPHS)
        _finite(*self.start_mm, *self.end_mm)
        if not label or not math.dist(self.start_mm, self.end_mm):
            raise RegistrationError("Ось без метки или направления")
        object.__setattr__(self, "label", label)


@dataclass(frozen=True, slots=True)
class PlanTransform2D:
    a: float
    b: float
    tx_mm: float
    ty_mm: float
    scale: float
    rotation_deg: float
    max_residual_mm: float
    matched_axes: tuple[str, ...]

    def __post_init__(self) -> None:
        det = self.a * self.a + self.b * self.b
        _finite(
            det,
            self.tx_mm,
            self.ty_mm,
            self.scale,
            self.rotation_deg,
            self.max_residual_mm,
        )
        angle = math.degrees(math.atan2(self.b, self.a))
        if (
            det <= 0
            or not math.isclose(self.scale, math.hypot(self.a, self.b))
            or abs(math.remainder(self.rotation_deg - angle, 360.0)) > 1e-8
            or self.max_residual_mm < 0
        ):
            raise RegistrationError("Противоречивые параметры преобразования плана")

    def apply_point(self, x: float, y: float) -> XY:
        point = (
            self.a * x - self.b * y + self.tx_mm,
            self.b * x + self.a * y + self.ty_mm,
        )
        _finite(*point)
        return point

    def apply_bbox(
        self, min_mm: Point, max_mm: Point, z_offset_mm: float = 0.0
    ) -> tuple[Point, Point]:
        corners = [
            self.apply_point(x, y)
            for x in (min_mm[0], max_mm[0])
            for y in (min_mm[1], max_mm[1])
        ]
        xs, ys = zip(*corners)
        return (
            (min(xs), min(ys), min_mm[2] + z_offset_mm),
            (max(xs), max(ys), max_mm[2] + z_offset_mm),
        )


@dataclass(frozen=True, slots=True)
class FrameRegistration:
    plan: PlanTransform2D
    z_datum_mm: float = 0.0
    z_residual_mm: float = 0.0
    source: str = "axes"

    def __post_init__(self) -> None:
        _finite(self.z_datum_mm, self.z_residual_mm)
        if self.z_residual_mm < 0 or not self.source.strip():
            raise RegistrationError("Некорректная невязка Z или источник привязки")

    def to_dict(self) -> dict[str, object]:
        plan = asdict(self.plan)
        plan["matched_axes"] = list(self.plan.matched_axes)
        return {
            "plan": plan,
            "z_datum_mm": self.z_datum_mm,
            "z_residual_mm": self.z_residual_mm,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: object) -> FrameRegistration:
        try:
            frame = _object(data, "registration", fields(cls))
            raw = _object(frame["plan"], "plan", fields(PlanTransform2D))
            plan = PlanTransform2D(
                a=_number(raw["a"], "a"),
                b=_number(raw["b"], "b"),
                tx_mm=_number(raw["tx_mm"], "tx_mm"),
                ty_mm=_number(raw["ty_mm"], "ty_mm"),
                scale=_number(raw["scale"], "scale"),
                rotation_deg=_number(raw["rotation_deg"], "rotation_deg"),
                max_residual_mm=_number(raw["max_residual_mm"], "max_residual_mm"),
                matched_axes=_strings(raw["matched_axes"], "matched_axes"),
            )
            return cls(
                plan=plan,
                z_datum_mm=_number(frame.get("z_datum_mm", 0), "z_datum_mm"),
                z_residual_mm=_number(frame.get("z_residual_mm", 0), "z_residual_mm"),
                source=_string(frame.get("source", "axes"), "source"),
            )
        except RegistrationError:
            raise
        except (TypeError, ValueError) as exc:
            raise RegistrationError(str(exc)) from exc


def _index_axes(axes: Iterable[AxisLine]) -> dict[str, AxisLine]:
    index: dict[str, AxisLine] = {}
    for axis in axes:
        if axis.label in index:
            raise RegistrationError(f"Повтор метки оси {axis.label}")
        index[axis.label] = axis
    return index


def _direction(axis: AxisLine) -> XY:
    dx = axis.end_mm[0] - axis.start_mm[0]
    dy = axis.end_mm[1] - axis.start_mm[1]
    length = math.hypot(dx, dy)
    return dx / length, dy / length


def _intersection(first: AxisLine, second: AxisLine) -> XY | None:
    ux, uy = _direction(first)
    vx, vy = _direction(second)
    sine = ux * vy - uy * vx
    if abs(sine) < 0.15:
        return None
    x, y = first.start_mm
    dx, dy = second.start_mm[0] - x, second.start_mm[1] - y
    distance = (dx * vy - dy * vx) / sine
    return x + ux * distance, y + uy * distance


def _has_span(points: tuple[XY, ...]) -> bool:
    # Проверка границ экономит перебор пар на больших сетках и пучках осей.
    xs, ys = zip(*points)
    dx, dy = max(xs) - min(xs), max(ys) - min(ys)
    if max(dx, dy) >= _MIN_SPAN_MM:
        return True
    if math.hypot(dx, dy) < _MIN_SPAN_MM:
        return False
    return any(math.dist(p, q) >= _MIN_SPAN_MM for p, q in combinations(points, 2))


def _has_transverse_span(points: tuple[XY, ...]) -> bool:
    if len(points) < 3:
        return False
    start, end = max(combinations(points, 2), key=lambda pair: math.dist(*pair))
    x0, y0 = start
    dx, dy = end[0] - x0, end[1] - y0
    threshold = _MIN_TRANSVERSE_MM * math.dist(start, end)
    return any(abs(dx * (y - y0) - dy * (x - x0)) >= threshold for x, y in points)


def _fit(
    pairs: list[tuple[XY, XY]],
    max_residual_mm: float,
    allow_scale: bool,
    matched_axes: tuple[str, ...],
    min_scale: float,
    max_scale: float,
) -> PlanTransform2D:
    _finite(max_residual_mm, min_scale, max_scale)
    if len(pairs) < 2:
        raise RegistrationError("Нужны хотя бы две пары точек")
    for stage, ref in pairs:
        _finite(*stage, *ref)
    left, right = zip(*pairs)
    # По осям разнос задан в эталоне, у явных пар проверяем оба плана.
    if not _has_span(right) or (not matched_axes and not _has_span(left)):
        raise RegistrationError("Разнос точек меньше 1000 мм")
    if allow_scale and not _has_transverse_span(right):
        raise RegistrationError(
            "Для масштаба нужны минимум три точки с поперечным разносом от 500 мм"
        )
    if all(point == left[0] for point in left):
        raise RegistrationError("Точки стадии П совпадают")

    x0, y0 = (fmean(coords) for coords in zip(*left))
    u0, v0 = (fmean(coords) for coords in zip(*right))
    centered = [(x - x0, y - y0, u - u0, v - v0) for (x, y), (u, v) in pairs]
    # МНК в центрированных координатах. При жёсткой привязке нормируем
    # пару коэффициентов поворота до единичной длины.
    dot = math.fsum(x * u + y * v for x, y, u, v in centered)
    cross = math.fsum(x * v - y * u for x, y, u, v in centered)
    denominator = (
        math.fsum(x * x + y * y for x, y, _, _ in centered)
        if allow_scale
        else math.hypot(dot, cross)
    )
    if denominator <= 0:
        raise RegistrationError("Вырожденная конфигурация точек")
    a, b = dot / denominator, cross / denominator
    plan = PlanTransform2D(
        a=a,
        b=b,
        tx_mm=u0 - (a * x0 - b * y0),
        ty_mm=v0 - (b * x0 + a * y0),
        scale=math.hypot(a, b),
        rotation_deg=math.degrees(math.atan2(b, a)),
        max_residual_mm=0.0,
        matched_axes=matched_axes,
    )
    residual = max(math.dist(plan.apply_point(*p), q) for p, q in pairs)
    if residual > max_residual_mm:
        raise RegistrationError(f"Превышена невязка плана ({residual:g} мм)")
    if not min_scale <= plan.scale <= max_scale:
        raise RegistrationError(f"Масштаб вне допустимого диапазона ({plan.scale:g})")
    return replace(plan, max_residual_mm=residual)


def register_by_axes(
    stage_axes: Iterable[AxisLine],
    ref_axes: Iterable[AxisLine],
    *,
    max_residual_mm: float = 50.0,
    allow_scale: bool = True,
    min_scale: float = 0.5,
    max_scale: float = 2.0,
) -> PlanTransform2D:
    stage, ref = _index_axes(stage_axes), _index_axes(ref_axes)
    pairs: list[tuple[XY, XY]] = []
    used: set[str] = set()
    for i, j in combinations(sorted(stage.keys() & ref.keys()), 2):
        p = _intersection(stage[i], stage[j])
        q = _intersection(ref[i], ref[j])
        if p is not None and q is not None:
            pairs.append((p, q))
            used.update((i, j))
    return _fit(
        pairs, max_residual_mm, allow_scale, tuple(sorted(used)), min_scale, max_scale
    )


def register_by_control_points(
    pairs: Iterable[tuple[XY, XY]],
    *,
    max_residual_mm: float = 50.0,
    allow_scale: bool = False,
    min_scale: float = 0.5,
    max_scale: float = 2.0,
) -> PlanTransform2D:
    return _fit(list(pairs), max_residual_mm, allow_scale, (), min_scale, max_scale)


def parse_storey_elevation_mm(storey_name: str | None) -> float | None:
    """Три дробные цифры в метрах задают целое число миллиметров."""
    name = (storey_name or "").replace("−", "-")
    elevations: set[float] = set()
    for sign, metres, fraction in _ELEVATION.findall(name):
        # Учитываем и неподписанную вторую границу диапазона.
        if sign in {"+", "-"}:
            elevations.add(float(sign + metres + fraction))
        elif sign in {"", "±"} and metres == "0" and fraction == "000":
            elevations.add(0.0)
        else:
            return None
    if len(elevations) != 1:
        return None
    value = elevations.pop()
    return value if math.isfinite(value) else None


def estimate_z_datum_mm(
    references: Iterable[NormalizedReferenceElement],
    *,
    max_residual_mm: float = 25.0,
    min_storeys: int = 2,
) -> tuple[float, float, int]:
    _finite(max_residual_mm)
    levels: set[tuple[float, float]] = set()
    for ref in references:
        # При расхождении нормализатор сохраняет высоту этажа по низу элемента.
        if (
            ref.storey_elevation_mm is None
            or "storey_z_mismatch" in ref.bim_defect_codes
        ):
            continue
        relative = parse_storey_elevation_mm(ref.container_storey)
        if relative is not None:
            offset = ref.storey_elevation_mm - relative
            _finite(offset)
            levels.add((relative, offset))

    # Секции в пределах 1 мм дают один голос, но невязку проверяем по всем.
    groups: list[list[float]] = []
    start = -math.inf
    for relative, offset in sorted(levels):
        if relative - start > 1.0:
            groups.append([])
            start = relative
        groups[-1].append(offset)
    if min_storeys < 1 or len(groups) < min_storeys:
        raise RegistrationError("Недостаточно этажей с однозначной отметкой")
    datum = median(median(group) for group in groups)
    residual = max(abs(offset - datum) for _, offset in levels)
    _finite(datum, residual)
    if residual > max_residual_mm:
        raise RegistrationError(f"Несогласованный базис Z (невязка {residual:g} мм)")
    return datum, residual, len(groups)


def transform_stage_elements(
    elements: Iterable[StagePElement], registration: FrameRegistration
) -> list[StagePElement]:
    result: list[StagePElement] = []
    dz = registration.z_datum_mm
    for element in elements:
        low, high = registration.plan.apply_bbox(
            element.bbox_min_mm, element.bbox_max_mm, dz
        )
        parameters = dict(element.parameters_mm)
        parameters["bottom_mm"] = (
            parameters.get("bottom_mm", element.bbox_min_mm[2]) + dz
        )
        parameters["top_mm"] = parameters.get("top_mm", element.bbox_max_mm[2]) + dz
        _finite(low[2], high[2], parameters["bottom_mm"], parameters["top_mm"])
        result.append(
            replace(
                element, bbox_min_mm=low, bbox_max_mm=high, parameters_mm=parameters
            )
        )
    return result
