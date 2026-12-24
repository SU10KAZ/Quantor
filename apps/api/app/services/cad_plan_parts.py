"""Общий план этажа и его части «в осях»: что из общего плана уже стоит на листах-частях (ADR-0065).

Чистая геометрия без базы и хранилища: отпечатки конструкций листа (`footprints`), участок,
занятый конструкциями листа-части (`region_of`), подтверждение места части по стенам (`evidence`)
и доля конструкции общего плана на участках частей (`wall_share`, `slab_share`). Клетки сетки
служат только ответу «стоит или нет» - площади и объёмы по ним не считаются. Незакрытая частями
доля плиты (`uncovered_share`) безразмерна: ею уменьшается площадь, посчитанная движком.
"""

from __future__ import annotations

import math
import re
import uuid
from array import array
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_floor3d import WallsFloorExtras
from app.services import cad_site_cores
from app.services.cad_constructions import slab_ids

Point = tuple[float, float]
Ring = tuple[tuple[int, int], ...]
Cell = tuple[int, int]
FootprintKind = Literal["wall", "slab", "opening"]

# Лист-часть назван по осям своего участка: «План 2 этажа в осях 2/А-1/Ж».
PART_TITLE: Final = re.compile(r"\bв\s+осях\b", re.IGNORECASE)
# Диапазон осей участка: «2/А-1/Ж», «1.1-5/А'-Г», «1–5, А–Г».
_AXIS: Final = r"[0-9A-ZА-ЯЁ]{1,3}(?:\.[0-9A-ZА-ЯЁ]{1,3})*['’*]?"
_AXES_RANGE: Final = re.compile(
    rf"\bв\s+осях\s+({_AXIS}(?:\s*[-–—/;,]\s*{_AXIS}(?!\w))*)", re.IGNORECASE
)
# Клетка стен; участок части расширен на одну клетку: допуск совмещения листов.
WALL_CELL_MM: Final = 250.0
# Шаг точек по контуру: не больше клетки, чтобы контур не проскакивал клетки.
STEP_MM: Final = 200.0
SLAB_CELL_MM: Final = 500.0
# Шаг строк при расчёте незакрытой доли плиты: вдоль строки разность отрезков точная.
SLAB_SCAN_MM: Final = 50.0
# Место части подтверждено: на её участке хотя бы половина контура стен общего плана лежит на
# стенах части (случайное совпадение чужого места - до четверти), всего не меньше 80 точек (16 м).
PROOF_SHARE: Final = 0.5
PROOF_MIN_POINTS: Final = 80
# Конструкция стоит на участке, если на его стены легла десятая часть её контура или 3 м: у длинной
# склеенной стены и малая доля - метры. Примыкание чужой стены даёт до полутора метров.
TOUCHED_SHARE: Final = 0.1
TOUCHED_POINTS: Final = 15
# Проём без стены-хозяина - тот же, если центр проёма части не дальше.
OPENING_REACH_MM: Final = 500.0


@dataclass(frozen=True, slots=True)
class Footprint:
    """Место конструкции листа в плане: кольца (наружное и отверстия) в целых мм кадра вида.

    У проёма вместо кольца - центр; `hosts` - стена-хозяин, без неё соседние стены.
    """

    id: str
    kind: FootprintKind
    rings: tuple[Ring, ...]
    monolith: bool = False
    hosts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PackedFootprints:
    """Отпечатки для кеша этажей: координаты всех колец подряд, 8 байт на точку."""

    items: tuple[tuple[str, FootprintKind, tuple[int, ...], bool, tuple[str, ...]], ...] = ()
    coords: array[int] = field(default_factory=lambda: array("i"))

    @property
    def cost(self) -> int:
        """Вес в точках стен кеша этажей: упакованная точка легче обычной примерно в 16 раз."""
        return len(self.items) + len(self.coords) // 32

    def unpack(self) -> tuple[Footprint, ...]:
        result: list[Footprint] = []
        flat = self.coords
        start = 0
        for key, kind, sizes, monolith, hosts in self.items:
            rings: list[Ring] = []
            for size in sizes:
                end = start + 2 * size
                rings.append(tuple(zip(flat[start:end:2], flat[start + 1 : end : 2], strict=True)))
                start = end
            result.append(Footprint(key, kind, tuple(rings), monolith, hosts))
        return tuple(result)


def pack(items: Sequence[Footprint]) -> PackedFootprints:
    return PackedFootprints(
        tuple(
            (item.id, item.kind, tuple(map(len, item.rings)), item.monolith, item.hosts)
            for item in items
        ),
        array("i", (value for item in items for ring in item.rings for p in ring for value in p)),
    )


@dataclass(frozen=True, slots=True)
class PlanSheet:
    """Лист для поиска общего плана: документ, часть ли это, номера этажей и отпечатки.

    `forced` - документ складывается всегда по решению человека: общий план не уменьшается.
    """

    document_id: uuid.UUID
    part: bool
    floors: frozenset[int]
    forced: bool
    footprints: tuple[Footprint, ...]
    # Диапазон осей из названия части; пусто - не прочитан или лист назван без осей.
    axes: str = ""


def is_part_title(title: str | None) -> bool:
    return title is not None and PART_TITLE.search(title) is not None


def axes_range(title: str | None) -> str:
    """Диапазон осей участка в едином написании: по нему различаются листы разных участков."""
    found = _AXES_RANGE.search(title or "")
    if found is None:
        return ""
    return re.sub(r"[–—]", "-", re.sub(r"\s+", "", found[1])).casefold()


def _ring(points: Sequence[Sequence[float]]) -> Ring:
    ring = [(round(p[0]), round(p[1])) for p in points]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring.pop()
    return tuple(ring)


def footprints(document: WallsDocument, extras: WallsFloorExtras) -> tuple[Footprint, ...]:
    """Отпечатки конструкций, частей плиты и проёмов листа; адреса - как в расчёте листа."""
    result: list[Footprint] = []
    known: set[str] = set()
    for item in (*document.constructions, *document.frame_partitions):
        if item.kind == "floor_slab":
            continue
        rings = [_ring(raw) for raw in (item.polygon.shell, *item.polygon.holes)]
        if len(rings[0]) < 3:
            continue
        known.add(item.id)
        result.append(
            Footprint(
                item.id,
                "wall",
                tuple(ring for ring in rings if len(ring) >= 3),
                monolith=item.kind in ("monolith_wall", "monolith_pylon"),
            )
        )
    if extras.slab is not None:
        for key, raw in zip(slab_ids(extras.slab), extras.slab.rings, strict=True):
            if len(ring := _ring(raw)) >= 3:
                result.append(Footprint(key, "slab", (ring,)))
    for opening in document.openings:
        if len(opening.center) < 2:
            continue
        host = opening.host_id
        near = tuple(key for key in opening.adjacent_ids if key in known)
        result.append(
            Footprint(
                opening.id,
                "opening",
                (_ring([opening.center]),),
                hosts=(host,) if host is not None and host in known else near,
            )
        )
    return tuple(result)


# --------------------------------------------------------------------------- перевод между листами


@dataclass(frozen=True, slots=True)
class Move:
    """Перевод кадра вида в общую систему: `p' = R(rotation_deg) · p + (dx, dy)`."""

    rotation_deg: float
    dx: float
    dy: float

    def apply(self, x: float, y: float) -> Point:
        if self.rotation_deg == 0.0:
            return x + self.dx, y + self.dy
        return cad_site_cores.transform_point(x, y, self.rotation_deg, self.dx, self.dy)

    def into(self, target: Move) -> Move:
        """Перевод из своего кадра в кадр `target`: оба листа стоят в одной общей системе."""
        turn = -target.rotation_deg
        dx, dy = Move(turn, 0.0, 0.0).apply(self.dx - target.dx, self.dy - target.dy)
        return Move(self.rotation_deg + turn, dx, dy)


def moved(items: Iterable[Footprint], move: Move) -> list[Footprint]:
    return [
        Footprint(
            item.id,
            item.kind,
            tuple(_ring([move.apply(x, y) for x, y in ring]) for ring in item.rings),
            item.monolith,
            item.hosts,
        )
        for item in items
    ]


# --------------------------------------------------------------------------- участок части


@dataclass(slots=True)
class Region:
    """Участок, занятый конструкциями листа: клетки стен (с допуском), клетки плиты, проёмы."""

    walls: set[Cell] = field(default_factory=set)
    slabs: set[Cell] = field(default_factory=set)
    openings: list[Point] = field(default_factory=list)
    # Контуры плит: по ним считается незакрытая доля плиты общего плана.
    slab_rings: list[Ring] = field(default_factory=list)
    # Габарит стен: участок листа без плиты.
    box: tuple[float, float, float, float] | None = None

    def add(self, other: Region) -> None:
        self.walls |= other.walls
        self.slabs |= other.slabs
        self.openings.extend(other.openings)
        self.slab_rings.extend(other.slab_rings)

    def contains(self, x: float, y: float) -> bool:
        """Точка на участке листа: на его плите, а без плиты - в габарите стен."""
        if self.slabs:
            return _cell(x, y, SLAB_CELL_MM) in self.slabs
        return (
            self.box is not None
            and self.box[0] <= x <= self.box[2]
            and (self.box[1] <= y <= self.box[3])
        )


def _cell(x: float, y: float, size: float) -> Cell:
    return math.floor(x / size), math.floor(y / size)


def outline_points(rings: Iterable[Ring]) -> Iterator[Point]:
    """Точки контура с шагом не больше `STEP_MM`."""
    for ring in rings:
        for index, (x0, y0) in enumerate(ring):
            x1, y1 = ring[(index + 1) % len(ring)]
            count = max(1, math.ceil(math.hypot(x1 - x0, y1 - y0) / STEP_MM))
            for step in range(count):
                yield x0 + (x1 - x0) * step / count, y0 + (y1 - y0) * step / count


def _spans(ring: Ring, y: float) -> list[tuple[float, float]]:
    """Отрезки строки `y` внутри кольца, слева направо."""
    cuts = sorted(
        x0 + (x1 - x0) * (y - y0) / (y1 - y0)
        for (x0, y0), (x1, y1) in zip(ring, (*ring[1:], ring[0]), strict=True)
        if (y0 > y) != (y1 > y)
    )
    return list(zip(cuts[::2], cuts[1::2], strict=True))


def _rows(ring: Ring, size: float) -> range:
    ys = [y for _, y in ring]
    return range(math.floor(min(ys) / size), math.floor(max(ys) / size) + 1)


def _filled(ring: Ring, size: float) -> Iterator[Cell]:
    """Клетки, центр которых внутри кольца: по строкам, без проверки каждой точки."""
    for row in _rows(ring, size):
        for left, right in _spans(ring, (row + 0.5) * size):
            for column in range(math.ceil(left / size - 0.5), math.ceil(right / size - 0.5)):
                yield column, row


def region_of(items: Iterable[Footprint]) -> Region:
    region = Region()
    touched: set[Cell] = set()
    xs: list[float] = []
    ys: list[float] = []
    for item in items:
        if item.kind == "opening":
            region.openings.append(item.rings[0][0])
        elif item.kind == "slab":
            for ring in item.rings:
                region.slabs.update(_filled(ring, SLAB_CELL_MM))
                region.slab_rings.append(ring)
        else:
            for x, y in outline_points(item.rings):
                touched.add(_cell(x, y, WALL_CELL_MM))
                xs.append(x)
                ys.append(y)
    region.walls = {
        (column + dx, row + dy) for column, row in touched for dx in (-1, 0, 1) for dy in (-1, 0, 1)
    }
    if xs:
        region.box = (min(xs), min(ys), max(xs), max(ys))
    return region


def _on_walls(item: Footprint, region: Region) -> tuple[int, int]:
    """Точки контура конструкции: сколько легло на стены участка и сколько всего."""
    points = list(outline_points(item.rings))
    return sum(1 for x, y in points if _cell(x, y, WALL_CELL_MM) in region.walls), len(points)


def wall_share(item: Footprint, region: Region) -> float:
    """Доля контура конструкции, лежащая на стенах участка."""
    hits, total = _on_walls(item, region)
    return hits / total if total else 0.0


def stands_on(item: Footprint, region: Region) -> bool:
    """Стена хотя бы заметным куском стоит на участке: доля контура или метры."""
    hits, total = _on_walls(item, region)
    return hits > 0 and (hits >= TOUCHED_POINTS or hits >= TOUCHED_SHARE * total)


def slab_share(item: Footprint, region: Region) -> float:
    """Доля части плиты, лежащая на плитах участка."""
    cells = {cell for ring in item.rings for cell in _filled(ring, SLAB_CELL_MM)}
    return len(cells & region.slabs) / len(cells) if cells else 0.0


def _merged(spans: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    """Объединение отрезков: перекрытие плит частей не вычитается дважды."""
    result: list[tuple[float, float]] = []
    for left, right in sorted(spans):
        if result and left <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], right))
        else:
            result.append((left, right))
    return result


def uncovered_share(item: Footprint, slabs: Sequence[Ring]) -> float:
    """Доля площади части плиты, не лежащая ни на одной из плит `slabs`, 0..1.

    Строки с шагом `SLAB_SCAN_MM`, на каждой - точная разность отрезков. У плиты без площади
    закрывать нечего: доля 1.
    """
    total = left = 0.0
    for ring in item.rings:
        for row in _rows(ring, SLAB_SCAN_MM):
            y = (row + 0.5) * SLAB_SCAN_MM
            own = _spans(ring, y)
            if not own:
                continue
            covered = _merged(span for other in slabs for span in _spans(other, y))
            for start, end in own:
                taken = sum(max(0.0, min(end, b) - max(start, a)) for a, b in covered)
                total += end - start
                left += max(0.0, end - start - taken)
    return left / total if total else 1.0


def opening_known(item: Footprint, region: Region) -> bool:
    x, y = item.rings[0][0]
    return any(math.hypot(x - px, y - py) <= OPENING_REACH_MM for px, py in region.openings)


def evidence(overview: Iterable[Footprint], part: Region) -> tuple[int, int]:
    """Стены общего плана на участке части: всего точек контура и сколько на стенах части.

    Верное место части видно сразу: оба листа чертят одни и те же стены.
    """
    total = hits = 0
    for item in overview:
        if item.kind != "wall":
            continue
        for x, y in outline_points(item.rings):
            if part.contains(x, y):
                total += 1
                hits += _cell(x, y, WALL_CELL_MM) in part.walls
    return total, hits
