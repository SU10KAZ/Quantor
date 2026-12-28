"""Пересечения вертикальных призм в миллиметрах, без допусков и округления."""

from collections.abc import Iterable, Iterator
from math import isfinite

from shapely import MultiPolygon, Polygon, STRtree
from shapely.errors import ShapelyError

Item = tuple[str, Polygon | MultiPolygon, int, int]


def _pairs(items: list[Item]) -> Iterator[tuple[Item, Item]]:
    """Делим по медиане низа. Между нижней и верхней группами пар нет."""
    if len(items) < 2:
        return
    z = items[len(items) // 2][2]
    lower: list[Item] = []
    middle: list[Item] = []
    upper: list[Item] = []
    for item in items:
        if item[3] <= z:
            lower.append(item)
        elif item[2] > z:
            upper.append(item)
        else:
            middle.append(item)

    # Индекс XY только для призм, проходящих через один уровень.
    low = middle[0][2]
    high = max(p[3] for p in middle)
    if len(middle) > 1 or (upper and upper[0][2] < high):
        tree = STRtree([p[1] for p in middle])
        for a in items:
            if a[3] <= low or a[2] >= high:
                continue
            for i in tree.query(a[1]):
                b = middle[int(i)]
                if a[2] <= z < a[3] and a[0] >= b[0]:
                    continue
                if a[2] < b[3] and b[2] < a[3]:
                    yield (a, b) if a[0] < b[0] else (b, a)
    yield from _pairs(lower)
    yield from _pairs(upper)


def clashes(items: Iterable[Item]) -> dict[tuple[str, str], float]:
    """Объём каждой пары с положительным пересечением в м³."""
    seen: set[str] = set()
    checked: list[Item] = []
    try:
        for gid, shape, bottom, top in items:
            if not isinstance(gid, str) or not gid.strip() or gid in seen:
                raise ValueError("Пустой, неверный или повторный gid")
            if type(bottom) is not int or type(top) is not int or top <= bottom:
                raise ValueError("Неверные отметки")
            if (
                not isinstance(shape, (Polygon, MultiPolygon))
                or not shape.is_valid
                or shape.area <= 0
                or not isfinite(shape.area)
            ):
                raise ValueError("Недопустимый профиль")
            seen.add(gid)
            checked.append((gid, shape, bottom, top))
    except (TypeError, ShapelyError) as exc:
        raise ValueError("Недопустимая призма") from exc

    checked.sort(key=lambda p: (p[2], p[0]))
    result = {}
    for a, b in _pairs(checked):
        area = a[1].intersection(b[1]).area
        if area > 0:
            height = min(a[3], b[3]) - max(a[2], b[2])
            result[a[0], b[0]] = area * height / 1e9
    return dict(sorted(result.items()))
