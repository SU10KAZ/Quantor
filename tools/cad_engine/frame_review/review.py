"""Привязка вариантов к неизменяемому срезу листа и к одной открытой рамке."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cached_property
from typing import TYPE_CHECKING, cast
from uuid import UUID

import pymupdf as pdf
from shapely import LineString, Polygon, box
from shapely.errors import GEOSException

from monolith_axis_spans import axis_spans
from monolith_raster_stairs import tile_stairs

from . import edges, holes
from .pixels import Bounds, Hold, Tile, placements

if TYPE_CHECKING:
    from monolith_view_masks import Grid

type Record = dict[str, object]
type Rings = list[list[list[float]]]
MAX_BYTES = 1024 * 1024


def records(value: object) -> list[Record]:
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise ValueError("records")
    return value


def numbers(value: object, size: int) -> list[float]:
    if (
        not isinstance(value, list)
        or len(value) != size
        or not all(type(v) in (float, int) and math.isfinite(v) and v >= 0 for v in value)
    ):
        raise ValueError("coordinate")
    return value


def window(page: pdf.Page, value: object) -> Bounds:
    x, y, u, v = numbers(value, 4)
    if not (x < u <= 1 and y < v <= 1):
        raise ValueError("bounds")
    w, h = page.rect.width, page.rect.height
    rect = pdf.Rect(x * w, y * h, u * w, v * h) * page.derotation_matrix
    if rect.is_empty:
        raise ValueError("empty")
    return rect.x0, rect.y0, rect.x1, rect.y1


def windows(page: pdf.Page, values: object) -> list[Polygon]:
    if not isinstance(values, list) or len(values) > 1024:
        raise ValueError("windows")
    return [box(*window(page, v)) for v in values]


@dataclass(frozen=True)
class Mask:
    uid: str
    kind: str
    shape: Polygon
    original: Rings
    multipart: bool
    details: Record

    def check(self, number: int, roi: int) -> None:
        if self.multipart:
            raise Hold("multipart")
        if len(self.original) > 64 or sum(map(len, self.original)) > 2049:
            raise Hold("complexity")
        if (
            type(self.details.get("roi")) is not int
            or self.details.get("roi") != roi
            or self.details.get("view") != f"{number}.{roi}"
        ):
            raise Hold("view")


def masks(page: pdf.Page, elements: list[Record]) -> list[Mask]:
    result = []
    seen = set()
    extent = box(*(page.rect * page.derotation_matrix))
    for el in elements:
        uid, kind = el["id"], el["element_class"]
        if not isinstance(uid, str) or not 1 <= len(uid) <= 256 or uid in seen:
            raise Hold("duplicate_mask")
        seen.add(uid)
        if not isinstance(kind, str) or kind not in {
            "slab",
            "foundation",
            "slab_hole",
            "stair_review",
            "shaft_review",
        }:
            continue
        parts, details = el["polygons_pt"], el.get("details", {})
        if not isinstance(parts, list) or not parts or not isinstance(details, dict):
            raise Hold("invalid_mask")
        for rings in parts:
            if not isinstance(rings, list) or not rings:
                raise Hold("invalid_mask")
            for ring in rings:
                if (
                    not isinstance(ring, list)
                    or len(ring) < 4
                    or ring[0] != ring[-1]
                    or not all(numbers(p, 2) for p in ring)
                ):
                    raise Hold("invalid_mask")
            shape = Polygon(rings[0], rings[1:])
            if not shape.is_valid or shape.is_empty or not extent.covers(shape):
                raise Hold("invalid_mask")
            result.append(Mask(uid, kind, shape, rings, len(parts) != 1, details))
    return result


@dataclass
class View:
    page: pdf.Page
    roi: int
    area: Polygon
    excluded: list[Polygon]
    grids: list[Record]

    @cached_property
    def zones(self) -> list[Polygon] | None:
        try:
            rows = tile_stairs(
                self.page.parent,
                self.page,
                self.area.bounds,
                self.roi,
                tuple(z.bounds for z in self.excluded),
            )
        except (ArithmeticError, RuntimeError, ValueError):
            return None
        return [box(*cast(Bounds, row["bounds_pt"])) for row in rows]

    @cached_property
    def axes(self) -> list[LineString]:
        grids = {
            str(g["building"]): g["axes"]
            for g in self.grids
            if g.get("roi") == self.roi and g.get("axes")
        }
        spans = axis_spans(
            self.page,
            self.roi,
            self.area.bounds,
            cast("dict[str, Grid]", grids),
            tuple(z.bounds for z in self.excluded),
        )
        w, h = self.page.rect.br
        return [
            LineString(
                [
                    pdf.Point(x * w, y * h) * self.page.derotation_matrix
                    for x, y in (cast(tuple[float, float], s[key]) for key in ("start", "end"))
                ]
            )
            for s in spans
            if s["paired"]
        ]


def resolve(
    area: Polygon, context: list[Mask], sheet: str, roi: int, number: int
) -> tuple[Mask, Mask | None, int]:
    near = [e for e in context if Polygon(e.shape.exterior).intersects(area)]
    if any(e.kind in {"stair_review", "shaft_review"} for e in near):
        raise Hold("excluded")
    owners = [e for e in near if e.kind in {"foundation", "slab"}]
    cuts = [e for e in near if e.kind == "slab_hole"]
    if len(owners) != 1 or len(cuts) > 1:
        raise Hold("ambiguous_frame")
    owner = owners[0]
    owner.check(number, roi)
    if owner.kind != ("foundation" if sheet == "foundation" else "slab"):
        raise Hold("view")
    touching = [
        i for i, ring in enumerate(owner.shape.interiors, 1) if Polygon(ring).intersects(area)
    ]
    if not touching and not cuts and owner.shape.exterior.intersects(area):
        return owner, None, 0
    if len(cuts) != 1 or owner.kind != "slab":
        raise Hold("ambiguous_frame")
    cut = cuts[0]
    cut.check(number, roi)
    if any(owner.details.get(k) != cut.details.get(k) for k in ("view", "roi")):
        raise Hold("view")
    if not Polygon(owner.shape.exterior).contains_properly(area) or not area.contains_properly(
        cut.shape
    ):
        raise Hold("boundary")
    if len(touching) != 1 or cut.shape.interiors:
        raise Hold("ring")
    ring = touching[0]
    if not Polygon(owner.original[ring]).equals_exact(cut.shape, 0, normalize=True):
        raise Hold("ring")
    return cut, owner, ring


def check_scope(
    page: pdf.Page, bounds: object, original: Rings, variant: Rings, *, edge: bool
) -> None:
    """Границы сверяем в координатах замечания до округления в MuPDF."""
    old, new = original[0], variant[0]
    margin = 0.0
    if edge:
        start = 0
        i, j = len(old), len(new)
        while start < min(i, j) and old[start] == new[start]:
            start += 1
        while i > start and j > start and old[i - 1] == new[j - 1]:
            i -= 1
            j -= 1
        if not start or i == len(old) or j - start < 3:
            raise Hold("scope")
        old, new = old[start:i], new[start:j]
        margin = 1e-7
    matrix = page.rotation_matrix
    w, h = page.rect.br
    left, top, right, bottom = numbers(bounds, 4)
    for x, y in [*old, *new]:
        u = (matrix.a * x + matrix.c * y + matrix.e) / w
        v = (matrix.b * x + matrix.d * y + matrix.f) / h
        if not (left - margin < u < right + margin and top - margin < v < bottom + margin):
            raise Hold("scope")


def proposal(
    common: Record,
    index: int,
    frame: Record,
    target: Mask,
    owner: Mask | None,
    ring: int,
    view: View,
    area: Polygon,
    tiles: list[Tile],
) -> Record:
    if view.zones is None:
        raise Hold("stairs_unverified")
    blocked = [*view.excluded, *view.zones]
    if any(area.intersects(z) for z in blocked):
        raise Hold("excluded")
    item = dict(
        common,
        index=index,
        frame=frame["bbox_norm"],
        maskId=target.uid,
        kind=target.kind,
        original=target.original,
    )
    if owner is None:
        variant = edges.variant(
            page=view.page,
            images=tiles,
            original=target.shape,
            frame=area,
            blocked=blocked,
            axes=lambda: view.axes,
        )
        item.update(
            schema="review.geometry.v1", source="Проба по наружной грани штриха · только для сверки"
        )
    else:
        trial, risks = holes.propose(view.page, tiles, target.shape, area, blocked)
        rings = owner.original.copy()
        rings[ring] = [list(p) for p in trial.exterior.coords]
        changed = Polygon(rings[0], rings[1:])
        if (
            not changed.is_valid
            or abs(changed.area - owner.shape.area + trial.area - target.shape.area) > 1e-6
        ):
            raise Hold("topology")
        variant = [rings[ring]]
        item.update(
            schema="review.hole.v1",
            source="Проба по внутренней грани тёмного штриха",
            owner={"id": owner.uid, "ring": ring, "original": owner.original},
            comment=frame["comment"],
            risks=risks,
        )
    if sum(map(len, variant)) > 2049 or variant == target.original:
        raise Hold("variant")
    check_scope(view.page, frame["bbox_norm"], target.original, variant, edge=owner is None)
    item["variant"] = variant
    return item


def encode(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def pack(count: int, proposals: dict[int, Record], reasons: dict[int, str]) -> bytes:
    entries = []
    remaining = MAX_BYTES - 128 * (count + 1)
    for i, item in sorted(proposals.items()):
        entry = {"proposal": item, "review_only": True, "accepted": False}
        length = len(encode(entry)) + 1
        if length > remaining:
            reasons[i] = "report_budget"
            continue
        remaining -= length
        entries.append(entry)
    holds = [{"index": i, "reason": code} for i, code in sorted(reasons.items())]
    result = encode({"entries": entries, "holds": holds})
    if len(result) > MAX_BYTES or len(entries) + len(holds) != count:
        raise ValueError("report")
    return result


def report(doc: pdf.Document, data: Record) -> bytes:
    row = data["page"]
    frames = records(data["frames"])
    if not isinstance(row, dict) or not 1 <= len(frames) <= 64:
        raise ValueError("input")
    number = row["page_index"]
    if type(number) is not int or not 1 <= number <= len(doc):
        raise ValueError("page")
    page = doc[number - 1]
    if (
        type(row["rotation"]) is not int
        or page.rotation != row["rotation"]
        or list(page.rect.br) != numbers(row["page_size_pt"], 2)
        or not re.fullmatch("[a-f0-9]{64}", str(data["pdf"]))
        or datetime.fromisoformat(row["updated_at"]).utcoffset() != timedelta()
    ):
        raise ValueError("identity")
    for value in (data["job"], row["revision_id"]):
        if str(UUID(str(value))) != value:
            raise ValueError("uuid")
    common: Record = {
        "check": "geometry-verified",
        "pdf": data["pdf"],
        "publication": data["job"],
        "revision": row["revision_id"],
        "page": number,
        "updatedAt": row["updated_at"],
        "rotation": page.rotation,
        "size": row["page_size_pt"],
    }
    norm = row.get("plan_regions_norm", [])
    regions = windows(page, norm)
    blocked = windows(page, data["exclude"])
    grids = records(row.get("region_grids", []))
    views = [View(page, i, r, blocked, grids) for i, r in enumerate(regions, 1)]
    areas = [box(*window(page, f["bbox_norm"])) for f in frames]
    duplicates = Counter(area.bounds for area in areas)
    sheet = row["sheet_kind"]
    try:
        if (
            sheet not in ("foundation", "horizontal")
            or data["mode"] != "revit_raster_tiles"
            or row["mask_status"] not in ("ready", "needs_review")
        ):
            raise Hold("unsupported")
        context = masks(page, records(row["elements"]))
        tiles = placements(page)
    except Hold as exc:
        return pack(len(frames), {}, dict.fromkeys(range(len(frames)), str(exc)))
    reasons: dict[int, str] = {}
    proposals: dict[int, Record] = {}
    cuts: dict[str, list[int]] = {}
    for i, (frame, area) in enumerate(zip(frames, areas, strict=True)):
        try:
            if frame["resolved"] is not False or frame["snapshot_id"] != data["job"]:
                raise Hold("stale")
            if frame["edge_ids"] != []:
                raise Hold("edge_ids")
            comment = frame["comment"]
            if not isinstance(comment, str) or not 1 <= len(comment) <= 1000:
                raise Hold("comment")
            if duplicates[area.bounds] > 1:
                raise Hold("duplicate_frame")
            matches = [v for v in views if v.area.intersects(area)]
            if len(matches) != 1 or not matches[0].area.contains_properly(area):
                raise Hold("view")
            view = matches[0]
            target, owner, ring = resolve(area, context, sheet, view.roi, number)
            if owner:
                cuts.setdefault(target.uid, []).append(i)
            proposals[i] = proposal(common, i, frame, target, owner, ring, view, area, tiles)
        except Hold as exc:
            reasons[i] = str(exc)
        except (ArithmeticError, GEOSException, ValueError, RuntimeError):
            reasons[i] = "unverified"
    for group in cuts.values():
        if len(group) > 1:
            for i in group:
                if i in proposals:
                    del proposals[i]
                    reasons[i] = "duplicate_hole"
    return pack(len(frames), proposals, reasons)
