"""Автономный аудит штатного preview; не импортировать в процессе API."""

import math
from dataclasses import dataclass
from itertools import pairwise

from app.contracts.cad_monolith import MonolithPageFile
from app.contracts.cad_slab_preview import CadSlabPreviewRead
from app.services import cad_mask_site as site
from app.services import cad_site_auto, cad_site_axes
from outline_precision import (
    MIN_CLEARANCE_PT,
    Frame,
    Source,
    Transfer,
    _extract,
    _number,
    dependency_holds,
    transfer,
)
from shapely import MultiPolygon, Polygon, coverage_is_valid
from shapely.errors import ShapelyError
from shapely.geometry.base import BaseGeometry

type XY = tuple[float, float]
type Part = list[list[XY]]


@dataclass(frozen=True)
class Checked:
    view: str
    element: str
    result: Transfer
    delta_m2: float
    boundary_mm: float
    preview_m: BaseGeometry
    preview_wkb: bytes


def _pair(value: object) -> bool:
    return isinstance(value, (tuple, list)) and len(value) == 2 and all(map(_number, value))


def _frame(projection: site.Projection, rotation: int) -> Frame:
    """Та же аффинная карта, что _view, в соглашении Frame №09."""
    if type(rotation) is not int or rotation not in (0, 90):
        raise ValueError("orientation")
    if not _pair(projection.size_pt) or min(projection.size_pt) <= 0:
        raise ValueError("size")
    k = projection.mm_per_pt
    if not _number(k) or not 0 < k <= 100000 or not _pair(projection.offset_mm):
        raise ValueError("scale_or_offset")
    dx, dy = projection.offset_mm
    x0 = projection.size_pt[0] + dx / k if rotation == 90 else -dx / k
    y0 = dy / k
    if not math.isfinite(x0) or not math.isfinite(y0):
        raise ValueError("scale_or_offset")
    if rotation == 90:
        return Frame(x0, y0, k, 90, -1, -1)
    return Frame(x0, y0, k)


def _geometry(parts: list[Part]) -> BaseGeometry:
    if not isinstance(parts, list) or not parts:
        raise ValueError("composition")
    if any(
        not isinstance(part, list)
        or not part
        or any(
            not isinstance(r, list) or len(r) < 4 or not all(map(_pair, r)) or r[0] != r[-1]
            for r in part
        )
        for part in parts
    ):
        raise ValueError("composition")
    polys = [Polygon(p[0], p[1:]) for p in parts]
    return polys[0] if len(polys) == 1 else MultiPolygon(polys)


def _check(view: str, element: str, frame: Frame, pt: list[Part], metres: list[Part]) -> Checked:
    source = Source(_geometry(pt), frame)
    sent = transfer(source)
    accepted = transfer(source, received=sent.payload)
    if not accepted.payload:
        raise ValueError(f"{element}: {sent.reasons or accepted.reasons}")
    actual = _geometry(metres)
    if not actual.is_valid or actual.area <= 0:
        raise ValueError("preview_geometry")
    delta = abs(source.geom.area * (frame.k / 1000) ** 2 - actual.area)
    error = max(
        math.dist(frame.forward(*point), (x * 1000, y * 1000))
        for src, dst in zip(pt, metres, strict=True)
        for a, b in zip(src, dst, strict=True)
        for point, (x, y) in zip(a, b, strict=True)
    )
    if not delta <= 1e-8 * actual.area or not error <= 1e-7:
        raise ValueError("preview_changed")
    return Checked(view, element, accepted, delta, error, actual, actual.wkb)


def _matches(item: Checked) -> bool:
    source = item.result.source
    actual = item.preview_m
    frame = source.frame
    if (
        frame is None
        or not isinstance(actual, (Polygon, MultiPolygon))
        or actual.wkb != item.preview_wkb
        or not actual.is_valid
        or not math.isclose(actual.area, source.geom.area * (frame.k / 1000) ** 2, rel_tol=1e-8)
    ):
        return False
    return all(
        math.dist(frame.forward(*point), (x * 1000, y * 1000)) <= 1e-7
        for a, b in zip(_extract(source.geom), _extract(actual), strict=True)
        for r, s in zip(a, b, strict=True)
        for point, (x, y) in zip(r, s, strict=True)
    )


def contact_holds(plate: Checked, foot: Checked) -> tuple[str, ...]:
    """Парная операция внутри вида. Не считать разные кадры одной сеткой."""
    if plate.view != foot.view:
        return ("different_view",)
    reasons = dependency_holds(plate.result, foot.result)
    frame = plate.result.source.frame
    if frame is None:
        return ("frame",)
    if reasons and reasons[0] in ("different_frame", "unavailable", "unverified"):
        return reasons
    # _view вычисляет сдвиг после умножения. Эквивалентные формулы НЕ
    # побитово одинаковы: сверяем и действительно отданные сервером метры.
    try:
        if not _matches(plate) or not _matches(foot):
            return ("preview_changed", *reasons)
        left, right = plate.preview_m, foot.preview_m
        expected = plate.result.source.geom.relate(foot.result.source.geom)
        if left.relate(right) != expected:
            return ("preview_relation_changed", *reasons)
        gap = left.boundary.distance(right.boundary) * 1000 / frame.k
        if not math.isfinite(gap) or 0 < gap <= MIN_CLEARANCE_PT:
            return ("preview_gap", *reasons)
    except (ValueError, ArithmeticError, ShapelyError):
        return ("preview_relation_failed",)
    return reasons


def checked_views(
    preview: CadSlabPreviewRead,
    pages: dict[int, MonolithPageFile],
    frames: dict[str, site.Projection],
    draft: cad_site_auto.Draft,
) -> tuple[list[Checked], dict[str, str]]:
    """Только после project_floors и build для одного проверенного снимка."""
    passport = draft.passport
    if (
        preview.revision_id != passport.pdf_revision
        or preview.inputs_sha256 != passport.masks_sha256
        or preview.snapshot_sha256 != preview.inputs_sha256
    ):
        raise ValueError("identity")
    checked: list[Checked] = []
    holds: dict[str, str] = {}
    for grid in sorted({r.grid for r in preview.floors}):
        rows = [r for r in preview.floors if r.grid == grid]
        scene = draft.scenes.get(grid)
        info = passport.grids.get(grid)
        keys = list(dict.fromkeys(r.view for r in rows))
        if (
            not scene
            or not info
            or scene.reference != keys[0]
            or scene.masks_sha256 != preview.inputs_sha256
            or len(scene.levels) != len(rows)
        ):
            holds.update(dict.fromkeys(keys, "reference"))
            continue
        for row, level in zip(rows, scene.levels, strict=True):
            if (
                level.slab_view != row.view
                or level.grid != grid
                or level.top_mm != row.top_mm
                or level.thickness_mm != row.thickness_mm
                or level.vertical_top_mm != row.vertical_top_mm
                or info.built.get(row.floor) != row.view
            ):
                holds[row.view] = "level"
        reference = None
        observed: dict[str, site._Axes] = {}
        offsets: dict[str, XY] = {}
        for key in keys:
            if key in holds:
                continue
            try:
                n, roi = map(int, key.split("."))
                page = pages[n]
                if (
                    page.page != n
                    or draft.view_sources.get(key) != cad_site_auto.page_digest(page)
                    or n in draft.excluded
                    or key in preview.excluded
                    or key not in scene.views
                    or scene.revision_id != preview.revision_id
                    or passport.plans[n].issues
                ):
                    raise ValueError("view_source")
                if reference is None and key != scene.reference:
                    raise ValueError("missing_reference")
                local = site.projection_page(page)
                diag = local.diagnostics
                (region,) = diag.region_candidates
                if (
                    region.roi != roi
                    or list(region.building_axes) != [grid]
                    or region.axes != region.building_axes[grid]
                    or page.axes != region.axes
                    or not page.scale
                    or page.scale != diag.view_scales.get(f"{roi}.{grid}")
                ):
                    raise ValueError("axes_or_scale")
                computed: dict[str, site.Projection] = {}
                geometry, axes, verticals = site._view(
                    page, key, reference, computed, frames[key].section
                )
                if (
                    computed[key] != frames[key]
                    or geometry != scene.views[key]
                    or geometry.slabs_m != preview.shapes_m[key]
                    or verticals != preview.verticals_m[key]
                    or not cad_site_axes.candidate_anchor(grid, axes, reference or axes)
                ):
                    raise ValueError("projection")
                frame = _frame(frames[key], diag.rotation)
                elements = [e for e in page.elements if e.details.get("view") == key]
                (slab,) = (e for e in elements if e.element_class == "slab")
                targets = {v.id: v.polygons_m for v in verticals}
                targets[slab.id] = geometry.slabs_m
                if len(targets) != 1 + len(verticals) or len({e.id for e in elements}) != len(
                    elements
                ):
                    raise ValueError("duplicate")
                batch = [
                    _check(
                        key,
                        e.id,
                        frame,
                        [[[(x, y) for x, y in r] for r in part] for part in e.polygons_pt],
                        targets[e.id],
                    )
                    for e in elements
                    if e.id in targets
                ]
                if len(batch) != len(targets):
                    raise ValueError("composition")
                reference = reference or axes
                observed[key] = axes
                offsets[key] = frames[key].offset_mm
                checked.extend(batch)
            except (ValueError, KeyError, ShapelyError) as exc:
                holds[key] = str(exc)
        if not offsets:
            continue
        network = cad_site_axes.audit(grid, observed, offsets)
        for key in offsets:
            if not network.allows(scene.reference, key):
                holds[key] = "network"
        for lo, hi in pairwise(rows):
            if lo.vertical_top_mm is not None and (
                hi.floor != lo.floor + 1
                or lo.vertical_top_mm != hi.top_mm - hi.thickness_mm
                or not network.allows(lo.view, hi.view)
                or hi.view in holds
                or lo.contact_hold
            ):
                holds.setdefault(lo.view, "link")
        if rows[-1].vertical_top_mm is not None:
            holds[rows[-1].view] = "missing_neighbor"
    return [c for c in checked if c.view not in holds], holds


def check_cap(
    expected: Polygon, triangles: list[tuple[XY, XY, XY]], *, upper: bool = True
) -> tuple[float, float]:
    """Верхняя грань из реального Float32-буфера, координаты в метрах."""
    from shapely.ops import unary_union

    faces = [Polygon(t) for t in triangles]
    if (
        not expected.is_valid
        or expected.is_empty
        or not faces
        or any(len(t) != 3 for t in triangles)
        or any(not f.is_valid or f.area <= 0 for f in faces)
    ):
        raise ValueError("triangle")
    if any(f.exterior.is_ccw != upper for f in faces):
        raise ValueError("winding")
    if not coverage_is_valid(faces):
        raise ValueError("coverage")
    skin = unary_union(faces)
    if (
        not isinstance(skin, Polygon)
        or not skin.is_valid
        or len(skin.interiors) != len(expected.interiors)
    ):
        raise ValueError("cap_topology")
    if abs(math.fsum(f.area for f in faces) - skin.area) > 1e-10 * skin.area:
        raise ValueError("overlap")
    delta = expected.symmetric_difference(skin).area
    error = expected.boundary.hausdorff_distance(skin.boundary) * 1000
    if not delta <= expected.area * 1e-5 or not error <= 0.01:
        raise ValueError("cap_changed")
    return delta, error
