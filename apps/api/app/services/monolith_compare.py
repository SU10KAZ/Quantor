"""Монолит одного плана АР против видов КР: посадка по осям листа, бетон по месту, плиты.

Вид КР сажается прямо на оси листа АР, поэтому ошибка постановки корпуса на площадку в сравнение не
входит. Величины - площади сечений в плане; итогов объёмов модуль не касается. Маски плана весят
мегабайты, поэтому наружу отдаются только числа: место вида (`Fit`) и итог (`Comparison`).
"""

from __future__ import annotations

import math
from array import array
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final

from app.contracts.cad_monolith import MonolithElementFile
from app.services import axes_proof, cad_sheet_axes, plan_raster
from app.services.cad_sheet_axes import Seat, SheetView, SkipError
from app.services.cad_sheet_volumes import _PLATES, _UPRIGHTS
from app.services.plan_raster import Mask, Point, Shape

# Ближе - то же место. Складывается из точности посадки: ось листа сходится в 25 мм и столько же
# остаётся на краю плана (`axes_proof.MAX_RESIDUAL_MM`), по полклетки округляет растр каждого листа
# (10 мм), до 15 мм - полтолщины линии, по которой движок ведёт контур (0,3 мм листа 1:100).
PLACE_MM: Final = 50.0
# Связный участок бетона дальше допуска от бетона другого листа - различие, как бы мал он ни был на
# фоне этажа. Меньше 50 × 100 мм - крошка растра на углах контура, а не часть стены.
SPOT_M2: Final = 0.005
# Крошки вместе: сдвиг всех колонн чуть дальше допуска даёт у каждой полоску в одну клетку.
CRUMBS_M2: Final = 0.05
# Сечение всех вертикалей этажа: у стены 200 мм грань, ушедшая на 10 мм с обеих сторон, - 10 %.
# Больше - стены этажа другой толщины, хотя грани в пределах допуска места.
SECTION_SHARE: Final = 0.10
# Край плиты и стоящая на нём стена: стена плана ещё «над плитой».
EDGE_MM: Final = 50.0
# Доля бетона за пределами другого листа, с которой листы показывают разные части этажа.
PARTIAL_SHARE: Final = 0.10
# Два вида КР с общим бетоном больше половины - один и тот же план дважды.
SAME_PLACE_SHARE: Final = 0.5
# Столько крупнейших участков называется осями, остальные - числом.
NAMED_SPOTS: Final = 5
_MM2: Final = 1e6


@dataclass(frozen=True, slots=True)
class ArSheet:
    """План АР в системе «Здания», мм."""

    key: str
    monolith: tuple[Shape, ...]
    masonry: tuple[Shape, ...]
    # Наружный контур плиты; прямоугольник по стенам вместо плиты - `None`.
    slab: tuple[Shape, ...] | None
    slab_mm: int | None
    lines: tuple[axes_proof.Line, ...]
    # Есть ли у осей признак «подтверждена линией» (прежний прогон его не писал).
    flagged: bool
    # Обратное преобразование из мм здания в пункты листа АР.
    to_sheet_pt: Callable[[Point], Point | None] | None = None
    page_size_pt: tuple[float, float] | None = None

    @property
    def target(self) -> cad_sheet_axes.Lines:
        found: cad_sheet_axes.Lines = defaultdict(list)
        for line in self.lines:
            found[line.label].append(_normal(line))
        return found


@dataclass(frozen=True, slots=True)
class Concrete:
    """Стена, колонна или плита листа КР. Кольца сжаты в массивы x, y (pt): в томе полмиллиона
    точек, списками они держали бы 70 МБ весь расчёт."""

    id: str
    element_class: str
    polygons: tuple[tuple[array[float], ...], ...]

    def element(self) -> MonolithElementFile:
        return MonolithElementFile.model_construct(
            id=self.id,
            element_class=self.element_class,
            polygons_pt=[
                [[[x, y] for x, y in zip(ring[::2], ring[1::2], strict=True)] for ring in polygon]
                for polygon in self.polygons
            ],
        )


def concrete(elements: Iterable[MonolithElementFile]) -> tuple[Concrete, ...]:
    """Элементы листа, нужные сверке; балки и участки толщины движка дополняют плиту - не они."""
    return tuple(
        Concrete(
            element.id,
            element.element_class,
            tuple(
                tuple(array("d", (v for point in ring for v in point[:2])) for ring in polygon)
                for polygon in element.polygons_pt
            ),
        )
        for element in elements
        if element.element_class in _PLATES | _UPRIGHTS and not element.engine_part
    )


@dataclass(frozen=True, slots=True)
class Fit:
    """Место вида КР на осях плана АР, без масок."""

    seat: Seat
    # Общие марки с номером секции.
    numbered: int
    # Углы сетки вида на плане АР, мм: по ним сравниваются два места.
    corners: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class Seated:
    """Маски вида КР на осях плана АР: только на время одного сравнения."""

    lines: tuple[axes_proof.Line, ...]
    flagged: bool
    names: Mapping[str, str]
    upright: Mask
    # Плиты вида без отверстий.
    plate: Mask
    openings_m2: float
    plate_mm: int | None
    # Элементы листа с разрывом, часть которых не определена.
    lost: int = 0


@dataclass(frozen=True, slots=True)
class Spot:
    """Связный участок бетона, которого на другом листе нет, и ближайшие к нему оси."""

    m2: float
    axes: str | None
    # Внешние границы клеток участка в мм здания: x_min, y_min, x_max, y_max.
    bbox_mm: tuple[float, float, float, float] | None = None


@dataclass(frozen=True, slots=True)
class Excess:
    """Бетон одного листа, от которого до бетона другого дальше допуска."""

    m2: float
    # Участки крупнее крошки: число, площадь и самые большие.
    count: int
    spots_m2: float
    largest: tuple[Spot, ...]
    # Из них за пределами другого листа.
    outside_m2: float


@dataclass(frozen=True, slots=True)
class Comparison:
    ar_monolith_m2: float
    kr_monolith_m2: float
    # Бетон только в АР и только в КР.
    ar_only: Excess
    kr_only: Excess
    ar_slab_m2: float | None
    kr_slab_m2: float | None
    kr_openings_m2: float
    kr_slab_moved_m2: float
    ar_slab_moved_m2: float
    # Толщины плит видов КР; не прочитана - `None`.
    plates_mm: tuple[int | None, ...]
    # Кладка АР там, где в КР бетон.
    masonry_m2: float
    # Бетон АР, под которым на листе КР нет плиты.
    uncovered_m2: float
    axes_confirmed: bool | None
    # Осей хватило бы, но их марки есть и у других зданий.
    axes_shared: bool
    # Подтверждённая с обеих сторон ось, стоящая в стороне, и на сколько, мм.
    stray: tuple[str, float] | None
    lost: int
    strays: tuple[tuple[str, float], ...] = ()

    @property
    def moved(self) -> bool:
        """Есть бетон не на месте - с любой стороны и независимо от доли в этаже."""
        both = self.kr_only, self.ar_only
        return any(side.count for side in both) or math.fsum(s.m2 for s in both) > CRUMBS_M2

    @property
    def resized(self) -> bool:
        """Места те же, а сечение вертикалей всего этажа другое."""
        gap = abs(self.kr_monolith_m2 - self.ar_monolith_m2)
        return gap > SECTION_SHARE * max(self.kr_monolith_m2, self.ar_monolith_m2)


def _normal(line: axes_proof.Line) -> cad_sheet_axes.Line:
    dx, dy = line.q[0] - line.p[0], line.q[1] - line.p[1]
    size = math.hypot(dx, dy)
    n = (-dy / size, dx / size)
    return cad_sheet_axes.Line(n, cad_sheet_axes.dot(n, line.p))


def as_line(
    label: str, line: cad_sheet_axes.Line, confirmed: bool, near: Point = (0.0, 0.0)
) -> axes_proof.Line:
    """Прямая через ближайшую к `near` точку: у косой оси по ней считается габарит плана."""
    off = cad_sheet_axes.dot(line.n, near) - line.d
    p = (near[0] - line.n[0] * off, near[1] - line.n[1] * off)
    return axes_proof.Line(label, p, (p[0] - line.n[1], p[1] + line.n[0]), confirmed)


def open_ring(ring: Sequence[Point]) -> list[Point]:
    return list(ring[:-1]) if len(ring) > 1 and ring[0] == ring[-1] else list(ring)


def _shapes(seat: Seat, view: SheetView, element: MonolithElementFile) -> tuple[Shape, ...]:
    part = seat.part(view, element)
    return tuple(
        [
            open_ring([(x * 1000, y * 1000) for x, y in part.ring(view, ring)])
            for ring in polygon
            if len(ring) >= 3
        ]
        for polygon in element.polygons_pt
    )


def _area(shapes: Sequence[Shape]) -> float:
    return math.fsum(plan_raster.area_mm2(shape) for shape in shapes) / _MM2


def _outer(shapes: Sequence[Shape]) -> list[Shape]:
    return [[shape[0]] for shape in shapes if shape]


def _plate_mm(view: SheetView, plates: Sequence[tuple[str, float]]) -> int | None:
    """Толщина основной плиты вида: та, что подтверждена у большей части площади."""
    found: dict[int, float] = defaultdict(float)
    for name, area in plates:
        plate = view.plan.plates.get(name)
        if plate is not None and plate.mm is not None and plate.confirmed:
            found[plate.mm] += area
    total = math.fsum(area for _name, area in plates)
    best = max(found, key=lambda mm: found[mm], default=None)
    return best if best is not None and found[best] > total / 2 else None


def fit(ar: ArSheet, view: SheetView) -> Fit:
    """Место вида КР на осях листа АР; места нет - `SkipError` с причиной."""
    target = ar.target
    seat = cad_sheet_axes.fit(view, target)
    return Fit(
        seat,
        sum(axes_proof.numbered(label) for label in view.marks.keys() & target.keys()),
        tuple(seat.point(corner) for corner in view.corners),
    )


def same_seat(first: Fit, second: Fit) -> bool:
    """Одно ли это место (оба плана АР - в системе объекта)."""
    return all(
        math.dist(a, b) <= PLACE_MM for a, b in zip(first.corners, second.corners, strict=True)
    )


def seated(
    seat: Seat,
    view: SheetView,
    elements: Sequence[Concrete],
    flagged: Mapping[str, tuple[cad_sheet_axes.Line, bool]] | None,
) -> Seated:
    """Маски вида КР на найденном месте; негодный габарит - `PlanSizeError`."""
    rows = flagged or {label: (line, False) for label, line in view.marks.items()}
    placed = seat.marks(replace(view, marks={label: line for label, (line, _) in rows.items()}))
    uprights: list[Shape] = []
    plates: list[Shape] = []
    sizes: list[tuple[str, float]] = []
    lost = 0
    for element in elements:
        try:
            shapes = _shapes(seat, view, element.element())
        except SkipError:
            lost += 1
            continue
        if element.element_class in _UPRIGHTS:
            uprights += shapes
        else:
            plates += shapes
            sizes.append((element.id, _area(shapes)))
    upright, plate = plan_raster.fill(uprights), plan_raster.fill(_outer(plates))
    box = _box(upright, plate)
    middle = (0.0, 0.0) if box is None else ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    return Seated(
        tuple(as_line(label, line, rows[label][1], middle) for label, line in placed.items()),
        flagged is not None,
        {label: line.source for label, (line, _) in rows.items()},
        upright,
        plate,
        max(0.0, _area(_outer(plates)) - _area(plates)),
        _plate_mm(view, sizes),
        lost,
    )


def _box(*masks: Mask) -> tuple[float, float, float, float] | None:
    boxes = [box for mask in masks if (box := mask.box) is not None]
    if not boxes:
        return None
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return min(x0), min(y0), max(x1), max(y1)


def _share(first: Mask, second: Mask) -> float:
    """Общая площадь - доля меньшей из двух."""
    smaller = min(first.area_m2, second.area_m2)
    return first.common(second).area_m2 / smaller if smaller else 0.0


def same_place(first: Seated, second: Seated) -> bool:
    return any(
        _share(a, b) > SAME_PLACE_SHARE
        for a, b in ((first.upright, second.upright), (first.plate, second.plate))
    )


def on_place(own: Mask, ar: ArSheet, view: Seated) -> float:
    """Доля общего бетона: своя ли это секция, когда марки осей у секций одинаковые. `own` - монолит
    плана АР."""
    if own.rows and view.upright.rows:
        return _share(own, view.upright)
    return _share(plan_raster.fill(ar.slab or ()), view.plate)


def _spot_box(mask: Mask, spot: plan_raster.Spot) -> tuple[float, float, float, float] | None:
    """От точки участка проходим по отрезкам строк с тем же соседством, что в Mask.spots."""
    step = plan_raster.STEP_MM
    x, y = math.floor(spot.x / step) - mask.left, math.floor(spot.y / step)
    pending = {y: 1 << x}
    component = Mask(mask.left)
    while pending:
        y, near = pending.popitem()
        row = mask.rows.get(y, 0) & ~component.rows.get(y, 0)
        while hits := row & near:
            bit = hits & -hits
            # Первый столбец после нуля слева и бит первого нуля справа от выбранной клетки.
            start = ((bit - 1) & ~row).bit_length()
            end_bit = (row + bit) & ~row
            run = end_bit - (1 << start)
            component.rows[y] = component.rows.get(y, 0) | run
            row ^= run
            # Касание углом тоже соединяет два отрезка.
            adjacent = run | (run << 1) | (run >> 1)
            for other in (y - 1, y + 1):
                pending[other] = pending.get(other, 0) | adjacent
    return component.box


def _excess(
    own: Mask,
    outside: Callable[[Mask], Mask],
    other: Mask,
    near: Sequence[axes_proof.Line],
    names: Mapping[str, str],
) -> tuple[Excess, Mask]:
    """Бетон `own` дальше допуска от бетона `other` и его маска."""
    gone = own.beyond(other, PLACE_MM)
    total = gone.area_m2
    spots = [spot for spot in gone.spots() if spot.m2 >= SPOT_M2]

    def describe(spot: plan_raster.Spot) -> Spot:
        # Обе площади считаются по числу клеток. Даже одна крошка меняет габарит маски.
        box = gone.box if spot.m2 == total else _spot_box(gone, spot)
        return Spot(spot.m2, _near(spot.x, spot.y, near, names), box)

    return (
        Excess(
            total,
            len(spots),
            math.fsum(spot.m2 for spot in spots),
            tuple(describe(spot) for spot in spots[:NAMED_SPOTS]),
            outside(gone).area_m2,
        ),
        gone,
    )


def _near(
    x: float, y: float, lines: Sequence[axes_proof.Line], names: Mapping[str, str]
) -> str | None:
    """Ближайшие оси двух направлений: «3.4 / 3.Г»."""
    point = axes_proof.Line("", (x, y), (x, y))
    ranked = sorted(lines, key=lambda line: line.gap(point))
    if not ranked:
        return None
    first = ranked[0]
    across = next(
        (
            line
            for line in ranked
            if axes_proof.turn(line.angle, first.angle) >= axes_proof.MIN_TURN_DEG
        ),
        None,
    )
    pair = [first] if across is None else [first, across]
    return " / ".join(sorted(names.get(line.label, line.label) for line in pair))


def _strays(
    ar: ArSheet, views: Sequence[Seated], counts: Callable[[str], bool]
) -> tuple[tuple[str, float], ...]:
    """Подтверждённые с обеих сторон оси, которые стоят в стороне дальше допуска. Марка, общая с
    другим зданием, не в счёт: это могла разойтись чужая секция."""
    found: list[tuple[str, float]] = []
    for view in views:
        for line in view.lines:
            gaps = [
                line.gap(other)
                for other in ar.lines
                if other.label == line.label
                and line.confirmed
                and other.confirmed
                and counts(line.label)
                and axes_proof.turn(line.angle, other.angle) <= axes_proof.PARALLEL_DEG
            ]
            if gaps and (gap := min(gaps)) > axes_proof.MAX_RESIDUAL_MM:
                found.append((view.names.get(line.label, line.label), gap))
    return tuple(sorted(found, key=lambda item: (-item[1], item[0])))


def _proven(
    ar: ArSheet, views: Sequence[Seated], counts: Callable[[str], bool]
) -> tuple[bool | None, bool]:
    """Доказано ли место каждого вида осями, подтверждёнными линией на обоих листах; второе - не
    хватило только потому, что марки осей есть и у других зданий."""
    if not ar.flagged or not all(view.flagged for view in views):
        return None, False
    base = axes_proof.plan(ar.lines, None)
    ours = [axes_proof.plan(view.lines, _box(view.upright, view.plate)) for view in views]
    if all(axes_proof.proven(own, base, counts) for own in ours):
        return True, False
    return False, all(axes_proof.proven(own, base) for own in ours)


def compare(
    ar: ArSheet,
    views: Sequence[Seated],
    counts: Callable[[str], bool] = lambda _label: True,
) -> Comparison:
    """`counts` - какие марки осей доказывают место: общая с другим зданием - нет."""
    kr = plan_raster.merged([view.upright for view in views])
    own = plan_raster.fill(ar.monolith)
    zone = plan_raster.merged([view.plate for view in views])
    slab = None if ar.slab is None else plan_raster.fill(ar.slab)
    names = {label: name for view in views for label, name in view.names.items()}
    # Край плиты АР пределом листа не служит: движок ведёт его по стенам и остеклению, балконы и
    # террасы остаются снаружи. Поэтому у АР - прямоугольник плана.
    limits = _box(own, plan_raster.fill(ar.masonry), slab or plan_raster.Mask(0))

    def off_ar(gone: Mask) -> Mask:
        return gone if limits is None else gone.outside(limits, EDGE_MM)

    def off_kr(gone: Mask) -> Mask:
        return gone.beyond(zone, EDGE_MM)

    kr_only, kr_gone = _excess(kr, off_ar, own, ar.lines, names)
    ar_only, _gone = _excess(own, off_kr, kr, ar.lines, names)
    both = bool(zone.rows) and slab is not None
    confirmed, shared = _proven(ar, views, counts)
    strays = _strays(ar, views, counts)
    return Comparison(
        ar_monolith_m2=own.area_m2,
        kr_monolith_m2=kr.area_m2,
        ar_only=ar_only,
        kr_only=kr_only,
        ar_slab_m2=None if slab is None else slab.area_m2,
        kr_slab_m2=zone.area_m2 if zone.rows else None,
        kr_openings_m2=math.fsum(view.openings_m2 for view in views),
        kr_slab_moved_m2=zone.without(slab).area_m2 if both and slab is not None else 0.0,
        ar_slab_moved_m2=slab.without(zone).area_m2 if both and slab is not None else 0.0,
        plates_mm=tuple(view.plate_mm for view in views),
        masonry_m2=kr_gone.common(plan_raster.fill(ar.masonry)).area_m2,
        uncovered_m2=off_kr(own).area_m2,
        axes_confirmed=confirmed,
        axes_shared=shared,
        # При равном отклонении прежний отчёт выбирал наибольшую марку.
        stray=max(strays, key=lambda item: (item[1], item[0]), default=None),
        lost=sum(view.lost for view in views),
        strays=strays,
    )
