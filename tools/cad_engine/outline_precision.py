"""Локальный шлюз XY перед 3D. Вход — исходный El.geom, не округлённый JSON."""

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Literal

from shapely import MultiPolygon, Polygon
from shapely.errors import ShapelyError
from shapely.geometry.base import BaseGeometry

type XY = tuple[float, float]
type Ring = tuple[XY, ...]
type Part = tuple[Ring, ...]
type Parts = tuple[Part, ...]
type Cut = Literal["hole", "notch", "edge", "corner"]

# Численная устойчивость, не строительный допуск и не сетка привязки.
MIN_CLEARANCE_PT = 1e-8


class _Mode(Enum):
    SEND = 1


def _number(value: object) -> bool:
    if type(value) is int:
        return value.bit_length() <= 1023
    return type(value) is float and math.isfinite(value)


@dataclass(frozen=True)
class Frame:
    x0: float
    y0: float
    k: float
    rotation_deg: int = 0
    sx: float = 1
    sy: float = -1

    def forward(self, x: float, y: float) -> XY:
        u, v = (y, x) if self.rotation_deg == 90 else (x, y)
        return self.sx * (u - self.x0) * self.k, self.sy * (v - self.y0) * self.k

    def inverse(self, x: float, y: float) -> XY:
        u = self.x0 + self.sx * x / self.k
        v = self.y0 + self.sy * y / self.k
        return (v, u) if self.rotation_deg == 90 else (u, v)


@dataclass(frozen=True)
class Source:
    geom: BaseGeometry
    frame: Frame | None
    # Отдельная аннотация выреза. Не добавлять её к interiors материала.
    cut: Cut | None = None


@dataclass(frozen=True)
class Transfer:
    source: Source
    payload: str | None
    reasons: tuple[str, ...]


def _extract(geom: BaseGeometry) -> Parts:
    if isinstance(geom, Polygon):
        polys = [geom]
    elif isinstance(geom, MultiPolygon):
        polys = list(geom.geoms)
    else:
        raise ValueError("unsupported_geometry")
    if geom.is_empty or any(p.is_empty for p in polys):
        raise ValueError("empty")
    parts: list[Part] = []
    for poly in polys:
        rings: list[Ring] = []
        for ring in (poly.exterior, *poly.interiors):
            coords = list(ring.coords)
            if any(len(v) != 2 or not all(map(math.isfinite, v)) for v in coords):
                raise ValueError("not_finite_xy")
            rings.append(tuple((v[0], v[1]) for v in coords))
        parts.append(tuple(rings))
    return tuple(parts)


def _map(parts: Parts, fn: Callable[[float, float], XY]) -> Parts:
    return tuple(tuple(tuple(fn(*v) for v in ring) for ring in part) for part in parts)


def _vertices(parts: Parts) -> tuple[XY, ...]:
    return tuple(v for part in parts for ring in part for v in ring[:-1])


def _inspect(
    parts: Parts, label: str, scale: float, floor: float, reasons: list[str]
) -> tuple[float, tuple[float, ...]]:
    vertices = _vertices(parts)
    if not all(math.isfinite(c) for v in vertices for c in v):
        raise ValueError(f"{label}:nonfinite")
    polygons = [Polygon(p[0], p[1:]) for p in parts]
    whole = MultiPolygon(polygons)
    if not whole.is_valid:
        reasons.append(f"{label}:invalid")
    # GEOS допускает точечный контакт; minimum_clearance может игнорировать
    # совпавшие вершины. Для передачи отдельных тел этого недостаточно.
    if len(set(vertices)) != len(vertices):
        reasons.append(f"{label}:shared_vertex")
    gap = whole.minimum_clearance / scale
    if not math.isfinite(gap) or gap <= floor:
        reasons.append(f"{label}:clearance")
    areas = tuple(
        g.area / scale / scale
        for part, poly in zip(parts, polygons, strict=True)
        for g in (poly, *(Polygon(r) for r in part))
    )
    if not all(0 < a < math.inf for a in areas):
        reasons.append(f"{label}:area")
    return gap, areas


def _encode(pt: Parts, mm: Parts, cut: Cut | None) -> str:
    return json.dumps(
        {"polygons_pt": pt, "polygons_mm": mm, "cut": cut},
        allow_nan=False,
        separators=(",", ":"),
    )


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate_key")
    return result


def transfer(source: Source, *, received: object = _Mode.SEND) -> Transfer:
    """Проверить отправку или сверить полученный JSON с неизменным источником."""
    if received is not _Mode.SEND and (not isinstance(received, str) or not received.strip()):
        return Transfer(source, None, ("missing_wire",))
    frame = source.frame
    if (
        not isinstance(frame, Frame)
        or not all(_number(v) for v in (frame.x0, frame.y0, frame.k, frame.sx, frame.sy))
        or not 0 < frame.k < math.inf
        or type(frame.rotation_deg) is not int
        or frame.rotation_deg not in (0, 90)
        or frame.sx not in (-1, 1)
        or frame.sy not in (-1, 1)
    ):
        return Transfer(source, None, ("frame",))
    if source.cut not in (None, "hole", "notch", "edge", "corner"):
        return Transfer(source, None, ("cut",))
    reasons: list[str] = []
    try:
        pt = _extract(source.geom)
        mm = _map(pt, frame.forward)
        back = _map(mm, frame.inverse)
        # Ограничиваем влияние вычитания большого начала координат.
        magnitude = max(abs(c) for v in _vertices(pt) for c in v)
        ulp = math.ulp(max(magnitude, abs(frame.x0), abs(frame.y0)))
        floor = max(MIN_CLEARANCE_PT, 64 * ulp)
        gap, areas = _inspect(pt, "pt", 1, floor, reasons)
        for label, parts, scale in (("mm", mm, frame.k), ("inverse", back, 1.0)):
            other, values = _inspect(parts, label, scale, floor, reasons)
            if not math.isclose(gap, other, rel_tol=1e-5):
                reasons.append(f"{label}:gap_changed")
            if not all(
                math.isclose(a, b, rel_tol=1e-8) for a, b in zip(areas, values, strict=True)
            ):
                reasons.append(f"{label}:area_changed")
        error = max(math.dist(a, b) for a, b in zip(_vertices(pt), _vertices(back), strict=True))
        if error > min(1e-9, gap / 64):
            reasons.append("inverse:vertex")
        if reasons:
            return Transfer(source, None, tuple(reasons))
        expected = _encode(pt, mm, source.cut)
        # Каноническая сверка после чтения: включая порядок, замыкания,
        # принадлежность отверстий и каждую координату (не только площадь).
        decoded: object = json.loads(
            received if isinstance(received, str) else expected, object_pairs_hook=_unique
        )
        if json.dumps(decoded, allow_nan=False, separators=(",", ":")) != expected:
            return Transfer(source, None, ("wire_changed",))
        return Transfer(source, expected, ())
    except (ValueError, ArithmeticError, ShapelyError, RecursionError) as exc:
        return Transfer(source, None, (*reasons, str(exc) or type(exc).__name__))


def dependency_holds(left: Transfer, right: Transfer) -> tuple[str, ...]:
    """Запрет парной операции; не изменяет индивидуальные допуски просмотра."""
    frame = left.source.frame
    if frame is None or frame != right.source.frame:
        return ("different_frame",)
    if not left.payload or not right.payload or left.reasons or right.reasons:
        return ("unavailable",)
    try:
        shapes: list[tuple[BaseGeometry, BaseGeometry, BaseGeometry]] = []
        for item in (left, right):
            if transfer(item.source, received=item.payload).reasons:
                return ("unverified",)
            pt = item.source.geom
            mm = _map(_extract(pt), frame.forward)
            projected, back = (
                MultiPolygon([Polygon(p[0], p[1:]) for p in parts])
                for parts in (mm, _map(mm, frame.inverse))
            )
            shapes.append((pt, projected, back))
        pairs = list(zip(shapes[0], shapes[1], (1.0, frame.k, 1.0), strict=True))
        if len({a.relate(b) for a, b, _ in pairs}) != 1:
            return ("relation_changed",)
        for a, b, scale in pairs:
            gap = a.boundary.distance(b.boundary) / scale
            if not math.isfinite(gap) or 0 < gap <= MIN_CLEARANCE_PT:
                return ("boundary_gap",)
            # Даже одинаковый DE-9IM может означать нулевую площадь в одном
            # базисе и микропересечение в другом. Не запускать overlay для
            # выяснения намерения: частичное наложение требует разбора.
            if a.overlaps(b):
                return ("overlap_review",)
        return ()
    except (ValueError, ArithmeticError, ShapelyError):
        return ("relation_failed",)
