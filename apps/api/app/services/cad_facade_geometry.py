"""Грани плиты и развёртки фасадов. Координаты DXF в мм, комплексное число означает (x, y)."""

from __future__ import annotations

import cmath
import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

from pydantic import JsonValue

from app.contracts.cad_building3d import CadBuilding3dFloorRead
from app.contracts.cad_facades import FacadeAxis, FacadeViewRead
from app.contracts.cad_facades_v2 import FacadeElementV2
from app.services import cad_building3d as building
from app.services import cad_facade_windows as fw

type Data = dict[str, JsonValue]
type Line = tuple[complex, complex]  # Точка и единичная нормаль к оси.
EPS = 1e-6
TOL = fw.AXES_FIT_TOLERANCE_MM
PLANE_TOL_MM = 10.0
PARALLEL_COS = math.cos(math.radians(1))
AMBIGUOUS = "facade_chain_ambiguous"


def dot(a: complex, b: complex) -> float:
    return (a * b.conjugate()).real


def xy(point: complex) -> list[JsonValue]:
    return [point.real, point.imag]


@dataclass(frozen=True, slots=True)
class Plan:
    floor: CadBuilding3dFloorRead
    axes: building.FloorAxes
    number: int | None = None
    windows: building.WindowSource | None = None

    @property
    def rotation(self) -> complex:
        return cmath.rect(1, math.radians(self.floor.rotation_deg))

    def site(self, point: complex) -> complex:
        return self.rotation * point + complex(*self.floor.offset_mm)

    def lines(self) -> dict[str, list[Line]]:
        # В сборке к контуру уже применены и поворот, и сдвиг. Оси ещё в кадре листа.
        lines: dict[str, list[Line]] = {}
        for positions, normal in ((self.axes.vertical, 1 + 0j), (self.axes.horizontal, 1j)):
            for label, value in positions.items():
                line = self.site(value * normal), self.rotation * normal
                lines.setdefault(label, []).append(line)
        for axis in self.axes.oblique:
            n = 1j * complex(*axis.direction)
            if abs(n) > EPS:
                line = self.site(complex(*axis.point_mm)), self.rotation * n / abs(n)
                lines.setdefault(axis.label, []).append(line)
        return lines


@dataclass(frozen=True, slots=True)
class Edge:
    id: str
    part: int
    start: complex
    end: complex
    direction: complex
    length: float

    @property
    def normal(self) -> complex:
        return -1j * self.direction

    def cross(self, line: Line) -> float | None:
        """Проекция точки пересечения оси с прямой ребра на его направляющую."""
        point, normal = line
        cosine = dot(normal, self.direction)
        if abs(cosine) < EPS:
            return None
        distance = dot(point - self.start, normal) / cosine
        return distance if -TOL <= distance <= self.length + TOL else None


def contours(floor: CadBuilding3dFloorRead) -> Iterator[list[Edge]]:
    if floor.outline_source != "slab":
        return
    for part, raw in enumerate((floor.outline, *floor.outline_parts)):
        if any(len(p) < 2 or not all(map(math.isfinite, p[:2])) for p in raw):
            continue
        points = [complex(x, y) for x, y in building._open_ring(raw)]
        # Обход против часовой стрелки, наружу всегда вправо.
        area = math.fsum(dot(a * 1j, b) for a, b in pairwise([*points, *points[:1]]))
        if len(points) < 3 or abs(area) < EPS:
            continue
        if area < 0:
            points.reverse()
        edges = []
        for a, b in pairwise([*points, points[0]]):
            length = abs(b - a)
            if length > EPS:
                coords = ",".join(str(round(v)) for v in (a.real, a.imag, b.real, b.imag))
                key = f"{floor.group_key}:{coords}"
                edges.append(Edge(key, part, a, b, (b - a) / length, length))
        if len(edges) >= 3:
            yield edges


@dataclass(frozen=True, slots=True)
class Segment:
    edge: Edge
    c0: float

    @property
    def c1(self) -> float:
        return self.c0 + self.edge.length

    def clip(self, lo: float, hi: float) -> Segment:
        """Координата развёртки сохраняется и после обрезки ребра."""
        e = self.edge
        start = e.start + (lo - self.c0) * e.direction
        end = e.end + (hi - self.c1) * e.direction
        return Segment(replace(e, start=start, end=end, length=hi - lo), lo)

    def overlap(self, start: complex, end: complex) -> Segment | None:
        e = self.edge
        delta = end - start
        if abs(delta) < EPS or dot(e.direction, delta) < PARALLEL_COS * abs(delta):
            return None
        lo = self.c0 + max(0.0, dot(start - e.start, e.direction))
        hi = self.c0 + min(e.length, dot(end - e.start, e.direction))
        if hi - lo <= EPS:
            return None
        common = self.clip(lo, hi)
        normal = -1j * delta / abs(delta)
        offsets = (dot(p - start, normal) for p in (common.edge.start, common.edge.end))
        return common if max(map(abs, offsets)) <= PLANE_TOL_MM else None

    def read(self) -> Data:
        return {
            "edge_id": self.edge.id,
            "part": self.edge.part,
            "start_mm": xy(self.edge.start),
            "end_mm": xy(self.edge.end),
            "normal": xy(self.edge.normal),
            "c0_mm": self.c0,
            "c1_mm": self.c1,
        }


@dataclass(frozen=True, slots=True)
class Fit:
    plan: Plan
    segments: tuple[Segment, ...]
    a: float
    b: float
    deviation: float
    count: int
    checked: bool


def _runs(edges: list[Edge], first: Line, unfolded: bool) -> Iterator[list[Segment]]:
    """Плоская проекция уступов или длина пути по граням для разных направлений осей."""
    for i, start in enumerate(edges):
        if start.cross(first) is None:
            continue
        run = []
        distance = 0.0
        for edge in edges[i:] + edges[:i]:
            if not unfolded:
                cosine = dot(start.direction, edge.direction)
                if abs(cosine) < EPS:  # торец уступа
                    continue
                if cosine < 1 - EPS:
                    break
                distance = dot(edge.start - start.start, start.direction)
            run.append(Segment(edge, distance))
            distance += edge.length
        yield run


class _TooManyPathsError(Exception):
    """На одном шаге развёртки остаётся слишком много равноправных цепочек."""


def _paths(
    run: list[Segment], lines: list[Line], unfolded: bool
) -> Iterator[tuple[list[float], int]]:
    """Метки идут слева направо. У развёртки каждый поворот подтверждён осями."""
    paths: list[tuple[list[float], int]] = [([], 0)]
    for index, line in enumerate(lines):
        hits: list[tuple[float, int]] = []
        for j, segment in enumerate(run if index else run[:1]):
            t = segment.edge.cross(line)
            if t is None:
                continue
            # Вершина на стыке принадлежит первой ненулевой грани вида.
            if (not index and t >= segment.edge.length - EPS) or (
                index == len(lines) - 1 and t <= EPS
            ):
                continue
            c = segment.c0 + t
            if hits and abs(c - hits[-1][0]) < EPS:
                continue
            hits.append((c, j))
        next_paths: list[tuple[list[float], int]] = []
        for values, last in paths:
            for c, j in hits:
                if j < last or (unfolded and j > last + 1) or (values and c <= values[-1] + EPS):
                    continue
                next_paths.append(([*values, c], j))
                if len(next_paths) > 256:
                    raise _TooManyPathsError
        if not next_paths:
            return
        paths = next_paths
    yield from paths


def match(plan: Plan, view: FacadeViewRead) -> Fit | str:
    lines = plan.lines()
    common: list[tuple[FacadeAxis, Line]] = []
    seen: set[str] = set()
    for axis in sorted(view.axes, key=lambda item: item.x):
        key = next((k for k in (axis.label_full, axis.label) if k and k in lines), None)
        if key is None:
            continue
        if key in seen or len(lines[key]) != 1:
            return AMBIGUOUS
        seen.add(key)
        common.append((axis, lines[key][0]))
    if len(common) < fw.MIN_AXES:
        return fw.CODE_NOT_LINKED
    for name, first in ((view.axis_from, True), (view.axis_to, False)):
        if not name:
            continue
        hits = [i for i, (m, _) in enumerate(common) if name in (m.label, m.label_full)]
        if len(hits) != 1:
            return fw.CODE_ORIENTATION
        index = hits[0]
        common = common[index:] if first else common[: index + 1]
    axes = [line for _, line in common]
    unfolded = any(abs(dot(axes[0][1], n)) < 1 - EPS for _, n in axes[1:])
    found: Fit | None = None
    issue = fw.CODE_AXES_MISMATCH
    for edges in contours(plan.floor):
        for run in _runs(edges, axes[0], unfolded):
            try:
                for values, last in _paths(run, axes, unfolded):
                    pairs = [(m.x, c, m.u_mm) for (m, _), c in zip(common, values, strict=True)]
                    fit = fw._fit([(x, c) for x, c, _ in pairs])
                    if not fit or fit[0] <= 0 or fit[2] > TOL + EPS:
                        continue
                    units = fw._units_consistent(pairs)
                    if units is False or any(
                        fw._units_consistent(pair) is False for pair in pairwise(pairs)
                    ):
                        issue = fw.CODE_UNITS_MISMATCH
                        continue
                    checked = len(common) >= fw.MIN_AXES_FOR_CHECK or units is True
                    segments = tuple(
                        s.clip(max(s.c0, values[0]), min(s.c1, values[-1]))
                        for s in run[: last + 1]
                        if min(s.c1, values[-1]) - max(s.c0, values[0]) > EPS
                    )
                    if segments and found:
                        return AMBIGUOUS
                    if segments:
                        found = Fit(plan, segments, *fit, len(common), checked)
            except _TooManyPathsError:
                return AMBIGUOUS
    return found or issue


# Сравнение видов только в пределах общей грани. Зоны и проёмы могут перекрываться.
OPENINGS = ("window", "curtain_wall", "entrance_door", "balcony_door")
type Polygon = list[tuple[float, float]]
type Stroke = tuple[float, float, float, float]  # x0, x1, k, b прямой z = kx + b


def horizontal_span(item: FacadeElementV2, fit: Fit) -> tuple[float, float] | None:
    xs = [p[0] for p in item.polygon] or list((item.bbox or ())[::2])
    return (fit.a * min(xs) + fit.b, fit.a * max(xs) + fit.b) if xs else None


def _polygon(item: FacadeElementV2, fit: Fit) -> Polygon | None:
    lo, hi = item.z_bottom_mm, item.z_top_mm
    if item.height_mm is not None and item.height_mm > 0:
        if hi is None and lo is not None:
            hi = lo + item.height_mm
        if lo is None and hi is not None:
            lo = hi - item.height_mm
    span = horizontal_span(item, fit)
    if not span or lo is None or hi is None or lo >= hi or span[0] >= span[1]:
        return None
    left, right = span
    if not item.polygon:
        return [(left, lo), (right, lo), (right, hi), (left, hi)]
    ys = [y for _, y in item.polygon]
    low, high = min(ys), max(ys)
    if low == high or len(ys) < 3:
        return None
    return [(fit.a * x + fit.b, hi - (y - low) * (hi - lo) / (high - low)) for x, y in item.polygon]


def _strokes(polygon: Polygon, segment: Segment) -> list[Stroke]:
    result = []
    for p, q in pairwise([*polygon, polygon[0]]):
        (x0, z0), (x1, z1) = sorted((p, q))
        left, right = max(segment.c0, x0), min(segment.c1, x1)
        if right - left > EPS:
            k = (z1 - z0) / (x1 - x0)
            result.append((left, right, k, z0 - k * x0))
    return result


def _net_area(shapes: list[tuple[bool, list[Stroke]]]) -> float:
    """Между вершинами и пересечениями высота сечения линейна. Интеграл точен в середине."""
    strokes = [s for _, sides in shapes for s in sides]
    cuts = {x for s in strokes for x in s[:2]}
    slopes = [s for s in strokes if s[2]]
    for x0, x1, k, b in slopes:
        for u0, u1, m, d in strokes:
            if k != m and max(x0, u0) < (cross := (d - b) / (k - m)) < min(x1, u1):
                cuts.add(cross)
    area = 0.0
    for left, right in pairwise(sorted(cuts)):
        x = (left + right) / 2
        events: list[tuple[float, bool, int]] = []
        for hole, sides in shapes:
            values = sorted(k * x + b for lo, hi, k, b in sides if lo <= x < hi)
            events.extend((z, hole, 1 if i % 2 == 0 else -1) for i, z in enumerate(values))
        counts = [0, 0]
        prev = 0.0
        for z, hole, delta in sorted(events):
            if counts[0] and not counts[1]:
                area += (z - prev) * (right - left)
            counts[hole] += delta
            prev = z
    return area


@dataclass(frozen=True, slots=True)
class Metrics:
    net_mm2: float | None
    openings: list[tuple[str, float, float, float, float]]
    openings_mm2: float

    def conflicts(self, other: Metrics) -> bool:
        a, b = self.net_mm2, other.net_mm2
        allowance = 0.0
        if a is None or b is None:
            if len(self.openings) != len(other.openings):
                return True
            a, b = self.openings_mm2, other.openings_mm2
            # Допустимая разница высот сама по себе не даёт конфликт площадей.
            pairs = zip(sorted(self.openings), sorted(other.openings), strict=True)
            for (kind, left, right, lo, hi), (other_kind, x, y, bottom, top) in pairs:
                dh = abs((hi - lo) - (top - bottom))
                delta = max(abs(lo - bottom), abs(hi - top), dh)
                if kind != other_kind or delta > fw.HEIGHT_CONFLICT_MM:
                    return True
                allowance += dh * min(right - left, y - x)
        if abs(a - b) > 0.02 * min(a, b) + allowance + EPS:
            return True
        return self._height_conflict(other) or other._height_conflict(self)

    def _height_conflict(self, other: Metrics) -> bool:
        for kind, left, right, low, high in self.openings:
            differences = []
            for other_kind, x, y, bottom, top in other.openings:
                if kind != other_kind:
                    continue
                if min(right, y) - max(left, x) < fw.MIN_OVERLAP * max(right - left, y - x):
                    continue
                if min(high, top) <= max(low, bottom):
                    continue
                diff = max(abs(bottom - low), abs(top - high), abs((top - bottom) - (high - low)))
                differences.append(diff)
            if differences and min(differences) > fw.HEIGHT_CONFLICT_MM:
                return True
        return False


def metrics(items: Sequence[FacadeElementV2], fit: Fit, segment: Segment) -> Metrics:
    shapes = []
    area = 0.0
    windows: list[tuple[str, float, float, float, float]] = []
    complete = True
    for item in items:
        hole = item.element_kind in OPENINGS
        if not hole and item.element_kind != "cladding_zone":
            continue
        polygon = _polygon(item, fit)
        if not polygon:
            complete = False
            continue
        strokes = _strokes(polygon, segment)
        if not strokes:
            continue
        shapes.append((hole, strokes))
        if hole:
            xs, zs = [x for x, _ in polygon], [z for _, z in polygon]
            left = max(min(xs) - segment.c0, 0.0)
            right = min(max(xs), segment.c1) - segment.c0
            windows.append((item.element_kind, left, right, min(zs), max(zs)))
            area += _net_area([(False, strokes)])
    known = complete and any(not hole for hole, _ in shapes)
    return Metrics(_net_area(shapes) if known else None, windows, area)


def depth_planes(fit: Fit) -> list[Data]:
    """Раздельно по направлению грани. За ноль принимаем наиболее протяжённую плоскость."""
    groups: list[list[Segment]] = []
    for segment in fit.segments:
        for group in groups:
            if dot(group[0].edge.normal, segment.edge.normal) > 1 - EPS:
                group.append(segment)
                break
        else:
            groups.append([segment])
    result: list[Data] = []
    for group in groups:
        normal = group[0].edge.normal
        depths = sorted(((dot(s.edge.start, normal), s) for s in group), key=lambda pair: pair[0])
        clusters: list[list[tuple[float, Segment]]] = []
        for d, s in depths:
            if not clusters or d - clusters[-1][0][0] > fw.DEPTH_TOLERANCE_MM:
                clusters.append([])
            clusters[-1].append((d, s))

        def length(cluster: list[tuple[float, Segment]]) -> float:
            return sum(s.edge.length for _, s in cluster)

        def depth(cluster: list[tuple[float, Segment]]) -> float:
            return sum(d * s.edge.length for d, s in cluster) / length(cluster)

        base = depth(max(clusters, key=length))
        for cluster in clusters:
            result.append(
                {
                    "plane_depth_mm": round(depth(cluster) - base, 3),
                    "edge_ids": [s.edge.id for _, s in cluster],
                    "normal": xy(normal),
                }
            )
    return result
