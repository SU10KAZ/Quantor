"""Место листа-части на общем плане по одним стенам, когда ни группа, ни оси его не дали (ADR-0065).

Чистая геометрия. Каждая пара равных по длине и направлению рёбер стен двух листов голосует за
сдвиг при поворотах 0/90/180/270; лучшие сдвиги проверяются стенами обоих листов. Принимается
только однозначное место на участке, не занятом другой подтверждённой частью.
"""

from __future__ import annotations

import functools
import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.services import cad_plan_parts as parts

ROTATIONS: Final = (0.0, 90.0, 180.0, 270.0)
# Рёбра короче - торцы и толщины стен: совпадают где угодно и место не различают.
EDGE_MIN_MM: Final = 800.0
# Одно ребро на двух листах: длина и направление с точностью чертежа.
EDGE_LENGTH_TOLERANCE_MM: Final = 15.0
EDGE_ANGLE_TOLERANCE_DEG: Final = 1.0
SHIFT_BIN_MM: Final = 100.0
# Длина, равная более чем стольким рёбрам общего плана, - типовая: пара места не называет.
COMMON_EDGE_MATCHES: Final = 200
# Пар на один поворот: сначала редкие длины, дальше голоса только повторяют уже названный сдвиг.
PAIRS_LIMIT: Final = 30_000
# Меньше голосов в корзине - случайная пара, не сдвиг.
BIN_MIN_VOTES: Final = 2
# Проверяются пять лучших сдвигов; дальше - только почти равные лучшему по голосам (одинаковых
# секций может быть больше пяти), всего не больше предела.
BEST_SHIFTS: Final = 5
EQUAL_VOTES_SHARE: Final = 0.75
SHIFTS_LIMIT: Final = 20
# Сдвиги одного поворота ближе - одно и то же место.
SAME_PLACE_MM: Final = 1000.0
# Стены общего плана на участке части лежат на её стенах.
MATCH_SHARE: Final = 0.9
# Обратная проверка: стены части лежат в габарите и на стенах общего плана.
INSIDE_SHARE: Final = 0.9
ON_WALLS_SHARE: Final = 0.7
# На части чертят и то, чего нет на общем плане (на реальных листах на нём лишь 26-55 % её стен).
# Тогда вместо обратной проверки - почти полное совпадение на длинном контуре: 300 точек, 60 м.
STRONG_SHARE: Final = 0.95
STRONG_MIN_POINTS: Final = 300
# Любое другое место должно совпадать заметно хуже, иначе выбор неоднозначен. Сдвиг вдоль длинных
# стен на реальных листах даёт до 0,88 против 1,0 у верного места, равные секции - одинаково.
UNIQUE_MARGIN: Final = 0.1
# Доля плиты (без плит - клеток стен), которая может лежать на уже подтверждённых частях.
OVERLAP_SHARE: Final = 0.1


@dataclass(frozen=True, slots=True)
class Place:
    """Проверенное место части: перевод в кадр общего плана и что показали стены."""

    move: parts.Move
    region: parts.Region
    hits: int
    share: float
    # Прошло все пороги и может быть принято.
    fits: bool
    # Достаточно похоже на настоящее место, чтобы спорить с лучшим: доказательства не меньше, чем
    # у принимаемого, либо стены части легли на общий план. Совпадение пары стен - не соперник.
    rival: bool


@dataclass(frozen=True, slots=True)
class _Edge:
    length: float
    # Направление по модулю 180: обход колец у листов может быть разным.
    angle: float
    x: float
    y: float


def _edges(items: Sequence[parts.Footprint]) -> list[_Edge]:
    result: list[_Edge] = []
    for item in items:
        if item.kind != "wall":
            continue
        for ring in item.rings:
            for (x0, y0), (x1, y1) in zip(ring, (*ring[1:], ring[0]), strict=True):
                length = math.hypot(x1 - x0, y1 - y0)
                if length >= EDGE_MIN_MM:
                    angle = math.degrees(math.atan2(y1 - y0, x1 - x0)) % 180.0
                    result.append(_Edge(length, angle, (x0 + x1) / 2, (y0 + y1) / 2))
    return result


_Index = dict[tuple[int, int], list[_Edge]]


def _index(edges: Sequence[_Edge]) -> _Index:
    result: _Index = {}
    for edge in edges:
        key = (int(edge.length // EDGE_LENGTH_TOLERANCE_MM), int(edge.angle) % 180)
        result.setdefault(key, []).append(edge)
    return result


def _matches(index: _Index, length: float, angle: float) -> list[_Edge]:
    low = int((length - EDGE_LENGTH_TOLERANCE_MM) // EDGE_LENGTH_TOLERANCE_MM)
    high = int((length + EDGE_LENGTH_TOLERANCE_MM) // EDGE_LENGTH_TOLERANCE_MM)
    first = math.floor(angle - EDGE_ANGLE_TOLERANCE_DEG)
    last = math.floor(angle + EDGE_ANGLE_TOLERANCE_DEG)
    result: list[_Edge] = []
    for size in range(low, high + 1):
        for degree in range(first, last + 1):
            for edge in index.get((size, degree % 180), ()):
                turn = abs(edge.angle - angle) % 180.0
                if (
                    abs(edge.length - length) <= EDGE_LENGTH_TOLERANCE_MM
                    and min(turn, 180.0 - turn) <= EDGE_ANGLE_TOLERANCE_DEG
                ):
                    result.append(edge)
    return result


def _peaks(index: _Index, edges: Sequence[_Edge], rotation: float) -> list[tuple[int, parts.Move]]:
    """Разные сдвиги одного поворота с числом голосов (своя и соседние корзины), лучшие первыми."""
    bins: dict[tuple[int, int], list[tuple[float, float]]] = {}
    turn = parts.Move(rotation, 0.0, 0.0)
    matched = [
        (edge, _matches(index, edge.length, (edge.angle + rotation) % 180.0)) for edge in edges
    ]
    matched.sort(key=lambda pair: len(pair[1]))
    pairs = 0
    for edge, found in matched:
        if len(found) > COMMON_EDGE_MATCHES or pairs >= PAIRS_LIMIT:
            break
        pairs += len(found)
        x, y = turn.apply(edge.x, edge.y)
        for other in found:
            dx, dy = other.x - x, other.y - y
            key = (round(dx / SHIFT_BIN_MM), round(dy / SHIFT_BIN_MM))
            bins.setdefault(key, []).append((dx, dy))

    def around(key: tuple[int, int]) -> list[list[tuple[float, float]]]:
        return [bins.get((key[0] + i, key[1] + j), []) for i in (-1, 0, 1) for j in (-1, 0, 1)]

    scored = sorted(
        (-sum(map(len, around(key))), key)
        for key, votes in bins.items()
        if len(votes) >= BIN_MIN_VOTES
    )
    result: list[tuple[int, parts.Move]] = []
    for score, key in scored:
        shifts = [shift for votes in around(key) for shift in votes]
        move = parts.Move(
            rotation,
            statistics.median(dx for dx, _ in shifts),
            statistics.median(dy for _, dy in shifts),
        )
        if all(math.hypot(move.dx - o.dx, move.dy - o.dy) > SAME_PLACE_MM for _, o in result):
            result.append((-score, move))
            if len(result) == SHIFTS_LIMIT:
                break
    return result


class Target:
    """Общий план, на котором ищут места: участок и индекс рёбер - один раз и по нужде."""

    def __init__(self, footprints: Sequence[parts.Footprint]) -> None:
        self.footprints = footprints

    @functools.cached_property
    def region(self) -> parts.Region:
        return parts.region_of(self.footprints)

    @functools.cached_property
    def edges(self) -> _Index:
        return _index(_edges(self.footprints))


def wall_places(
    overview: Sequence[parts.Footprint], part: Sequence[parts.Footprint]
) -> list[Place]:
    """Места листа-части на общем плане `overview`; для нескольких частей - `places_on`."""
    return places_on(Target(overview), part)


def places_on(target: Target, part: Sequence[parts.Footprint]) -> list[Place]:
    """Места листа-части, найденные по стенам и проверенные стенами обоих листов."""
    edges = _edges(part)
    peaks = sorted(
        (peak for rotation in ROTATIONS for peak in _peaks(target.edges, edges, rotation)),
        key=lambda peak: (-peak[0], peak[1].rotation_deg, peak[1].dx, peak[1].dy),
    )
    if not peaks:
        return []
    equal = EQUAL_VOTES_SHARE * peaks[0][0]
    chosen = peaks[:BEST_SHIFTS] + [p for p in peaks[BEST_SHIFTS:SHIFTS_LIMIT] if p[0] >= equal]
    result: list[Place] = []
    for _votes, move in chosen:
        items = parts.moved(part, move)
        region = parts.region_of(items)
        total, hits = parts.evidence(target.footprints, region)
        if total < parts.PROOF_MIN_POINTS:
            continue
        share = hits / total
        enough = total >= 2 * parts.PROOF_MIN_POINTS
        inside, on_walls = _lies_on(items, target.region)
        on_overview = inside and on_walls
        strong = inside and hits >= STRONG_MIN_POINTS and share >= STRONG_SHARE
        fits = enough and share >= MATCH_SHARE and (on_overview or strong)
        result.append(Place(move, region, hits, share, fits, enough or on_overview))
    return result


def _lies_on(part: Sequence[parts.Footprint], overview: parts.Region) -> tuple[bool, bool]:
    """Стены самой части лежат в габарите общего плана и на его стенах."""
    box = overview.box
    if box is None:
        return False, False
    total = inside = on_walls = 0
    for item in part:
        if item.kind != "wall":
            continue
        for x, y in parts.outline_points(item.rings):
            total += 1
            inside += (
                box[0] - parts.WALL_CELL_MM <= x <= box[2] + parts.WALL_CELL_MM
                and box[1] - parts.WALL_CELL_MM <= y <= box[3] + parts.WALL_CELL_MM
            )
            cell = math.floor(x / parts.WALL_CELL_MM), math.floor(y / parts.WALL_CELL_MM)
            on_walls += cell in overview.walls
    return (
        total > 0 and inside >= INSIDE_SHARE * total,
        total > 0 and on_walls >= ON_WALLS_SHARE * total,
    )


def _occupied(region: parts.Region, taken: parts.Region) -> bool:
    """Участок уже занят. Судят плиты; стены соседних листов сходятся на границе и без наложения."""
    own, other = (
        (region.slabs, taken.slabs) if region.slabs and taken.slabs else (region.walls, taken.walls)
    )
    return len(own & other) > OVERLAP_SHARE * len(own)


def _elsewhere(first: parts.Move, second: parts.Move) -> bool:
    return first.rotation_deg != second.rotation_deg or (
        math.hypot(first.dx - second.dx, first.dy - second.dy) > SAME_PLACE_MM
    )


def choose(
    places: Sequence[Place], taken: parts.Region, same: parts.Region | None = None
) -> Place | None:
    """Единственное подходящее место на свободном участке; сомнение - `None`.

    `same` - занятые участки, на которых может стоять ещё один план того же места (диапазон осей
    тот же или неизвестен). Встать туда нельзя, но место спорит с лучшим: иначе второй лист одной
    секции методом исключения ушёл бы в её пустого близнеца.
    """
    free = [place for place in places if not _occupied(place.region, taken)]
    fitting = [place for place in free if place.fits]
    if not fitting:
        return None
    best = max(fitting, key=lambda place: (place.share, place.hits))
    disputed = free + [
        place
        for place in places
        if same is not None and place not in free and _occupied(place.region, same)
    ]
    rivals = [place for place in disputed if place.rival and _elsewhere(place.move, best.move)]
    if any(place.share > best.share - UNIQUE_MARGIN for place in rivals):
        return None
    return best
