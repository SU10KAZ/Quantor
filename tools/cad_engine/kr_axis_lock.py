"""Контроль переноса по подтверждённым осям КР в местных координатах модели."""

import hashlib
import json
import math
from itertools import combinations
from typing import Literal, NamedTuple, TypedDict

type Grid = dict[str, list[float]]
_LIMIT_MM = 1.0
_PARALLEL_EPS = 1e-9  # Допуск на синус угла из-за вычислений с нормалями.


class Result(TypedDict):
    ok: bool
    code: str
    shift_mm: list[float] | None
    max_residual_mm: float | None
    common: int
    accepted: Literal[False]


class _Line(NamedTuple):
    x: float
    y: float
    d: float

    def cross(self, other: "_Line") -> float:
        return self.x * other.y - self.y * other.x

    def along(self, other: "_Line") -> float:
        """Смещение параллельной прямой в направлении этой нормали."""
        return other.d if self.x * other.x + self.y * other.y > 0 else -other.d


def _normalize(lines: Grid) -> dict[str, _Line]:
    if not isinstance(lines, dict):
        raise ValueError("Ожидается словарь осей")  # noqa: TRY004 — единый отказ fingerprint для некорректной сетки.
    result: dict[str, _Line] = {}
    for mark, values in lines.items():
        if not isinstance(mark, str) or not mark.strip():
            raise ValueError("Некорректная марка")
        if (
            not isinstance(values, list)
            or len(values) != 3
            or any(type(v) not in (int, float) for v in values)
        ):
            raise ValueError("Ожидаются три числа на ось")
        try:
            x, y, d = map(float, values)
        except OverflowError as exc:
            raise ValueError("Коэффициент вне диапазона") from exc
        length = math.hypot(x, y)
        if not math.isfinite(length) or length < math.ulp(1.0):
            raise ValueError("Некорректная нормаль")
        # Старшая по модулю компонента положительна. Убираем также знак нуля.
        scale = math.copysign(length, x if abs(x) >= abs(y) else y)
        d /= scale
        if not math.isfinite(d) or math.ulp(d) >= _LIMIT_MM:
            raise ValueError("Потеря миллиметровой точности")
        result[mark] = _Line(x / scale or 0.0, y / scale or 0.0, d or 0.0)
    return result


def fingerprint(lines: Grid) -> str:
    """SHA-256 марок и прямых с их положением. При неверном вводе — ValueError."""
    data = json.dumps(_normalize(lines), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def _support(
    before: dict[str, _Line], after: dict[str, _Line], marks: list[str]
) -> str | None:
    """Две разнесённые параллели в каждом из двух поперечных направлений."""
    supported: set[_Line] = set()
    for i, j in combinations(marks, 2):
        a, b = before[i], before[j]
        c, d = after[i], after[j]
        if abs(a.cross(b)) > _PARALLEL_EPS or abs(c.cross(d)) > _PARALLEL_EPS:
            continue
        gap = a.along(b) - a.d
        other_gap = a.along(d) - a.along(c)
        if gap * other_gap <= 0:
            return "mark_conflict"
        if min(abs(gap), abs(other_gap)) > 2 * _LIMIT_MM:
            supported.add(a)
            supported.add(b)
    # Как в cad_sheet_axes, направления ближе к перпендикуляру, чем к параллели.
    if not any(
        abs(a.cross(b)) > abs(a.x * b.x + a.y * b.y)
        for a, b in combinations(supported, 2)
    ):
        return "weak_grid"
    return None


def solve(before: Grid, after: Grid) -> Result:
    """Прибавить shift_mm к after. common — число точных совпадений марок."""
    common = 0

    def refuse(code: str, residual: float | None = None) -> Result:
        return Result(
            ok=False,
            code=code,
            shift_mm=None,
            max_residual_mm=residual,
            common=common,
            accepted=False,
        )

    try:
        old, new = _normalize(before), _normalize(after)
    except ValueError:
        return refuse("invalid_grid")
    marks = sorted(old.keys() & new.keys())
    common = len(marks)
    if common < 4:
        return refuse("insufficient_common")
    if any(abs(old[m].cross(new[m])) > _PARALLEL_EPS for m in marks):
        return refuse("angle_conflict")
    if reason := _support(old, new, marks):
        return refuse(reason)

    # МНК по всем уравнениям n·shift = d_before − d_after. Выбросы не исключаем.
    rows = [(old[m], old[m].d - old[m].along(new[m])) for m in marks]
    xx = math.fsum(n.x * n.x for n, _ in rows)
    xy = math.fsum(n.x * n.y for n, _ in rows)
    yy = math.fsum(n.y * n.y for n, _ in rows)
    x = math.fsum(n.x * delta for n, delta in rows)
    y = math.fsum(n.y * delta for n, delta in rows)
    det = xx * yy - xy * xy
    dx, dy = (yy * x - xy * y) / det, (xx * y - xy * x) / det
    residual = max(abs(n.x * dx + n.y * dy - delta) for n, delta in rows)
    if residual > _LIMIT_MM:
        return refuse("residual_exceeded", residual)
    return Result(
        ok=True,
        code="axis_candidate",
        shift_mm=[dx, dy],
        max_residual_mm=residual,
        common=common,
        accepted=False,
    )
