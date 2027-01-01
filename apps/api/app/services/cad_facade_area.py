"""Развёртка фасада в мм. Интегрирование по всем вершинам и пересечениям рёбер."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from math import fsum, inf, isfinite
from sys import float_info

from pydantic import BaseModel, ConfigDict

from app.contracts.cad_facades_v2 import FacadeBindingRead, FacadeElementV2
from app.services import cad_facade_geometry as geo

type Point = tuple[float, float]
type Ring = Sequence[Point]
type Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Polygon:
    shell: Ring
    holes: Sequence[Ring] = ()

    @property
    def bounds(self) -> Box:
        xs, ys = zip(*self.shell, strict=True)
        return min(xs), min(ys), max(xs), max(ys)


def rectangle(left: float, bottom: float, right: float, top: float) -> Polygon:
    return Polygon(((left, bottom), (right, bottom), (right, top), (left, top)))


@dataclass(frozen=True, slots=True)
class _Edge:
    key: str
    ring: int
    left: float
    right: float
    y: float
    slope: float

    def at(self, x: float) -> float:
        return self.y + (x - self.left) * self.slope


def _edges(shapes: Mapping[str, Polygon]) -> Iterator[_Edge]:
    for key, polygon in shapes.items():
        for i, ring in enumerate((polygon.shell, *polygon.holes)):
            if not all(isfinite(x) and isfinite(y) for x, y in ring):
                raise ValueError("Координаты полигона должны быть конечными")
            if len(ring) < 3:
                continue
            for a, b in pairwise([*ring, ring[0]]):
                (x, y), (u, v) = sorted((a, b))
                if x < u:
                    yield _Edge(key, i, x, u, y, (v - y) / (u - x))


def _events(edges: Sequence[_Edge]) -> list[float]:
    events: set[float] = set()
    active: list[_Edge] = []
    for edge in edges:
        x = edge.left
        events.update((x, edge.right))
        active = [other for other in active if other.right > x]
        for other in active:
            if edge.slope != other.slope:
                cross = x + (other.at(x) - edge.y) / (edge.slope - other.slope)
                if x < cross < min(edge.right, other.right):
                    events.add(cross)
        active.append(edge)
    return sorted(events)


def cells(shapes: Mapping[str, Polygon]) -> Iterator[tuple[frozenset[str], float]]:
    """Площадь ячейки и ключи покрывающих её полигонов, независимо от обхода колец.

    Между событиями порядок рёбер постоянен. Длина вертикального сечения линейна,
    поэтому площадь трапеции равна ширине полосы на длину сечения посередине.
    """
    edges = sorted(_edges(shapes), key=lambda e: e.left)
    active: list[_Edge] = []
    index = 0
    for left, right in pairwise(_events(edges)):
        while index < len(edges) and edges[index].left <= left:
            active.append(edges[index])
            index += 1
        active = [edge for edge in active if edge.right > left]
        mid = left + (right - left) / 2
        rings: dict[str, set[int]] = defaultdict(set)
        inside: set[str] = set()
        prev = 0.0
        for edge in sorted(active, key=lambda e: e.at(mid)):
            y = edge.at(mid)
            if inside and y > prev:
                yield frozenset(inside), (right - left) * (y - prev)
            rings[edge.key] ^= {edge.ring}
            if rings[edge.key] == {0}:
                inside.add(edge.key)
            else:
                inside.discard(edge.key)
            prev = y


def area_mm2(polygons: Sequence[Polygon], subtract: Sequence[Polygon] = ()) -> float:
    """Площадь объединения за вычетом проёмов. Для самопересечений действует правило чётности."""
    shapes = {str(i): p for i, p in enumerate((*polygons, *subtract))}
    cuts = {str(i) for i in range(len(polygons), len(shapes))}
    return fsum(area for ids, area in cells(shapes) if ids.isdisjoint(cuts))


def intersection(one: Box, other: Box) -> Box | None:
    x, z = max(one[0], other[0]), max(one[1], other[1])
    u, v = min(one[2], other[2]), min(one[3], other[3])
    return (x, z, u, v) if u > x and v > z else None


def _except(box: Box, cut: Box) -> Iterator[Box]:
    common = intersection(box, cut)
    if common is None:
        yield box
        return
    x, z, u, v = box
    a, b, c, d = common
    if x < a:
        yield x, z, a, v
    if u > c:
        yield c, z, u, v
    if z < b:
        yield a, z, c, b
    if v > d:
        yield a, d, c, v


def span_length(spans: Iterable[Point]) -> float:
    end = -inf
    length = 0.0
    for a, b in sorted(spans):
        length += max(0, b - max(a, end))
        end = max(end, b)
    return length


class Segment(BaseModel):
    """Фрагмент грани в координатах плана и развёртки."""

    model_config = ConfigDict(allow_inf_nan=False)
    edge_id: str
    c0_mm: float
    c1_mm: float
    z_bottom_mm: float | None = None
    z_top_mm: float | None = None
    start_mm: Point
    end_mm: Point
    normal: Point | None = None
    a: float | None = None
    b: float = 0

    @property
    def box(self) -> Box:
        return (
            self.c0_mm,
            -inf if self.z_bottom_mm is None else self.z_bottom_mm,
            self.c1_mm,
            inf if self.z_top_mm is None else self.z_top_mm,
        )

    @property
    def axis(self) -> complex:
        delta = complex(*self.end_mm) - complex(*self.start_mm)
        return delta / abs(delta)

    def project(self, other: Segment, left: float, right: float) -> Box | None:
        """Проекция соседней привязки на интервал своей развёртки с допусками PR-F3."""
        start, axis = complex(*self.start_mm), self.axis
        p = start + (left - self.c0_mm) * axis
        q = start + (right - self.c0_mm) * axis
        line = geo.Segment(geo.Edge(self.edge_id, 0, p, q, axis, right - left), left)
        a = complex(*other.start_mm)
        b = a + (other.c1_mm - other.c0_mm) * other.axis
        if self.normal and other.normal:
            if geo.dot(complex(*self.normal), complex(*other.normal)) < geo.PARALLEL_COS:
                return None
            if geo.dot(axis, b - a) < 0:
                a, b = b, a
        common = line.overlap(a, b)
        if not common:
            return None
        # У одного интервала развёртки сдвиг плана в пределах допуска не создаёт узкую полосу.
        if (
            self.c0_mm == other.c0_mm
            and self.c1_mm == other.c1_mm
            and self.c1_mm - self.c0_mm - common.edge.length <= geo.PLANE_TOL_MM
        ):
            return other.box
        return common.c0, other.box[1], common.c1, other.box[3]

    def profile(self, e: FacadeElementV2) -> Polygon | None:
        """Как в IFC, X в долях листа, Z по отметкам. Явные размеры уже в мм."""
        bottom, top = e.z_bottom_mm, e.z_top_mm
        if e.height_mm and e.height_mm > 0:
            if bottom is None and top is not None:
                bottom = top - e.height_mm
            if top is None and bottom is not None:
                top = bottom + e.height_mm
        if bottom is None or top is None or bottom >= top:
            return None
        x, u = e.u0_mm, e.u1_mm
        if e.width_mm and e.width_mm > 0:
            if x is None and u is not None:
                x = u - e.width_mm
            if u is None and x is not None:
                u = x + e.width_mm
        if e.polygon:
            if len(e.polygon) < 3:
                return None
            left, low, right, high = Polygon(e.polygon).bounds
            if left == right or low == high:
                return None
            if self.a:
                x, u = self.a * left + self.b, self.a * right + self.b
            if x is None or u is None or x == u:
                return None
            return Polygon(
                [
                    (
                        x + (p - left) * (u - x) / (right - left),
                        top - (q - low) * (top - bottom) / (high - low),
                    )
                    for p, q in e.polygon
                ]
            )
        if self.a and e.bbox:
            x, u = self.a * e.bbox[0] + self.b, self.a * e.bbox[2] + self.b
        if x is None or u is None or x == u:
            return None
        return rectangle(min(x, u), bottom, max(x, u), top)


def segments(binding: FacadeBindingRead, warnings: set[str]) -> Iterator[Segment]:
    ids = binding.covered_edge_ids
    if not binding.segments:
        if not any(i.get("code") == "facade_duplicate_view" for i in binding.issues or ()):
            warnings.add("facade_no_segment")
        return
    for row in binding.segments:
        if ids is not None and row.get("edge_id") not in ids:
            continue
        try:
            s = Segment.model_validate({**(binding.axis_transform or {}), **row})
            x, z, u, v = s.box
            length = abs(complex(*s.end_mm) - complex(*s.start_mm))
            if not s.edge_id or x >= u or z >= v or not geo.EPS < length < inf:
                raise ValueError("Вырожденный участок привязки")
        except (ValueError, OverflowError):
            warnings.add("facade_invalid_segment")
            continue
        yield s


@dataclass
class Coverage:
    """Занятые участки одного здания, включая предыдущие планы текущего вида."""

    occupied: list[Segment] = field(default_factory=list)

    def claim(self, spans: Sequence[Segment]) -> Iterator[tuple[Segment, Box]]:
        for s in spans:
            x, z, u, v = s.box
            free = [s.box]
            for other in self.occupied:
                if z >= other.box[3] or v <= other.box[1]:
                    continue
                if cut := s.project(other, x, u):
                    free = [part for box in free for part in _except(box, cut)]
                    if not free:
                        break
            if free:
                self.occupied.append(s)
                for box in free:
                    yield s, box


@dataclass
class ElementArea:
    bounds: Box
    profile: Polygon
    parts: list[Box] = field(default_factory=list)
    gross: float = 0
    deducted: float = 0
    cuts: set[str] = field(default_factory=set)
    hosts: set[str] = field(default_factory=set)

    @property
    def width(self) -> float:
        return span_length((p[0], p[2]) for p in self.parts)

    def vertical(self, x: float) -> float:
        return span_length(
            (p[1], p[3]) for p in self.parts if p[0] <= x < p[2] or x == p[2] == self.bounds[2]
        )

    def horizontal(self, z: float) -> float:
        return span_length(
            (p[0], p[2]) for p in self.parts if p[1] <= z < p[3] or z == p[3] == self.bounds[3]
        )

    def grid_length(self, offset: float, *, vertical: bool) -> float:
        """Пересекаем ось сетки с профилем и покрытыми интервалами, исключая отверстия."""
        i, j = (0, 1) if vertical else (1, 0)
        pos = self.bounds[i] + offset
        events = []
        for n, ring in enumerate((self.profile.shell, *self.profile.holes)):
            if not ring:
                continue
            for a, b in pairwise([*ring, ring[0]]):
                if min(a[i], b[i]) <= pos < max(a[i], b[i]):
                    ratio = (pos - a[i]) / (b[i] - a[i])
                    events.append((a[j] + ratio * (b[j] - a[j]), n))
        inside: set[int] = set()
        prev = 0.0
        spans: list[Point] = []
        for y, n in sorted(events):
            if inside == {0} and y > prev:
                spans.extend(
                    (max(prev, p[j]), min(y, p[j + 2]))
                    for p in self.parts
                    if p[i] <= pos < p[i + 2]
                )
            inside ^= {n}
            prev = y
        return span_length(spans)

    @property
    def owns_center(self) -> bool:
        x, z, u, v = self.bounds
        return any(a <= (x + u) / 2 < c and b <= (z + v) / 2 < d for a, b, c, d in self.parts)


ZONES = ("cladding_zone", "plinth")
OPENINGS = ("window", "curtain_wall", "balcony_door", "entrance_door")


def _behind_glazing(
    binding: FacadeBindingRead, s: Segment, warnings: set[str], accepted: Collection[str]
) -> set[str]:
    behind: set[str] = set()
    depths: dict[str, float] = {}
    for record in binding.depth_planes or ():
        if record.get("base_z_mm") not in (None, s.z_bottom_mm):
            continue
        ids = record.get("edge_ids")
        if record.get("edge_id") not in (None, s.edge_id) or (
            isinstance(ids, list) and s.edge_id not in ids
        ):
            continue
        key = record.get("element_id", "")
        if not isinstance(key, str) or (not key and not ids and "opening_id" in record):
            continue
        screen = record.get("behind_glazing_of")
        if key and isinstance(screen, str) and screen in accepted:
            behind.add(key)
        depth = record.get("plane_depth_mm")
        if isinstance(depth, float | int):
            if not abs(depth) <= float_info.max:
                warnings.add("facade_invalid_depth")
            elif depths.setdefault(key, depth) != depth:
                warnings.add("facade_ambiguous_depth")
    return behind


@dataclass
class Areas:
    elements: dict[str, ElementArea] = field(default_factory=dict)
    silhouette: float | None = 0
    unclassified: float = 0

    def integrate(
        self,
        binding: FacadeBindingRead,
        segment: Segment,
        box: Box,
        items: Mapping[str, FacadeElementV2],
        warnings: set[str],
        profiles: Mapping[str, Polygon],
        silhouette: Polygon | None,
        ref: Segment | None = None,
    ) -> None:
        # Пустой ключ и NUL запрещены контрактом для element_id.
        shapes: dict[str, Polygon] = {}
        behind = _behind_glazing(binding, segment, warnings, items.keys())
        for key, item in items.items():
            poly = profiles.get(key) or segment.profile(item)
            if not poly:
                warnings.add("facade_missing_profile")
                continue
            if part := intersection(poly.bounds, box):
                shapes[key] = poly
                framed = (
                    ref.project(segment, part[0], part[2])
                    if ref is not None and ref is not segment
                    else part
                )
                entry = self.elements.setdefault(key, ElementArea(poly.bounds, poly))
                entry.parts.append(
                    (framed[0], part[1], framed[2], part[3]) if framed is not None else part
                )
        if silhouette:
            shapes["\0"] = silhouette
        elif not all(map(isfinite, box)):
            self.silhouette = None
            warnings.add("facade_missing_silhouette")
        if not all(map(isfinite, box)):
            if not shapes:
                return
            limits = [p.bounds for p in shapes.values()]
            clipped = intersection(
                box,
                (
                    min(b[0] for b in limits),
                    min(b[1] for b in limits),
                    max(b[2] for b in limits),
                    max(b[3] for b in limits),
                ),
            )
            if not clipped:
                return
            box = clipped
        shapes[""] = rectangle(*box)
        for keys, area in cells(shapes):
            if "" not in keys:
                continue
            ids = keys - {"", "\0"}
            zones = {k for k in ids if items[k].element_kind in ZONES}
            # Глубина стекла относительно плиты не задаёт принадлежность проёма стене.
            openings = {k for k in ids - behind if items[k].element_kind in OPENINGS}
            if self.silhouette is not None and (not silhouette or "\0" in keys):
                self.silhouette += area
                if not zones and not openings:
                    self.unclassified += area
            for key in ids:
                self.elements[key].gross += area
            if openings:
                for key in zones:
                    self.elements[key].deducted += area
                    self.elements[key].cuts.update(openings)
                for op in openings:
                    self.elements[op].hosts.update(zones)
