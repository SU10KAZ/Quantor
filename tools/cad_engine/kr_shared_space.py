"""Разбиение объёма призм одной местной группы КР без назначения владельца."""

from collections import defaultdict
from collections.abc import Iterator
from math import fsum, isfinite
from typing import Literal, TypedDict

from kr_pair_check import clashes
from shapely import (
    MultiPolygon,
    Polygon,
    STRtree,
    get_precision,
    set_precision,
    union_all,
)
from shapely.errors import ShapelyError
from shapely.ops import polygonize

Shape = Polygon | MultiPolygon
Levels = dict[str, tuple[float, float]]
Members = tuple[str, ...]
_TOLERANCE_M3 = 1e-7  # Как при сверке реестра в kr_review_files.read_group.


class Shared(TypedDict):
    gids: list[str]
    volume_m3: float


class Split(TypedDict):
    unique_m3: dict[str, float]
    shared: list[Shared]
    union_m3: float
    accepted: Literal[False]


def _number(value: object) -> float:
    if (type(value) is int or type(value) is float) and isfinite(value):
        return value
    raise ValueError("Ожидается конечное число")


def _components(levels: Levels, shapes: dict[str, Shape]) -> Iterator[Members]:
    # Для поиска пар через STRtree нужны только порядок и совпадение отметок.
    # Целые индексы для clashes сохраняют и дробные перепады. Объёмы берём из _parts.
    heights = sorted({z for interval in levels.values() for z in interval})
    rank = {z: i for i, z in enumerate(heights)}
    pairs = clashes(
        (g, shapes[g], rank[lo], rank[hi]) for g, (lo, hi) in levels.items()
    )
    graph: dict[str, set[str]] = defaultdict(set)
    for a, b in pairs:
        graph[a].add(b)
        graph[b].add(a)
    while graph:
        stack = [next(iter(graph))]
        component = []
        while stack:
            gid = stack.pop()
            if gid in graph:
                component.append(gid)
                stack.extend(graph.pop(gid))
        yield tuple(sorted(component))


def _parts(
    group: Members, levels: Levels, shapes: dict[str, Shape]
) -> Iterator[tuple[Members, float]]:
    profiles = [shapes[g] for g in group]
    tree = STRtree(profiles)
    # Все границы, включая отверстия, разрезаны в точках пересечения.
    # Внутри каждой полученной грани состав профилей постоянен.
    edges = union_all([p.boundary for p in profiles], grid_size=0)
    for face in polygonize(edges):
        hits = tree.query(face.representative_point(), predicate="within")
        events = sorted(
            (z, end, group[i]) for i in hits for end, z in enumerate(levels[group[i]])
        )
        active: set[str] = set()
        previous = 0.0
        area = face.area
        for z, end, gid in events:
            if active and z > previous:
                yield tuple(sorted(active)), area * (z - previous) / 1e9
            if end:
                active.remove(gid)
            else:
                active.add(gid)
            previous = z


def _read(
    rows: list[dict[str, object]], shapes: dict[str, Shape]
) -> tuple[Levels, dict[str, Shape], dict[str, float]]:
    if not isinstance(rows, list) or not isinstance(shapes, dict) or len(rows) > 5000:
        raise ValueError("Ожидается одна группа до 5000 тел")
    levels: Levels = {}
    profiles: dict[str, Shape] = {}
    volumes: dict[str, float] = {}
    for row in rows:
        if not isinstance(row, dict) or not row:
            raise ValueError("Недопустимая запись реестра")
        gid = row.get("gid")
        if not isinstance(gid, str) or not gid.strip() or gid in levels:
            raise ValueError("Пустой, неверный или повторный gid")
        lo, hi = _number(row.get("z0")), _number(row.get("z1"))
        volume = _number(row.get("volume"))
        if lo >= hi or volume <= 0:
            raise ValueError(f"Неверная высота или объём {gid}")
        shape = shapes.get(gid)
        if not isinstance(shape, (Polygon, MultiPolygon)) or shape.is_empty:
            raise ValueError(f"Нет полигонального профиля {gid}")
        actual = shape.area * (hi - lo) / 1e9
        if not isfinite(actual) or abs(actual - volume) > _TOLERANCE_M3:
            raise ValueError(f"Объём не соответствует профилю {gid}")
        # Не округлять новые точки пересечения до сетки исходных вершин.
        profiles[gid] = set_precision(shape, 0) if get_precision(shape) else shape
        levels[gid] = (lo, hi)
        volumes[gid] = actual
    if levels.keys() != shapes.keys():
        raise ValueError("Не совпадают gid реестра и профилей")
    return levels, profiles, volumes


def split(rows: list[dict[str, object]], shapes: dict[str, Shape]) -> Split:
    """Профили и отметки в мм, объёмы реестра и результата в м³. Только анализ."""
    try:
        levels, profiles, volumes = _read(rows, shapes)
        # clashes проверяет также валидность всех профилей, включая одиночные.
        parts: dict[Members, list[float]] = defaultdict(list)
        isolated = set(levels)
        for group in _components(levels, profiles):
            isolated.difference_update(group)
            for members, value in _parts(group, levels, profiles):
                parts[members].append(value)
        for gid in isolated:
            parts[(gid,)].append(volumes[gid])

        unique = dict.fromkeys(sorted(levels), 0.0)
        shared: list[Shared] = []
        by_gid: dict[str, list[float]] = defaultdict(list)
        for members, values in sorted(parts.items()):
            total = fsum(values)
            if not isfinite(total) or total <= 0:
                raise ValueError("Недопустимый объём части")
            if len(members) == 1:
                unique[members[0]] = total
            else:
                shared.append({"gids": list(members), "volume_m3": total})
            for gid in members:
                by_gid[gid].append(total)
        for gid, volume in volumes.items():
            if abs(fsum(by_gid[gid]) - volume) > _TOLERANCE_M3:
                raise ValueError(f"Нарушен баланс объёма {gid}")
        union = fsum([*unique.values(), *(s["volume_m3"] for s in shared)])
        return {
            "unique_m3": unique,
            "shared": shared,
            "union_m3": union,
            "accepted": False,
        }
    except (OverflowError, ShapelyError) as exc:
        raise ValueError("Недопустимая геометрия или объём") from exc
