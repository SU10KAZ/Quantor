"""Сечение пробных призм, без подгонки контуров к разрезу.

passport.sections[].cut: grid, line_m=[[x,y],[x,y]] в общей сетке,
view_direction=[dx,dy] от наблюдателя, x_pt=[левый,правый] в видимом PDF.
Концы отрезка упорядочивает направление взгляда, не порядок ввода.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pymupdf
from monolith_site import geometry
from shapely import get_parts
from shapely.geometry import LineString, Point, box
from shapely.geometry.base import BaseGeometry
from site_contacts_check import Part, View
from site_elevation import Profile, Storey
from site_ortho import Render, compare, reverse_edges
from site_register import Register


@dataclass(frozen=True)
class Cut:
    line: LineString
    left: float
    right: float
    profile: Profile

    @classmethod
    def read(cls, raw: dict, page: pymupdf.Page, profile: Profile) -> Cut | None:
        try:
            (x, y), (a, b) = raw["line_m"]
            dx, dy = raw["view_direction"]
            left, right = raw["x_pt"]
        except (KeyError, ValueError, TypeError):
            return None
        if not all(
            type(v) in (float, int) and math.isfinite(v)
            for v in (x, y, a, b, dx, dy, left, right)
        ):
            return None
        length = math.hypot(a - x, b - y)
        norm = math.hypot(dx, dy)
        if (
            not 0 <= left < right <= page.rect.width
            or not length
            or not norm
            or abs((a - x) * dx + (b - y) * dy) > 1e-6 * length * norm
            or abs(right - left - length * 1000 * profile.slope) > 1
        ):
            return None
        line = LineString([(x, y), (a, b)])
        if (a - x) * dy - (b - y) * dx < 0:
            line = line.reverse()
        return cls(line, left, right, profile)

    def slice(self, parts: list[Part], bottom: int, top: int) -> list[BaseGeometry]:
        result: list[BaseGeometry] = []
        for part in parts:
            footprint = geometry([part])
            # Касание границы без входа внутрь не образует сечения.
            spans = self.line.intersection(footprint).difference(footprint.boundary)
            for span in get_parts(spans):
                if not isinstance(span, LineString) or not span.length:
                    continue
                u, v = sorted(
                    self.line.project(Point(p), normalized=True)
                    for p in (span.coords[0], span.coords[-1])
                )
                result.append(
                    box(
                        self.left + u * (self.right - self.left),
                        self.profile.y(top),
                        self.left + v * (self.right - self.left),
                        self.profile.y(bottom),
                    )
                )
        return result


def audit_cut(
    book: Register,
    grid: str,
    n: int,
    raw: dict,
    profiles: list[Profile],
    rows: list[Storey],
    views: dict[str, View],
) -> None:
    page = book.sheet(n)
    if len(profiles) != 1 or not (cut := Cut.read(raw, page, profiles[0])):
        book.checks["unregistered_cuts"] += 1
        return
    profile = cut.profile
    lo, hi = min(profile.anchors), max(profile.anchors)
    depth_at_lo = max(
        (r["thickness_mm"] or 0 for r in rows if r["top_mm"] == lo), default=0
    )
    scope = box(cut.left, profile.y(hi), cut.right, profile.y(lo - depth_at_lo))
    key = f"cut/{grid}:{n}"
    book.view(
        key,
        n,
        grid,
        sorted({r["top_mm"] for r in rows if lo <= r["top_mm"] <= hi}),
        scope.bounds,
    )
    data = book.views[key]["data"]
    data.update(
        section_mode="xy_z", cut=raw, origin=profile.origin, pt_per_mm=profile.slope
    )
    render = Render.read(page, scope.buffer(5).bounds)
    slabs: list[BaseGeometry] = []
    walls: list[BaseGeometry] = []
    for i, row in enumerate(rows):
        z, depth, end = row["top_mm"], row["thickness_mm"], row["vertical_top_mm"]
        if not lo <= z <= hi:
            continue
        if depth and depth > 0:
            slabs.extend(cut.slice(views[row["slab_view"]]["slabs_m"], z - depth, z))
        else:
            book.add(
                key,
                "section_scope",
                "Нет толщины для сечения",
                levels=[z],
                target=f"slab/{i}",
            )
        ref = row["vertical_view"]
        if ref and z < hi:
            upper = rows[i + 1] if i + 1 < len(rows) else None
            if (
                end is not None
                and z < end <= hi
                and depth
                and upper
                and upper["thickness_mm"]
                and end == upper["top_mm"] - upper["thickness_mm"]
            ):
                walls.extend(cut.slice(views[ref]["verticals_m"], z, end))
            else:
                book.add(
                    key,
                    "section_scope",
                    "Нет проверяемого интервала вертикали",
                    levels=[z],
                    target=f"wall/{i}",
                )
    for role, shapes in (("slab", slabs), ("vertical", walls)):
        for shape in shapes:
            book.layer(key, role, shape)
        # На разрезе не предполагаем заливку бетона.
        metrics, issues = compare(render, shapes, scope, 1 / profile.slope, True, None)
        data[role] = metrics
        for issue in issues:
            book.delta(key, issue, role)
    missing = reverse_edges(render, slabs + walls, scope)
    data["pdf_edge_regions"] = len(missing)
    for issue in missing:
        book.delta(key, issue, "pdf")
    book.checks["xy_z_sections"] += 1
