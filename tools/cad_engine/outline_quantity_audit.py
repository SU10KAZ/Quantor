"""Offline prism balance. No acceptance or inferred levels. Coordinates in metres."""

from dataclasses import dataclass
from itertools import combinations
from math import fsum, isclose, isfinite

from shapely import MultiPolygon, Polygon, union_all
from shapely.errors import ShapelyError
from shapely.geometry.base import BaseGeometry

type Shape = Polygon | MultiPolygon
type Key = tuple[str, int, str]


def valid(shape: BaseGeometry) -> bool:
    return (
        not shape.is_empty
        and shape.is_valid
        and not shape.has_z
        and isfinite(shape.area)
        and shape.area > 0
    )


def finite(value: object) -> bool:
    if type(value) is int:
        return value.bit_length() <= 1023
    return type(value) is float and isfinite(value)


def positive(value: float | None) -> bool:
    return value is not None and finite(value) and value > 0


def interval(z: object) -> bool:
    return type(z) is tuple and len(z) == 2 and all(map(finite, z)) and positive(z[1] - z[0])


def same_shape(left: Shape, right: Shape) -> bool:
    """Exact XY in a shared frame. Normalize rings and component order, no overlay."""

    def canonical(g: Shape) -> MultiPolygon:
        return MultiPolygon([g]) if isinstance(g, Polygon) else g

    return (
        isinstance(left, (Polygon, MultiPolygon))
        and isinstance(right, (Polygon, MultiPolygon))
        and valid(left)
        and valid(right)
        and canonical(left).normalize().equals_exact(canonical(right).normalize(), 0)
    )


@dataclass(frozen=True)
class Balance:
    gross: float
    cuts: float
    additions: float
    net: float


def combine(rows: list[Balance]) -> Balance:
    if not rows:
        raise ValueError("empty_scope")
    return Balance(
        fsum(r.gross for r in rows),
        fsum(r.cuts for r in rows),
        fsum(r.additions for r in rows),
        fsum(r.net for r in rows),
    )


@dataclass(frozen=True)
class Part:
    ref: str
    kind: str
    footprint: Shape
    # Absolute local thickness (not an increment).
    thickness: float | None = None


@dataclass(frozen=True)
class Body:
    key: Key
    source: str
    publication: str
    discipline: str
    kind: str
    gross: Shape | None
    parts: tuple[Part, ...] | None
    z: tuple[float, float] | None
    scale_checked: bool


@dataclass(frozen=True)
class ExpectedPart:
    ref: str
    kind: str
    footprint: Shape
    thickness: float | None
    signed_m3: float


@dataclass(frozen=True)
class Expected:
    """External inventory, one entry per physical instance, including repeats."""

    source: str
    kind: str
    parts: tuple[ExpectedPart, ...]
    interval: tuple[float, float] | None
    gross: Shape
    gross_m3: float


@dataclass(frozen=True)
class Check:
    bodies: dict[Key, Balance]
    floors: dict[tuple[str, int], Balance]
    building: Balance | None
    reason: str | None


type Prism = tuple[BaseGeometry, float, float]


def measure(body: Body, expected: Expected) -> tuple[Balance, list[Prism]]:
    gross = body.gross
    if (
        not isinstance(gross, (Polygon, MultiPolygon))
        or not valid(gross)
        or any(len(p.interiors) for p in ([gross] if isinstance(gross, Polygon) else gross.geoms))
    ):
        raise ValueError("missing_or_non_gross_boundary")
    if body.scale_checked is not True:
        raise ValueError("scale")
    if body.z is None or expected.interval is None:
        raise ValueError("unknown_z")
    if not interval(body.z) or not interval(expected.interval):
        raise ValueError("interval")
    if body.z != expected.interval:
        raise ValueError("wrong_instance_z")
    low, high = body.z
    height = high - low
    if (
        not same_shape(gross, expected.gross)
        or not positive(expected.gross_m3)
        or not isclose(gross.area * height, expected.gross_m3, rel_tol=1e-10)
    ):
        raise ValueError("gross_reference")
    if not body.source or body.source != expected.source or body.kind != expected.kind:
        raise ValueError("source")
    if body.kind not in {"slab", "vertical"} or not isinstance(body.parts, tuple):
        raise ValueError("composition")
    if (
        not isinstance(expected.parts, tuple)
        or len(body.parts) > 64
        or len(expected.parts) != len(body.parts)
    ):
        raise ValueError("inventory")
    parts = sorted(body.parts, key=lambda p: p.ref)
    refs = {p.ref: p for p in expected.parts}
    if (
        len({p.ref for p in parts}) != len(parts)
        or len(refs) != len(expected.parts)
        or {p.ref for p in parts} != refs.keys()
    ):
        raise ValueError("inventory")
    cuts: list[Shape] = []
    extras: list[Prism] = []
    for p in parts:
        xy = p.footprint
        spec = refs[p.ref]
        if p.thickness is not None and not positive(p.thickness):
            raise ValueError("unknown_part_or_depth")
        if (
            not p.ref
            or p.kind != spec.kind
            or not same_shape(xy, spec.footprint)
            or (spec.thickness is not None and not positive(spec.thickness))
            or spec.thickness != p.thickness
        ):
            raise ValueError("part_reference")
        if not gross.covers(xy):
            raise ValueError("outside")
        if p.kind in {"hole", "notch"} and p.thickness is None:
            edge = gross.boundary.intersection(xy.boundary)
            if (p.kind == "hole" and not edge.is_empty) or (p.kind == "notch" and edge.length <= 0):
                raise ValueError("cut_boundary")
            cuts.append(xy)
            contribution = -xy.area * height
        elif (
            body.kind == "slab"
            and p.kind == "thickening"
            and p.thickness is not None
            and positive(p.thickness)
            and p.thickness > height
        ):
            bottom = high - p.thickness
            if not interval((bottom, low)):
                raise ValueError("interval")
            extras.append((xy, bottom, low))
            contribution = xy.area * (low - bottom)
        else:
            raise ValueError("unknown_part_or_depth")
        if not finite(spec.signed_m3) or not isclose(contribution, spec.signed_m3, rel_tol=1e-10):
            raise ValueError("part_contribution")
    if any(a.footprint.relate_pattern(b.footprint, "2********") for a, b in combinations(parts, 2)):
        raise ValueError("overlapping_parts")
    net = gross.difference(union_all(cuts)) if cuts else gross
    if not valid(net):
        raise ValueError("empty_material")
    prisms = [(net, low, high), *extras]
    result = Balance(
        gross.area * height,
        fsum(p.area for p in cuts) * height,
        fsum(x.area * (b - a) for x, a, b in extras),
        fsum(x.area * (b - a) for x, a, b in prisms),
    )
    if not positive(result.net) or not isclose(
        result.gross - result.cuts + result.additions, result.net, rel_tol=1e-10
    ):
        raise ValueError("imbalance")
    return result, prisms


def _valid_key(key: object) -> bool:
    return (
        type(key) is tuple
        and len(key) == 3
        and type(key[0]) is str
        and bool(key[0].strip())
        and type(key[1]) is int
        and type(key[2]) is str
        and bool(key[2].strip())
    )


def reconcile(rows: list[Body], inventory: dict[Key, Expected], publication: str) -> Check:
    """All-or-nothing control of one registered KR publication, not a product quantity."""
    try:
        if len(rows) > 128 or sum(1 + len(r.parts or ()) for r in rows) > 128:
            raise ValueError("scope_budget")
        if not publication or any(
            r.publication != publication or r.discipline != "KR" for r in rows
        ):
            raise ValueError("mixed_sources")
        # Validate both sources before hashing: True, 1 and 1.0 compare equal.
        if not all(_valid_key(k) for k in inventory) or not all(_valid_key(r.key) for r in rows):
            raise ValueError("scope")
        keys = {r.key for r in rows}
        if not keys or len(keys) != len(rows) or keys != inventory.keys():
            raise ValueError("missing_or_duplicate_instance")
        if len({k[0] for k in keys}) != 1:
            raise ValueError("scope")
        bodies: dict[Key, Balance] = {}
        solids: list[Prism] = []
        for r in sorted(rows, key=lambda x: x.key):
            bodies[r.key], prisms = measure(r, inventory[r.key])
            for xy, a, b in prisms:
                for other, c, d in solids:
                    if min(b, d) > max(a, c) and xy.relate_pattern(other, "2********"):
                        raise ValueError("physical_collision")
                solids.append((xy, a, b))
        floors = {
            f: combine([v for k, v in bodies.items() if k[:2] == f])
            for f in sorted({k[:2] for k in keys})
        }
        return Check(bodies, floors, combine(list(floors.values())), None)
    except ValueError as exc:
        return Check({}, {}, None, str(exc))
    except (TypeError, AttributeError, IndexError, ArithmeticError, ShapelyError):
        return Check({}, {}, None, "malformed_input")
