"""Пропущенные нижние сечения в рядах со смещением между планами, мм.

Высоту дают уже построенные вертикали того же вида. Повтор смещения
указывает на связь планов, но не доказывает наклон или форму перехода.
Возвращаем нижнюю призму для проверки. Контакт сверху остаётся слабым.
"""

from collections.abc import Mapping, Sequence
from math import isfinite
from typing import NamedTuple, TypeGuard

from kr_storey_match import match
from shapely import MultiPoint, MultiPolygon, Polygon, union_all
from shapely.errors import ShapelyError
from shapely.geometry.base import BaseGeometry

type Row = Mapping[str, object]
type Shape = Polygon | MultiPolygon
type Plan = Mapping[str, Row]

# Допуск на разницу координат контуров двух планов. К опиранию не применяется.
_ALIGN_MM = 6.0


class _Pair(NamedTuple):
    gid: str
    lower: str
    upper: str
    axis: int
    shift: tuple[float, float]
    center: tuple[float, float]
    size: tuple[float, float]


def _valid(p: object) -> TypeGuard[Shape]:
    return (
        isinstance(p, (Polygon, MultiPolygon))
        and p.is_valid
        and 0 < p.area < float("inf")
    )


def _profiles(plan: Plan, view: str, kind: str) -> dict[str, Shape]:
    result = {}
    for key, item in plan.items():
        if item.get("kind") != kind:
            continue
        if item.get("view", view) != view or item.get("key", key) != key:
            raise ValueError("invalid_source")
        shape = item.get("shape")
        if not _valid(shape):
            raise ValueError("invalid_shape")
        result[key] = shape
    return result


def _level(x: object) -> TypeGuard[float]:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x)


def _hits(p: BaseGeometry, shapes: Mapping[str, Shape]) -> list[str]:
    return [i for i, q in shapes.items() if p.relate_pattern(q, "2********")]


def _anchors(
    spans: dict[str, Shape], lower: dict[str, Shape], upper: dict[str, Shape]
) -> list[str]:
    """Независимые неподвижные опоры вне одной прямой фиксируют обе оси и высоту."""
    keys = []
    for gid, p in spans.items():
        a, b = _hits(p, lower), _hits(p, upper)
        if (
            len(a) == len(b) == 1
            and p.equals(lower[a[0]])
            and p.hausdorff_distance(upper[b[0]]) <= _ALIGN_MM
        ):
            keys.append(gid)
    if len(keys) < 3:
        return []
    hull = MultiPoint([spans[i].centroid for i in keys]).convex_hull
    return sorted(keys) if hull.area > _ALIGN_MM * hull.length else []


def _pair(gid: str, a: str, b: str, p: Shape, q: Shape) -> _Pair | None:
    """Прямоугольные колонны близкого сечения, смещение по одной оси."""
    if not p.equals(p.envelope) or not q.equals(q.envelope):
        return None
    x, y, right, top = p.bounds
    u, v, end, high = q.bounds
    size = (right - x, top - y)
    if max(size) > 2 * min(size):
        return None
    if max(abs(size[0] - (end - u)), abs(size[1] - (high - v))) > _ALIGN_MM:
        return None
    center = ((right + x) / 2, (top + y) / 2)
    shift = ((end + u) / 2 - center[0], (high + v) / 2 - center[1])
    axis = int(abs(shift[1]) > abs(shift[0]))
    if abs(shift[1 - axis]) > _ALIGN_MM or abs(shift[axis]) <= _ALIGN_MM:
        return None
    return _Pair(gid, a, b, axis, shift, center, size)


def _peers(pair: _Pair, pairs: list[_Pair]) -> list[str]:
    # Три независимых сечения вдоль ряда. Исключаем цепочку, где крайние
    # уже расходятся больше допуска, и противоречивые направления в ряду.
    axis = pair.axis
    line = [p for p in pairs if abs(p.center[axis] - pair.center[axis]) <= _ALIGN_MM]
    if len(line) < 3 or any(p.axis != axis for p in line):
        return []
    values = [(p.center[axis], *p.shift, *p.size) for p in line]
    if any(max(col) - min(col) > _ALIGN_MM for col in zip(*values)):
        return []
    return sorted(p.gid for p in line)


def propose(
    maps: Mapping[str, Plan],
    rows: Mapping[str, Row],
    sh: Mapping[str, Shape],
    lo: str,
    hi: str,
    z: float,
    h: float,
    ids: Sequence[str],
) -> list[dict[str, object]]:
    """Два соседних плана в общей системе осей и тела одной группы.

    ids ограничивает выдачу. Свидетелей и препятствия ищем по всей группе,
    включая уже добавленные тела. Без геометрии в интервале отказываем.
    """
    if not ids or lo == hi or not _level(z) or not _level(h) or z >= h:
        return []
    try:
        lower = _profiles(maps[lo], lo, "vertical")
        upper = _profiles(maps[hi], hi, "vertical")
        if not lower or not upper or _profiles(maps[hi], hi, "slab"):
            return []
        bases: dict[str, Shape] = {}
        spans: dict[str, Shape] = {}
        heads: dict[str, Shape] = {}
        starts: dict[str, Shape] = {}
        obstacles: dict[str, Shape] = {}
        for gid, row in rows.items():
            bottom, top = row.get("z0"), row.get("z1")
            if not _level(bottom) or not _level(top) or bottom >= top:
                return []
            if bottom > h or top < z:
                continue
            s = sh.get(gid)
            if not _valid(s) or row.get("gid", gid) != gid:
                return []
            kind, view = row.get("kind"), row.get("view")
            if top == z and view == lo and kind == "floor_slab":
                bases[gid] = s
            if bottom == h:
                starts[gid] = s
                if kind == "vertical" and view == hi:
                    heads[gid] = s
            if bottom < h and top > z:
                obstacles[gid] = s
                if bottom == z and top == h and kind == "vertical" and view == lo:
                    spans[gid] = s

        anchors = _anchors(spans, lower, upper)
        if not bases or not anchors:
            return []
        footing = union_all(list(bases.values()))
        slab = union_all(list(_profiles(maps[lo], lo, "slab").values()))
        contacts = match(lower, upper, footing)
        pairs: list[_Pair] = []
        occupied: set[str] = set()
        for gid, q in sorted(heads.items()):
            a, b = _hits(q, lower), _hits(q, upper)
            if len(a) != 1 or len(b) != 1 or not q.equals(upper[b[0]]):
                continue
            p = lower[a[0]]
            contact = contacts[b[0]]
            if contact["code"] != "weak_contact" or contact["coverage"] <= 0:
                continue
            pair = _pair(gid, a[0], b[0], p, q)
            if pair is None:
                continue
            # Оболочка служит только проверке. В результат она не попадает.
            zone = p.union(q).convex_hull
            if (
                not footing.covers(zone)
                or not slab.covers(zone)
                or _hits(zone, lower) != a
                or _hits(zone, upper) != b
                or _hits(zone, starts) != [gid]
            ):
                continue
            # Уже построенная призма подтверждает ряд, но её нельзя добавить дважды.
            hits = _hits(zone, obstacles)
            if hits:
                if (
                    len(hits) != 1
                    or hits[0] not in spans
                    or not spans[hits[0]].equals(p)
                ):
                    continue
                occupied.add(gid)
            pairs.append(pair)

        result = []
        targets = set(ids) - occupied
        for pair in pairs:
            if pair.gid not in targets:
                continue
            peers = _peers(pair, pairs)
            if not peers:
                continue
            shape = lower[pair.lower]
            result.append(
                {
                    "view": lo,
                    "tag": f"{lo}:{pair.lower}:span",
                    "kind": "vertical",
                    "shape": shape,
                    "z0": z,
                    "z1": h,
                    "basis": "repeated_offset_row",
                    "accepted": False,
                    "evidence": {
                        "lower": pair.lower,
                        "upper": pair.upper,
                        "upper_view": hi,
                        "gid": pair.gid,
                        "anchors": anchors,
                        "slabs": sorted(_hits(shape, bases)),
                        "row": peers,
                        "offset_mm": list(pair.shift),
                        "contact": contacts[pair.upper],
                    },
                }
            )
        return result
    except (KeyError, ValueError, ShapelyError):
        return []
