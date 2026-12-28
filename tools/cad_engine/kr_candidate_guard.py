"""Отсев новых тел КР, которые нельзя добавить к модели. Геометрию не правит, мм.

Тело — список призм `(z0, z1, контур)`. Касание по грани, ребру или высоте не нарушение:
считается только общий объём больше `TOLERANCE_MM3`.

Сначала кандидат проверяется сам по себе и против существующих тел. Между собой
сравниваются лишь прошедшие эту проверку, поэтому отклонённый не блокирует хорошего.
При конфликте двух прошедших отклоняются оба: выбирать между ними здесь нечем.

Негодное существующее тело — `ValueError`: проверить кандидатов против него нельзя.
"""

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from numbers import Real

import numpy as np
import shapely
from shapely import MultiPolygon, Polygon, STRtree

TOLERANCE_MM3 = 1.0

OK = "ok"
BAD_BODY = "bad_body"
BAD_HEIGHT = "bad_height"
BAD_POLYGON = "bad_polygon"
BAD_VOLUME = "bad_volume"
DUPLICATE_KEY = "duplicate_key"
SELF_OVERLAP = "self_overlap"
DUPLICATE_EXISTING = "duplicate_existing"
OVERLAP_EXISTING = "overlap_existing"
DUPLICATE_CANDIDATE = "duplicate_candidate"
OVERLAP_CANDIDATE = "overlap_candidate"

Prism = tuple[float, float, Polygon | MultiPolygon]
Bodies = Mapping[str, Sequence[Prism]]


@dataclass
class _Parts:
    """Простые призмы всех тел подряд; `owners` не убывает."""

    owners: list[int] = field(default_factory=list)
    bottoms: list[float] = field(default_factory=list)
    tops: list[float] = field(default_factory=list)
    polygons: list[Polygon] = field(default_factory=list)

    def add(self, owner: int, body: Sequence[Prism]) -> None:
        for z0, z1, shape in body:
            # Части мультиполигона — отдельно: габариты в дереве получаются плотнее.
            for polygon in shapely.get_parts(shape):
                self.owners.append(owner)
                self.bottoms.append(float(z0))
                self.tops.append(float(z1))
                self.polygons.append(polygon)


def _finite(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _problem(body: object) -> str | None:
    """Почему тело негодно само по себе, без учёта наложений."""
    if not isinstance(body, (list, tuple)) or not body:
        return BAD_BODY
    for prism in body:
        if not isinstance(prism, (list, tuple)) or len(prism) != 3:
            return BAD_BODY
        z0, z1, shape = prism
        if not (_finite(z0) and _finite(z1) and z0 < z1):
            return BAD_HEIGHT
        if (
            not isinstance(shape, (Polygon, MultiPolygon))
            or shape.is_empty
            or not np.isfinite(shapely.get_coordinates(shape)).all()
            or not shape.is_valid
        ):
            return BAD_POLYGON
    volume = _volume(body)
    return None if math.isfinite(volume) and volume > TOLERANCE_MM3 else BAD_VOLUME


def _volume(body: Sequence[Prism]) -> float:
    return sum((float(z1) - float(z0)) * shape.area for z0, z1, shape in body)


def _common(left: _Parts, right: _Parts) -> dict[tuple[int, int], float]:
    """Общий объём пар тел, больше допуска. Для `left is right` каждая пара один раз."""
    if not left.owners or not right.owners:
        return {}
    shapes_a = np.array(left.polygons, dtype=object)
    shapes_b = np.array(right.polygons, dtype=object)
    a, b = STRtree(shapes_b).query(shapes_a)
    if left is right:
        once = a < b
        a, b = a[once], b[once]
    depth = np.minimum(np.array(left.tops)[a], np.array(right.tops)[b]) - np.maximum(
        np.array(left.bottoms)[a], np.array(right.bottoms)[b]
    )
    # Высота отсекает другие этажи до дорогого пересечения контуров.
    near = depth > 0
    a, b, depth = a[near], b[near], depth[near]
    volumes = depth * shapely.area(shapely.intersection(shapes_a[a], shapes_b[b]))

    total: dict[tuple[int, int], float] = defaultdict(float)
    for i, j, volume in zip(a.tolist(), b.tolist(), volumes.tolist(), strict=True):
        total[left.owners[i], right.owners[j]] += volume
    return {pair: volume for pair, volume in total.items() if volume > TOLERANCE_MM3}


def _same(first: float, second: float, common: float) -> bool:
    return first + second - 2 * common <= TOLERANCE_MM3


def guard(existing: Bodies, candidates: Bodies) -> dict[str, str]:
    """Код по каждому кандидату: `ok` или причина отказа. Вход не меняется."""
    old_parts = _Parts()
    old_volumes: list[float] = []
    for index, (key, body) in enumerate(existing.items()):
        if problem := _problem(body):
            raise ValueError(f"bad_existing:{key}:{problem}")
        old_parts.add(index, body)
        old_volumes.append(_volume(body))

    keys = list(candidates)
    result: dict[str, str] = {}
    volumes: dict[int, float] = {}
    parts = _Parts()
    for index, key in enumerate(keys):
        body = candidates[key]
        problem = DUPLICATE_KEY if key in existing else _problem(body)
        if problem:
            result[key] = problem
            continue
        parts.add(index, body)
        volumes[index] = _volume(body)

    between = _common(parts, parts)
    for i, j in between:
        if i == j:
            result[keys[i]] = SELF_OVERLAP

    for (i, j), common in _common(parts, old_parts).items():
        if result.get(keys[i]) in (SELF_OVERLAP, DUPLICATE_EXISTING):
            continue
        same = _same(volumes[i], old_volumes[j], common)
        result[keys[i]] = DUPLICATE_EXISTING if same else OVERLAP_EXISTING

    rejected = set(result)
    for (i, j), common in between.items():
        if keys[i] in rejected or keys[j] in rejected:
            continue
        same = _same(volumes[i], volumes[j], common)
        for key in (keys[i], keys[j]):
            if same or key not in result:
                result[key] = DUPLICATE_CANDIDATE if same else OVERLAP_CANDIDATE

    return {key: result.get(key, OK) for key in keys}
