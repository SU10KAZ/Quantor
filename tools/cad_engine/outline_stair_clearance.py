"""Read-only preflight of one slab view. XY in original PDF pt, Z in project mm.

The caller authenticates the snapshot and supplies only independently verified
vertical intervals (never derived from a sign, h label or bounding rectangle).
Flights with varying Z must be split into constant-section pieces upstream.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from math import isfinite
from re import fullmatch
from typing import Literal

from shapely.geometry import Polygon
from shapely.strtree import STRtree

Kind = Literal["cut", "zone", "sign", "flight", "landing", "capital"]
Span = tuple[float, float]
MAX_ITEMS = 4096
MAX_CHECKS = 8192
MAX_FINDINGS = 2048


@dataclass(frozen=True)
class View:
    snapshot: str
    page: int
    roi: int
    building: str
    level_mm: float | None


@dataclass(frozen=True)
class SlabRef:
    """Expected identity from a trusted source, not from the submitted slab."""

    view: View
    key: str
    wkb_sha256: str


@dataclass(frozen=True)
class Slab:
    view: View
    key: str
    shape: Polygon


@dataclass(frozen=True)
class Part:
    view: View
    key: str
    kind: Kind
    shape: Polygon
    z_mm: Span | None = None


@dataclass(frozen=True)
class Finding:
    key: str
    code: str
    other: str = ""


@dataclass(frozen=True)
class Review:
    view: View
    owner: SlabRef
    kinds: tuple[tuple[str, Kind], ...]
    # Ring index is local to this exact slab polygon, not an opening ID.
    accounted: tuple[tuple[str, int], ...]
    findings: tuple[Finding, ...]
    review_only: Literal[True] = field(default=True, init=False)
    accepted: Literal[False] = field(default=False, init=False)


def _number(value: object) -> bool:
    if type(value) is not int and type(value) is not float:
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False


def _identifier(value: object) -> bool:
    return type(value) is str and 0 < len(value) <= 256 and value.strip() == value


def _digest(value: object) -> bool:
    return type(value) is str and fullmatch("[0-9a-f]{64}", value) is not None


def _view(view: View) -> None:
    if (
        type(view) is not View
        or not _digest(view.snapshot)
        or type(view.page) is not int
        or type(view.roi) is not int
        or not 1 <= view.page <= 2**31 - 1
        or not 1 <= view.roi <= 2**31 - 1
        or type(view.building) is not str
        or (view.building != "" and not _identifier(view.building))
        or (view.level_mm is not None and (not view.building or not _number(view.level_mm)))
    ):
        raise ValueError("invalid_view")


def _validate(shape: Polygon, span: Span | None, view: View) -> None:
    if (
        not isinstance(shape, Polygon)
        or shape.is_empty
        or not shape.is_valid
        or shape.has_z
        or not isfinite(shape.area)
        or shape.area <= 0
    ):
        raise ValueError("invalid_polygon")
    if span is not None and (
        view.level_mm is None
        or type(span) is not tuple
        or len(span) != 2
        or not all(_number(x) for x in span)
        or not span[0] < span[1]
    ):
        raise ValueError("unverified_span")


def _contact(a: Polygon, b: Polygon) -> str:
    if not a.intersects(b):
        return "outside"
    if a.touches(b):
        return "touch"
    return "inside" if b.covers(a) else "partial"


def _clash(a: Span | None, b: Span | None) -> str:
    if a is None or b is None:
        return "z_unknown"
    low, high = max(a[0], b[0]), min(a[1], b[1])
    if low == high:
        return "z_touch"
    return "solid_overlap" if low < high else "z_clear"


def inspect_slab(
    expected: SlabRef,
    source: Slab,
    parts: tuple[Part, ...],
    *,
    slab_z_mm: Span | None = None,
) -> Review:
    """Audit the net section, never subtract a ring or infer a stair opening.

    expected must come from an independently checked snapshot. WKB is bound
    exactly, including ring order; matching labels alone are insufficient.
    Unlocated views support local XY observations only. An opening record
    describes an existing inner ring; it is not another negative solid.
    """
    if type(expected) is not SlabRef or type(source) is not Slab:
        raise ValueError("invalid_owner")
    _view(expected.view)
    _view(source.view)
    view, slab = expected.view, source.shape
    if (
        not _identifier(expected.key)
        or not _identifier(source.key)
        or not _digest(expected.wkb_sha256)
        or source.view != view
        or source.key != expected.key
    ):
        raise ValueError("foreign_slab")
    if type(parts) is not tuple or len(parts) > MAX_ITEMS:
        raise ValueError("item_budget")
    if isinstance(slab, Polygon) and len(slab.interiors) > MAX_ITEMS:
        raise ValueError("item_budget")
    _validate(slab, slab_z_mm, view)
    if sha256(slab.wkb).hexdigest() != expected.wkb_sha256:
        raise ValueError("slab_geometry_mismatch")
    seen: set[str] = set()
    for p in parts:
        if type(p) is not Part:
            raise ValueError("invalid_part")
        _view(p.view)
        if p.view != view or not _identifier(p.key) or p.key == "slab" or p.key.startswith("ring:"):
            raise ValueError("foreign_part")
        if p.key in seen:
            raise ValueError("duplicate_key")
        seen.add(p.key)
        _validate(p.shape, p.z_mm, view)
        if type(p.kind) is not str or p.kind not in (
            "cut",
            "zone",
            "sign",
            "flight",
            "landing",
            "capital",
        ):
            raise ValueError("unknown_kind")
        if p.kind in ("cut", "zone", "sign") and p.z_mm is not None:
            raise ValueError("non_solid")

    findings: list[Finding] = []

    def emit(item: Finding) -> None:
        if len(findings) >= MAX_FINDINGS:
            raise ValueError("finding_budget")
        findings.append(item)

    rings = [Polygon(r) for r in slab.interiors]
    ring_index = STRtree(rings)
    bodies = [p for p in parts if p.kind not in ("cut", "sign")]
    body_index = STRtree([p.shape for p in bodies])
    # Query one envelope at a time: never materialize an N x N pair array.
    # Charge both directions and self hits before any exact pair predicates.
    remaining = MAX_CHECKS - len(bodies)

    def candidates(index: STRtree, shape: Polygon) -> list[int]:
        nonlocal remaining
        hits = index.query(shape)
        remaining -= len(hits)
        if remaining < 0:
            raise ValueError("check_budget")
        return sorted(int(i) for i in hits)

    near = {p.key: candidates(ring_index, p.shape) for p in parts}
    pairs = {p.key: candidates(body_index, p.shape) for p in bodies}
    claims: list[list[str]] = [[] for _ in rings]
    for p in parts:
        if p.kind != "cut":
            continue
        matches = [i for i in near[p.key] if rings[i].equals(p.shape)]
        if len(matches) != 1:
            emit(Finding(p.key, "unmatched_cut"))
        else:
            claims[matches[0]].append(p.key)

    accounted: list[tuple[str, int]] = []
    for i, keys in enumerate(claims):
        if not keys:
            emit(Finding(f"ring:{i}", "unlabelled_void"))
        elif len(keys) > 1:
            for k in keys:
                emit(Finding(k, "duplicate_cut", f"ring:{i}"))
        else:
            accounted.append((keys[0], i))

    positions = {p.key: i for i, p in enumerate(bodies)}
    for p in parts:
        if p.kind == "cut":
            continue
        # Include unlabelled rings: missing metadata must not hide a conflict.
        hits = 0
        for i in near[p.key]:
            relation = _contact(p.shape, rings[i])
            if relation != "outside":
                emit(Finding(p.key, f"void_{relation}", f"ring:{i}"))
            if relation in ("inside", "partial"):
                hits += 1
                if p.kind == "capital":
                    emit(Finding(p.key, "capital_over_void", f"ring:{i}"))
        if p.kind in ("zone", "flight") and hits != 1:
            emit(Finding(p.key, "multiple_voids" if hits else "no_void_overlap"))
        if p.kind == "sign":
            continue
        for j in pairs[p.key]:
            if j >= positions[p.key]:
                break
            prev = bodies[j]
            if (prev.kind == "zone") != (p.kind == "zone"):
                continue
            if p.shape.equals(prev.shape):
                if p.z_mm == prev.z_mm:
                    code = "duplicate_zone" if p.kind == "zone" else "duplicate_body"
                    emit(Finding(p.key, code, prev.key))
                elif p.z_mm is None or prev.z_mm is None:
                    emit(Finding(p.key, "same_xy_unknown_z", prev.key))
            if p.kind != "zone" and _contact(p.shape, prev.shape) in ("inside", "partial"):
                emit(Finding(p.key, _clash(p.z_mm, prev.z_mm), prev.key))
        if p.kind == "zone":
            continue
        relation = _contact(p.shape, slab)
        emit(Finding(p.key, f"slab_{relation}"))
        if relation in ("inside", "partial"):
            emit(Finding(p.key, _clash(p.z_mm, slab_z_mm), "slab"))
    return Review(
        view, expected, tuple((p.key, p.kind) for p in parts), tuple(accounted), tuple(findings)
    )
