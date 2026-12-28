"""План этажа, мимо которого прошла вертикаль: что он говорит об этом месте.

Вертикаль стоит на своём листе, плита над ней нашлась только через этаж. План между ними обязан
её показать, даже если ни одной вертикали на нём не принято; план только плит о них молчит и
сюда не попадает. Место не доказано, если план его показывает, а вертикали на нём нет: тогда она
кончилась ниже, а её плита не построена. Доказывает место одно из трёх:

* плита этажа там стоит выше основной: закрывшая вертикаль плита — этого же плана или так низко
  над ним, что этаж под ней не помещается;
* вертикаль на плане начерчена: там сечение, которое движок оставил спорным, или её контур
  лежит под сплошными линиями того же пера, каким на листе обведены принятые вертикали;
* план — фрагмент: место за его крайней осью, наружу от него на плане ничего нет, а на листах
  ниже и выше оси идут дальше. Ось, которая на листе напечатана, но не прочитана, фрагмент
  отменяет: лист мог показать и это место.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise
from typing import Final

from cad_monolith.opening_marks import Stroke
from monolith_sheet_places import Affine, Grid, _norm
from shapely import STRtree, union_all
from shapely.affinity import affine_transform, translate
from shapely.geometry import LineString, Polygon, box
from shapely.geometry.base import BaseGeometry

# Контур маски снят с этих же линий: расходятся они на погрешность посадки листа. КР2 346 и 352:
# из 5599 вертикалей, принятых и этажом выше, 97 % лежат под линиями на 0,95 и больше (остальные
# слиты там со стеной); у вертикалей, которых выше нет, чужие линии дают не больше 0,87.
_TOL_MM: Final = 25.0
_DRAWN: Final = 0.95
# Обводка сечения на листе — одно-два соседних пера; видимые контуры и проекции вдвое тоньше.
_SAME_PEN: Final = 0.75
# Перо обводки — самое толстое из тех, которыми начерчена хотя бы половина контура вертикалей.
_PEN_SHARE: Final = 0.5
# Оси дальше крайней: ближе допуска посадки — та же ось.
_AXIS_MM: Final = 100.0
# Просвет между плитами меньше метра — не этаж.
_CLEAR_MM: Final = 1000
_FAR_MM: Final = 1e6
_WAYS: Final = ((1, 0), (-1, 0), (0, 1), (0, -1))


@dataclass(frozen=True)
class Drawing:
    """Начерченное на листе: сплошные линии с пером в пунктах листа и надписи."""

    strokes: Sequence[Stroke]
    texts: Sequence[str]


@dataclass(frozen=True)
class Plan:
    """Вид в общей сетке: оси, всё построенное, вертикали и сам чертёж."""

    place: Affine
    grid: Grid
    axes: frozenset[str]
    # Оси, прочитанные на листе любым его видом.
    sheet_axes: frozenset[str]
    built: tuple[BaseGeometry, ...]
    uprights: tuple[BaseGeometry, ...]
    # Начерченные сечения, которые движок не связал с сеткой осей или с маркой вертикали.
    disputed: tuple[BaseGeometry, ...]
    drawing: Callable[[], Drawing | None]

    def _reach(self, way: tuple[int, int]) -> float | None:
        """Смещение крайней оси вида в сторону `way`; None — осей этого ряда нет."""
        dx, dy = way
        rows = [self.grid[a] for a in self.axes if a in self.grid]
        return max((c * (dx + dy) for x, y, c in rows if x * dx + y * dy), default=None)

    def reaches(self, way: tuple[int, int], limit: float) -> bool:
        far = self._reach(way)
        return far is not None and far > limit + _AXIS_MM

    def _unread(self, way: tuple[int, int], limit: float) -> bool:
        """За крайней осью есть ось тома, которая на листе напечатана, но не прочитана."""
        dx, dy = way
        beyond = {
            a
            for a, (x, y, c) in self.grid.items()
            if x * dx + y * dy and c * (dx + dy) > limit + _AXIS_MM
        }
        drawing = self.drawing()
        return drawing is None or bool(
            (beyond - self.sheet_axes) & {_norm(text) for text in drawing.texts}
        )

    def hidden(self, area: BaseGeometry, below: Plan, above: Plan) -> BaseGeometry:
        """Часть места, которой на этом виде нет: он кончается раньше листов ниже и выше."""
        found: list[BaseGeometry] = []
        for way in _WAYS:
            limit = self._reach(way)
            if limit is None or not (below.reaches(way, limit) and above.reaches(way, limit)):
                continue
            place = area.intersection(_beyond(way, limit))
            if place.is_empty or self._unread(way, limit):
                continue
            # Построенное на виде показывает и всё, что ближе него к крайней оси.
            shown = [_swept(g, way) for g in self.built if g.intersects(_beyond(way, limit))]
            found.append(place.difference(union_all(shown)))
        return union_all(found)

    @cached_property
    def _outlines(self) -> list[LineString]:
        """Линии пером обводки принятых вертикалей, в сетке. Пусто — перо не узнать."""
        drawing = self.drawing()
        if drawing is None or not self.uprights:
            return []
        lines: dict[float, list[LineString]] = {}
        for a, b, pen in drawing.strokes:
            lines.setdefault(pen, []).append(affine_transform(LineString([a, b]), self.place))
        ring = union_all([g.boundary for g in self.uprights])
        # Штриховка и проекции тоже касаются контура, но они тоньше обводки.
        for pen in sorted(lines, reverse=True):
            if _under(ring, lines[pen]) >= _PEN_SHARE:
                return [g for p, rows in lines.items() if p >= _SAME_PEN * pen for g in rows]
        return []

    def drawn(self, part: BaseGeometry, whole: BaseGeometry) -> bool:
        """Начерчен ли на виде контур части вертикали; раздел частей контуром не считается."""
        edge = part.boundary.intersection(whole.boundary.buffer(1))
        return edge.length > 0 and _under(edge, self._outlines) >= _DRAWN


def _under(edge: BaseGeometry, lines: Sequence[LineString]) -> float:
    """Доля контура, под которой лежат линии."""
    near = STRtree(lines).query(edge, predicate="dwithin", distance=_TOL_MM).tolist()
    ink = union_all([lines[i].buffer(_TOL_MM) for i in near])
    return float(edge.intersection(ink).length / edge.length)


def _beyond(way: tuple[int, int], limit: float) -> BaseGeometry:
    dx, dy = way
    at = limit * (dx + dy)
    far = at + (dx + dy) * _FAR_MM
    low, high = min(at, far), max(at, far)
    return box(low, -_FAR_MM, high, _FAR_MM) if dx else box(-_FAR_MM, low, _FAR_MM, high)


def _swept(shape: BaseGeometry, way: tuple[int, int]) -> BaseGeometry:
    """Место от контура внутрь здания, против стороны `way`."""
    dx, dy = -way[0] * _FAR_MM, -way[1] * _FAR_MM
    rings = [g.exterior for g in getattr(shape, "geoms", [shape]) if isinstance(g, Polygon)]
    sides = [
        Polygon([a, b, (b[0] + dx, b[1] + dy), (a[0] + dx, a[1] + dy)]).buffer(0)
        for ring in rings
        for a, b in pairwise(ring.coords)
    ]
    return union_all([shape, translate(shape, dx, dy), *sides])


def unproved(
    piece: BaseGeometry,
    whole: BaseGeometry,
    storeys: Sequence[tuple[int, Mapping[str, Plan]]],
    below: Plan,
    above: tuple[str, Plan, int],
) -> tuple[BaseGeometry, str]:
    """Часть вертикали, которую пройденный план показывает пустой, и имя этого плана.

    Планы сгруппированы по отметкам: на одном этаже хватает листа, где вертикаль начерчена.
    `above` — имя и план закрывшего листа и верх вертикали.
    """
    name, closing, top = above
    found: dict[str, BaseGeometry] = {}
    for level, storey in storeys:
        if name in storey or top - level < _CLEAR_MM:
            continue
        seen = union_all([g for p in storey.values() for g in p.disputed])
        for key, plan in storey.items():
            rest = piece.difference(plan.hidden(piece, below, closing)).difference(seen)
            parts = [
                g
                for g in getattr(rest, "geoms", [rest])
                if isinstance(g, Polygon)
                and not g.is_empty
                and not any(p.drawn(g, whole) for p in storey.values())
            ]
            if parts:
                found[key] = union_all(parts)
    return union_all(list(found.values())), next(iter(found), "")
