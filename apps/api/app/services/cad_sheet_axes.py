"""Посадка видов КР по маркам осей: поворот и перенос, без масштаба, зеркала и подгонки по контурам.

Ось вида и ось опоры — прямые. Опора — сетка здания из выпуска базы, а без неё вид самого тома.
Место вида — то, с которым согласно больше всего общих марок; два равных места — отказ.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import combinations

from app.contracts.cad_monolith import (
    MonolithAxesMeta,
    MonolithElementFile,
    MonolithPageFile,
    MonolithPlanView,
)
from app.services import cad_sheet_volumes
from app.services.cad_building3d import AXIS_TOLERANCE_MM, SITE_MIN_AXES
from app.services.cad_building3d_grid import GRID_AGREE_DEG
from app.services.cad_mask_site import _MAX_RESIDUAL_MM
from app.services.model_sheets import normalize_label

Point = tuple[float, float]

# Погрешность float на краю разрыва, мм: точка на самой крайней оси остаётся на своей части.
_TEAR_EDGE_MM = 1e-6


class SkipError(ValueError):
    """Вид или элемент не ставится; текст — причина для человека."""


class AmbiguousError(SkipError):
    """Два места подходят одинаково: такой вид не ставится никуда."""

    def __init__(self, message: str, *, details: dict[str, object] | None = None) -> None:
        super().__init__(message)
        # Чем места отличаются — для диагностики; на выбор места не влияет.
        self.details = details


@dataclass(frozen=True)
class Line:
    """Ось прямой `n·p = d`: единичная нормаль и смещение, мм; Y вверх."""

    n: Point
    d: float
    # У вида — марка, как на листе; у опоры — вид тома, от которого взята ось, у сетки пусто.
    source: str = ""


# Марка без различия кириллицы и латиницы → её места: у сетки здания их бывает несколько.
Lines = dict[str, list[Line]]


@dataclass(frozen=True)
class SheetView:
    key: str
    plan: MonolithPlanView
    elements: list[MonolithElementFile]
    vertical_classes: dict[str, dict[str, object]]
    scale: float
    marks: dict[str, Line]
    # Углы сетки вида, мм: по ним сравниваются два найденных места.
    corners: tuple[Point, ...]
    # Поворот, при котором цифры растут вправо, а буквы вверх.
    upright: float
    # Все марки вида и подтверждена ли каждая линией; движок об этом не писал — `None`.
    flagged: Mapping[str, tuple[Line, bool]] | None = None


@dataclass(frozen=True)
class Tear:
    """Лист с вырезанным куском: оси за разрывом стоят дальше на его длину."""

    # Нормаль этих осей на листе и смещения двух крайних, между которыми разрыв.
    n: Point
    near: float
    far: float
    by: Point
    labels: tuple[str, ...]

    def beyond(self, low: float, high: float) -> bool | None:
        """За разрывом ли отрезок вдоль нормали; `None` — на обеих частях или между ними."""
        ahead = 1 if self.far > self.near else -1
        low, high = sorted((low * ahead, high * ahead))
        main, other = low <= self.near * ahead, high >= self.far * ahead
        return other if main != other else None


@dataclass(frozen=True)
class Seat:
    angle: float
    shift: Point
    # Число согласных марок по X и по Y опоры.
    common: tuple[int, int] = (0, 0)
    residual: float = 0.0
    # Общие марки, которые на опоре стоят иначе.
    dropped: tuple[str, ...] = ()
    # Виды тома, через чьи марки найдено место; пусто — прямо по опоре.
    via: tuple[str, ...] = ()
    tear: Tear | None = None

    def point(self, p: Point) -> Point:
        x, y = _rotate(p, self.angle)
        return x + self.shift[0], y + self.shift[1]

    def line(self, line: Line, source: str = "") -> Line:
        n = _rotate(line.n, self.angle)
        return Line(n, line.d + dot(n, self.shift), source)

    def marks(self, view: SheetView) -> dict[str, Line]:
        """Оси вида на опоре. У листа с разрывом ось без ясной части не опора для соседей."""
        placed: dict[str, Line] = {}
        for label, own in view.marks.items():
            seat = self
            if self.tear and not _across(own.n, self.tear.n):
                d = along(own, self.tear.n)
                beyond = None if d is None else self.tear.beyond(d, d)
                if beyond is None:
                    continue
                seat = self.moved(self.tear.by if beyond else (0.0, 0.0))
            placed[label] = seat.line(own, view.key)
        return placed

    def moved(self, by: Point) -> Seat:
        return replace(self, shift=(self.shift[0] + by[0], self.shift[1] + by[1]), tear=None)

    def part(self, view: SheetView, element: MonolithElementFile) -> Seat:
        """Место элемента: у листа с разрывом — той части, на которой он целиком."""
        if self.tear is None:
            return self
        n, k = self.tear.n, view.scale
        along = [n[0] * x * k - n[1] * y * k for p in element.polygons_pt for x, y in p[0]]
        beyond = self.tear.beyond(min(along), max(along)) if along else None
        if beyond is None:
            raise SkipError("Лист с разрывом: к какой его части относится элемент, не определено")
        return self.moved(self.tear.by if beyond else (0.0, 0.0))

    def ring(self, view: SheetView, ring: list[list[float]]) -> list[Point]:
        """Кольцо маски в метрах опоры, до миллиметра."""
        c, s = _rotate((view.scale / 1000, 0.0), self.angle)
        dx, dy = self.shift[0] / 1000, self.shift[1] / 1000
        return [(round(c * x + s * y + dx, 3), round(s * x - c * y + dy, 3)) for x, y in ring]

    def inverse_point(self, p_mm: Point, view: SheetView) -> Point | None:
        """Точка опоры, мм, на листе: pt от левого верхнего угла, Y вниз — обратно к `ring`.

        `None` — точка в разрыве листа, подходит обеим его частям или координаты не конечны.
        """
        if not (math.isfinite(view.scale) and view.scale > 0):
            return None
        found = self._unplaced(p_mm)
        if self.tear is not None:
            n = self.tear.n
            edge = math.copysign(_TEAR_EDGE_MM, self.tear.far - self.tear.near)
            other = self.moved(self.tear.by)._unplaced(p_mm)
            # Каждая часть ставит точку на лист по-своему; верна та, на которой точка и окажется.
            near, far = dot(n, found) - edge, dot(n, other) + edge
            on_main = self.tear.beyond(near, near) is False
            on_other = self.tear.beyond(far, far) is True
            if on_main == on_other:
                return None
            found = found if on_main else other
        x, y = found[0] / view.scale, -found[1] / view.scale
        return (x, y) if math.isfinite(x) and math.isfinite(y) else None

    def inverse_bbox(
        self, box_mm: tuple[float, float, float, float], view: SheetView
    ) -> tuple[float, float, float, float] | None:
        """Габарит на листе, pt, по четырём углам рамки опоры; угол без места — `None`.

        Проверяются только углы: рамка с углами на разных частях листа накрывает и разрыв.
        """
        x0, y0, x1, y1 = box_mm
        found: list[Point] = []
        for corner in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
            point = self.inverse_point(corner, view)
            if point is None:
                return None
            found.append(point)
        xs, ys = [x for x, _ in found], [y for _, y in found]
        return min(xs), min(ys), max(xs), max(ys)

    def _unplaced(self, p: Point) -> Point:
        """Обратно к `point`: мм листа, Y вверх; разрыв не учитывается."""
        return _rotate((p[0] - self.shift[0], p[1] - self.shift[1]), -self.angle)


@dataclass(frozen=True)
class _Row:
    """Общая марка: нормаль оси вида после поворота и нужный перенос вдоль неё."""

    n: Point
    want: float
    label: str
    source: str


def dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _rotate(p: Point, angle: float) -> Point:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return p[0] * c - p[1] * s, p[0] * s + p[1] * c


def turn(a: Point, b: Point) -> float:
    """Поворот от прямой `b` к прямой `a`, градусы в [−90, 90): у нормали прямой знака нет."""
    angle = math.degrees(math.atan2(a[1], a[0]) - math.atan2(b[1], b[0]))
    return (angle + 90) % 180 - 90


def _across(a: Point, b: Point) -> bool:
    """Направления ближе к перпендикуляру, чем к параллели: место определено с обеих сторон."""
    return abs(a[0] * b[1] - a[1] * b[0]) > abs(dot(a, b))


def along(line: Line, n: Point) -> float | None:
    """Смещение оси вдоль нормали `n`; ось другого направления — `None`."""
    if abs(turn(line.n, n)) > GRID_AGREE_DEG:
        return None
    return line.d if dot(line.n, n) > 0 else -line.d


def view_of(page: MonolithPageFile, element: MonolithElementFile) -> str:
    """Номер рамки элемента. Движок пишет «лист.вид», у листа двух корпусов — «лист.вид.корпус»."""
    name = str(element.details.get("view", ""))
    head, _, tail = name.partition(".")
    return (tail if tail and head == str(page.page) else name).partition(".")[0]


def _marks(axes: MonolithAxesMeta, scale: float) -> list[tuple[bool, str, Line]]:
    """Марки сетки прямыми: семейство X или Y, подпись, прямая в мм листа с Y вверх."""
    turned = axes.rotation_deg == 90
    c, s = _rotate((1.0, 0.0), axes.tilt_deg)
    normals = ((c, -s), (-s, -c))
    return [
        (is_x, name, Line(normals[is_x == turned], value * scale, name))
        for is_x, family in ((True, axes.x_pt), (False, axes.y_pt))
        for name, value in family.items()
    ]


def _single(grids: Iterable[list[tuple[bool, str, Line]]]) -> dict[str, Line]:
    """Марки всех сеток вида, стоящие на нём в одном месте."""
    found = [(normalize_label(name), line) for marks in grids for _, name, line in marks]
    repeated = Counter(label for label, _ in found)
    return {label: line for label, line in found if repeated[label] == 1}


def sheet_view(page: MonolithPageFile, plan: MonolithPlanView, key: str) -> SheetView:
    if plan.roi is not None:
        # «вид.корпус»: у каждой сетки свой масштаб, а корпуса элементов движок не называет.
        named = [k for k in page.diagnostics.view_scales if k.partition(".")[0] == str(plan.roi)]
        if len(named) > 1:
            raise SkipError(f"На виде сетки нескольких корпусов: {len(named)}")
    scale = cad_sheet_volumes._scale(page, plan.roi)
    if scale is None:
        raise SkipError("Масштаб вида не подтверждён")
    regions = page.diagnostics.region_candidates
    if plan.roi is None:
        axes = page.axes
        region = regions[0] if len(regions) == 1 and regions[0].axes == axes else None
    else:
        region = next((r for r in regions if r.roi == plan.roi), None)
        axes = region.axes if region else None
    if axes is None or axes.rotation_deg not in (0, 90):
        raise SkipError("На виде нет сетки осей")
    # Как при обычной посадке: марка с замечанием или без подтверждённой линии не опора.
    confirmed: set[str] | None = None
    if region and region.line_confirmed_marks:
        held = {warning.split(":")[0] for warning in region.marker_warnings}
        confirmed = set(region.line_confirmed_marks) - held

    second = region.second_axes if region else []
    every = [
        _marks(grid, scale)
        for grid in (axes, *(grid for grid in second if grid.rotation_deg in (0, 90)))
    ]
    usable = [[m for m in marks if confirmed is None or m[1] in confirmed] for marks in every]
    main = usable[0]
    sides = [[line for is_x, _, line in main if is_x is side] for side in (True, False)]
    if not all(sides):
        raise SkipError("На виде нет марок осей по обеим сторонам сетки")
    # Марка в двух местах вида ничего не доказывает.
    marks = _single(usable)
    (nx, xs), (ny, ys) = ((side[0].n, sorted(line.d for line in side)) for side in sides)
    return SheetView(
        key,
        plan,
        [e for e in page.elements if plan.roi is None or view_of(page, e) == str(plan.roi)],
        page.diagnostics.vertical_classes,
        scale,
        marks,
        tuple(
            (nx[0] * a + ny[0] * b, nx[1] * a + ny[1] * b)
            for a in (xs[0], xs[-1])
            for b in (ys[0], ys[-1])
        ),
        axes.tilt_deg - (90 if axes.rotation_deg == 90 else 0),
        None
        if confirmed is None
        else {label: (line, line.source in confirmed) for label, line in _single(every).items()},
    )


def anchor_seat(view: SheetView) -> Seat:
    """Опорный вид тома: цифры растут вправо, буквы вверх, начало — угол листа."""
    seat = Seat(view.upright, (0.0, 0.0))
    flat = sum(abs(n[0]) >= abs(n[1]) for n in (seat.line(m).n for m in view.marks.values()))
    return replace(seat, common=(flat, len(view.marks) - flat))


def _solve(rows: Iterable[_Row]) -> Point | None:
    """Перенос наименьшими квадратами по `n·t = want`; одной стороны сетки мало."""
    rows = list(rows)
    if not any(_across(a.n, b.n) for a, b in combinations(rows, 2)):
        return None
    xx, xy, yy = (math.fsum(r.n[i] * r.n[j] for r in rows) for i, j in ((0, 0), (0, 1), (1, 1)))
    x, y = (math.fsum(r.n[i] * r.want for r in rows) for i in (0, 1))
    det = xx * yy - xy * xy
    return (yy * x - xy * y) / det, (xx * y - xy * x) / det


def _agreed(rows: Iterable[_Row], shift: Point) -> dict[str, tuple[float, _Row]]:
    """Марки, согласные с переносом: каждая считается один раз, по ближайшей оси опоры."""
    found: dict[str, tuple[float, _Row]] = {}
    for row in rows:
        gap = abs(dot(row.n, shift) - row.want)
        if gap <= _MAX_RESIDUAL_MM and (row.label not in found or gap < found[row.label][0]):
            found[row.label] = gap, row
    return found


def _settled(rows: list[_Row], shift: Point) -> tuple[Point, dict[str, tuple[float, _Row]]] | None:
    """Место по всем согласным маркам. Невязка каждой — в допуске, лишние отброшены."""
    first = _solve(row for _, row in _agreed(rows, shift).values())
    if first is None:
        return None
    agreed = _agreed(rows, first)
    while True:
        kept = [row for _, row in agreed.values()]
        found = _solve(kept)
        if found is None:
            return None
        agreed = _agreed(kept, found)
        if len(agreed) == len(kept):
            return found, agreed


def fit(view: SheetView, target: Lines) -> Seat:
    """Место вида на опоре; нет единственного — `SkipError` с причиной."""
    pairs = [(label, own, to) for label, own in view.marks.items() for to in target.get(label, ())]
    common = {label for label, _, _ in pairs}
    if len(common) < SITE_MIN_AXES:
        raise SkipError(f"Общих марок осей {len(common)}, нужно не меньше {SITE_MIN_AXES}")
    seats: list[tuple[int, Seat]] = []
    top = SITE_MIN_AXES
    crossed = False
    for angle, group in _angles(pairs):
        rows: list[_Row] = []
        for label, own, to in group:
            n = _rotate(own.n, angle)
            sign = 1 if dot(n, to.n) > 0 else -1
            rows.append(_Row(n, sign * to.d - own.d, label, to.source))
        guesses = [
            (len(_agreed(rows, shift)), shift)
            for a, b in combinations(rows, 2)
            if a.label != b.label and (shift := _solve((a, b)))
        ]
        crossed = crossed or bool(guesses)
        for votes, guess in sorted(guesses, reverse=True):
            if votes < top:
                break
            if (settled := _settled(rows, guess)) is None or len(settled[1]) < top:
                continue
            shift, agreed = settled
            top = len(agreed)
            flat = sum(abs(row.n[0]) >= abs(row.n[1]) for _, row in agreed.values())
            seat = Seat(
                angle % 360,
                shift,
                (flat, top - flat),
                max(gap for gap, _ in agreed.values()),
                tuple(view.marks[label].source for label in sorted(common - agreed.keys())),
                tuple(sorted({row.source for _, row in agreed.values()} - {""})),
            )
            seats.append((top, seat))
    best = [seat for votes, seat in seats if votes == top]
    if not crossed:
        raise SkipError("Общие марки осей только по одной стороне сетки")
    if not best:
        raise SkipError(f"Общие марки осей не сходятся в допуске {_MAX_RESIDUAL_MM:.0f} мм")
    # Совпасть могут и чужие оси: место, против которого больше общих марок, чем за, не место.
    if 2 * top < len(common):
        raise SkipError(f"Сошлось марок осей {top} из {len(common)} общих")
    seat = min(best, key=lambda s: s.residual)
    # Два решения об одном месте расходятся не больше чем на два допуска.
    if any(
        math.dist(seat.point(p), other.point(p)) > 2 * _MAX_RESIDUAL_MM
        for other in best
        for p in view.corners
    ):
        # Кандидат — решение, а не место: одно место находят несколько пар осей. Углы и невязки
        # стоят в одном порядке, по кандидатам.
        ranked = sorted((round(s.angle, 3) % 360, round(s.residual, 3)) for s in best)
        apart = max(math.dist(seat.point(p), s.point(p)) for s in best for p in view.corners)
        details: dict[str, object] = {
            "top": top,
            "common_total": len(common),
            "candidate_count": len(best),
            "angles_deg": [angle for angle, _ in ranked],
            "residuals_mm": [residual for _, residual in ranked],
            "max_corner_distance_mm": round(apart, 3),
            # Марки как на листе, отброшенные хотя бы одним кандидатом.
            "dropped_labels": sorted({name for s in best for name in s.dropped}),
        }
        raise AmbiguousError(
            f"Место неоднозначно: {top} марок осей сходятся в двух местах", details=details
        )
    return _torn(seat, pairs)


def _torn(seat: Seat, pairs: list[tuple[str, Line, Line]]) -> Seat:
    """Спорящие марки, согласные между собой и стоящие по одну сторону от остальных, — разрыв."""
    moves: list[tuple[Line, float]] = []
    for _, own, to in pairs:
        line = seat.line(own)
        d = along(to, line.n) if own.source in seat.dropped else None
        # Ближе допуска «Здания» это та же ось, построенная чуть иначе, а не вырезанный кусок.
        if d is not None and abs(d - line.d) > AXIS_TOLERANCE_MM:
            moves.append((own, d - line.d))
    best: dict[str, tuple[Line, float]] = {}
    for first, move in moves:
        found = {
            own.source: (own, other)
            for own, other in moves
            if along(own, first.n) is not None and abs(other - move) <= _MAX_RESIDUAL_MM
        }
        best = max(best, found, key=len)
    # Доказательство то же, что у места вида; меньше — марки просто названы спорящими.
    if len(best) < SITE_MIN_AXES:
        return seat
    n = next(iter(best.values()))[0].n
    stay = [along(own, n) for _, own, _ in pairs if own.source not in seat.dropped]
    kept = [d for d in stay if d is not None]
    gone = [d for own, _ in best.values() if (d := along(own, n)) is not None]
    if kept and max(kept) < min(gone):
        near, far = max(kept), min(gone)
    elif kept and min(kept) > max(gone):
        near, far = min(kept), max(gone)
    else:
        return seat
    way, move = _rotate(n, seat.angle), statistics.median(move for _, move in best.values())
    return replace(
        seat,
        dropped=tuple(name for name in seat.dropped if name not in best),
        tear=Tear(n, near, far, (way[0] * move, way[1] * move), tuple(sorted(best))),
    )


def _angles(
    pairs: Sequence[tuple[str, Line, Line]],
) -> list[tuple[float, list[tuple[str, Line, Line]]]]:
    """Возможные повороты вида и пары осей, которые каждому отвечают."""
    turns = [turn(to.n, own.n) for _, own, to in pairs]
    found: list[tuple[float, list[tuple[str, Line, Line]]]] = []
    seen: list[float] = []

    def off(a: float, b: float) -> float:
        return (a - b + 90) % 180 - 90

    for first in turns:
        if any(abs(off(first, other)) <= GRID_AGREE_DEG for other in seen):
            continue
        seen.append(first)
        near = [i for i, other in enumerate(turns) if abs(off(other, first)) <= GRID_AGREE_DEG]
        angle = first + statistics.median(off(turns[i], first) for i in near)
        group = [pairs[i] for i in near]
        found += [(angle, group), (angle + 180, group)]
    return found


def settle(
    views: Iterable[SheetView], target: Lines
) -> tuple[dict[str, Seat], dict[str, SkipError]]:
    """Виды на опоре и причины отказа. Севший вид добавляет свои марки: через них сядут соседи."""
    lines: Lines = defaultdict(list, {label: list(places) for label, places in target.items()})
    seats: dict[str, Seat] = {}
    waiting = list(views)
    while True:
        refused: dict[str, SkipError] = {}
        placed: list[SheetView] = []
        for view in waiting:
            try:
                seats[view.key] = fit(view, lines)
                placed.append(view)
            except SkipError as exc:
                refused[view.key] = exc
        if not placed or not refused:
            return seats, refused
        for view in placed:
            for label, line in seats[view.key].marks(view).items():
                lines[label].append(line)
        waiting = [view for view in waiting if view.key in refused]


def anchor_lines(view: SheetView, seat: Seat) -> Lines:
    return {label: [seat.line(line)] for label, line in view.marks.items()}
