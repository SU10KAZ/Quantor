"""Кандидаты плит совмещённого плана без маски slab. Геометрия в исходных PDF pt."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise
from math import dist, isfinite

import pymupdf
from cad_monolith import label_anchors, opening_signs, page_cache
from cad_monolith.break_lines import break_lines
from cad_monolith.contour_plates import stroke_lines
from shapely import (
    LineString,
    Point,
    Polygon,
    STRtree,
    box,
    get_parts,
    polygonize,
    union_all,
)
from shapely.geometry.base import BaseGeometry

# Допуски печати и толщины перьев на бумаге, pt. Тонкие линии размеров и
# штриховки не замыкают контур. Светлая подложка рассматривается отдельно.
_GRID = 0.05
_JOIN = 0.25
_MEDIUM = 0.45
_HEAVY = 0.7
_MIN_EDGE = 3.8

type XY = tuple[float, float]


@dataclass(frozen=True)
class Mark:
    top: int
    mm: int
    anchor: Point

    def record(self) -> dict:
        return {
            "top": self.top,
            "mm": self.mm,
            "anchor_pt": list(self.anchor.coords[0]),
        }


def _tips(lines: list[LineString]) -> dict[XY, XY]:
    """Свободный конец и направление к нему после разбиения на пересечениях."""
    adjacent: dict[XY, list[XY]] = defaultdict(list)
    for part in get_parts(union_all(lines, grid_size=_GRID)):
        a, b = part.coords[0], part.coords[-1]
        adjacent[a].append(b)
        adjacent[b].append(a)
    return {q: ns[0] for q, ns in adjacent.items() if len(ns) == 1}


def _along(a: XY, b: XY, c: XY) -> bool:
    """Продолжение отрезка ab в сторону c."""
    x, y = b[0] - a[0], b[1] - a[1]
    u, v = c[0] - b[0], c[1] - b[1]
    return x * u + y * v > 0 and abs(x * v - y * u) <= _JOIN * dist(a, b)


def _beam_sides(link: LineString, sides: STRtree) -> bool:
    a, b = link.coords

    # В торец каждого обрыва должна приходить своя поперечная грань.
    def directions(q: XY) -> set[bool]:
        found = set()
        for i in sides.query(Point(q), predicate="dwithin", distance=_JOIN):
            line = sides.geometries[i]
            start, end = sorted(line.coords, key=lambda p: dist(q, p))
            dx, dy = end[0] - start[0], end[1] - start[1]
            dot = (b[0] - a[0]) * dx + (b[1] - a[1]) * dy
            if dist(start, q) <= _JOIN and abs(dot) <= link.length * _JOIN:
                found.add((b[0] - a[0]) * dy > (b[1] - a[1]) * dx)
        return found

    return bool(directions(a) & directions(b))


def _dashed(link: LineString, sides: STRtree) -> bool:
    """Два конца соединены регулярным пунктиром с совпадающими крайними штрихами."""
    spans = []
    for i in sides.query(link, predicate="dwithin", distance=_JOIN):
        line = sides.geometries[i]
        if all(link.distance(Point(p)) <= _JOIN for p in line.coords):
            spans.append(sorted(link.project(Point(p)) for p in line.coords))
    spans.sort()
    if len(spans) < 3 or spans[0][0] > _JOIN or link.length - spans[-1][1] > _JOIN:
        return False
    gaps = [b[0] - a[1] for a, b in pairwise(spans)]
    return (
        min(gaps) > _JOIN
        and max(gaps) - min(gaps) < 2 * _JOIN
        and max(gaps) <= min(end - start for start, end in spans) + _JOIN
    )


def _links(
    lines: list[LineString], medium: list[LineString], k: float, pale: bool
) -> dict[LineString, str]:
    tips = _tips(lines)
    pts = list(tips)
    tree = STRtree([Point(q) for q in pts])
    sides = STRtree(medium)
    result = {}
    for a in pts:
        for j in tree.query(
            Point(a), predicate="dwithin", distance=4 if pale else 4000 / k
        ):
            b = pts[j]
            if b <= a or dist(a, b) <= _JOIN:
                continue
            link = LineString([a, b])
            if _along(tips[a], a, b) and _along(tips[b], b, a):
                if pale:
                    result[link] = "short_gap"
                elif link.length * k <= 1200 and _beam_sides(link, sides):
                    result[link] = "beam"
            if not pale and _dashed(link, sides):
                result[link] = "dash"
    return result


def _faces(lines: list[LineString], links: dict[LineString, str]) -> list[Polygon]:
    net = union_all([*lines, *links], grid_size=_GRID)
    # Микрозазор у стороны, в которую упирается торец, в том числе у обрыва.
    ends = _tips([*lines, *links])
    repairs = []
    parts = get_parts(net)
    tree = STRtree(parts)
    for q in ends:
        pt = Point(q)
        for i in tree.query(pt, predicate="dwithin", distance=_JOIN):
            line = parts[i]
            if 0 < line.distance(pt) <= _JOIN:
                repairs.append(
                    LineString([q, line.interpolate(line.project(pt)).coords[0]])
                )
    if repairs:
        net = union_all([net, *repairs], grid_size=_GRID)
    return [g for g in get_parts(polygonize([net])) if g.is_valid and g.area > 1]


def _supports(mask: dict) -> dict[str, BaseGeometry]:
    return {
        e["id"]: union_all(
            [Polygon(rings[0], rings[1:]) for rings in e["polygons_pt"] if rings]
        )
        for e in mask.get("elements", [])
        if e["class"] == "vertical"
    }


def _zones(
    lines: list[LineString],
    medium: list[LineString],
    cuts: list[LineString],
    marks: list[Mark],
    holes: list[Polygon],
    walls: dict[str, BaseGeometry],
    k: float,
    pale: bool,
) -> list[dict]:
    if not lines:
        return []
    links = _links(lines, medium, k, pale)
    faces = _faces(lines, links)
    # Внутренние стенки ядра сами образуют грани. Добавляем только подтверждённые
    # маской стены. Смежные безымянные ячейки и шахты не заливаем.
    concrete = union_all(list(walls.values()))
    wall_faces = [
        z
        for z in faces
        if not pale
        and concrete.intersection(z).area > z.area * 0.98
        and not any(z.contains(t.anchor) for t in marks)
    ]
    rows = []
    for face in faces:
        labels = [t for t in marks if face.contains(t.anchor)]
        if not labels or any(
            face.contains(h.centroid) and h.area > face.area * 0.8 for h in holes
        ):
            continue
        shape = face
        if wall_faces:
            joined = union_all([face, *wall_faces])
            shape = next(g for g in get_parts(joined) if g.contains(labels[0].anchor))
        boundary = shape.boundary.buffer(_JOIN)
        used = [(l, reason) for l, reason in links.items() if boundary.covers(l)]
        openings = [h for h in holes if h.distance(shape) <= _JOIN]
        reasons = []
        if len(labels) == 1:
            reasons.append("single_label")
        if pale:
            reasons.append("background_possible_other_volume")
        if any(boundary.intersection(c).length > 1 for c in cuts):
            reasons.append("drawing_break")
        if any(reason == "dash" for _, reason in used):
            reasons.append("dashed_edge_visible_part_only")
        if any(reason == "short_gap" for _, reason in used):
            reasons.append("short_gap")
        if any(reason == "beam" for _, reason in used):
            reasons.append("beam_edge_interpolated")
        if any(h.intersection(shape).area > 0.1 * h.area for h in openings):
            reasons.append("opening_unresolved")
        signed = sum(
            any(Polygon(ring).contains(h.centroid) for h in openings)
            for ring in shape.interiors
        )
        if signed < len(shape.interiors):
            reasons.append("unsigned_hole")
        choices = sorted({(t.top, t.mm) for t in labels})
        if len(choices) > 1:
            reasons.append("conflicting_labels")
        for top, mm in choices:
            evidence = {
                "reliability": "low"
                if any(reason != "beam_edge_interpolated" for reason in reasons)
                else "medium",
                "reasons": reasons,
                "labels": [t.record() for t in labels],
                "links": [
                    {"kind": reason, "points_pt": list(l.coords)} for l, reason in used
                ],
                "opening_signs_near": len(openings),
                "holes": len(shape.interiors),
                "signed_holes": signed,
                "vertical_total": len(walls),
                "vertical_ids": [
                    key
                    for key, v in walls.items()
                    if v.area > 0 and shape.intersection(v).area >= 0.98 * v.area
                ],
            }
            rows.append(
                {
                    "shape": shape,
                    "top": top,
                    "mm": mm,
                    "code": "multiplate_background" if pale else "multiplate_plan",
                    "accepted": False,
                    "evidence": evidence,
                }
            )
    return rows


def recover(page: pymupdf.Page, mask: dict) -> list[dict]:
    """Только черновые кандидаты. Масштаб берётся из подтверждённого вида."""
    scale = mask.get("scale") or {}
    k = scale.get("mm_per_pt")
    window = (mask.get("diagnostics") or {}).get("window_pt")
    if (
        scale.get("status") != "confirmed"
        or not isinstance(k, (int, float))
        or not isfinite(k)
        or k <= 0
        or not window
        or any(e["class"] == "slab" for e in mask.get("elements", []))
    ):
        return []
    # За осями есть марки с выносками. Рамка отбора никогда не служит ребром.
    area = box(*window).buffer(4000 / k, join_style="mitre")
    thin: list[LineString] = []
    medium: list[LineString] = []
    bold: list[LineString] = []
    pale: list[LineString] = []
    for line, width, color in stroke_lines(page):
        if not area.covers(line):
            continue
        if min(color) > 0.6:
            if max(color) < 0.95 and width >= _MEDIUM and line.length >= _MIN_EDGE:
                pale.append(line)
        elif width < _MEDIUM:
            if max(color) < 0.15:
                thin.append(line)
        elif line.length >= _MIN_EDGE:
            (bold if width >= _HEAVY else medium).append(line)
    anchors = label_anchors.labels(page, thin, area)
    marks = [
        Mark(round(float(t.level.replace("±", "").replace("–", "-")) * 1000), t.mm, pt)
        for t in anchors.plates
        if t.level and t.mm > 0
        for pt in t.points
    ]
    if not marks:
        return []
    holes = [z.cell for z in opening_signs.read(page_cache.drawings(page), k) if z.even]
    walls = _supports(mask)
    rows = _zones(bold, medium, [], marks, holes, walls, k, False)
    cuts = break_lines(thin)
    # Одна выноска может попадать одновременно на пунктир и на подложку.
    # Второй контур сохраняем как свидетельство неоднозначности, без дубля тела.
    main = rows.copy()
    for other in _zones(pale + cuts, [], cuts, marks, holes, walls, k, True):
        overlaps = [r for r in main if r["shape"].intersection(other["shape"]).area > 0]
        if not overlaps:
            rows.append(other)
        for row in overlaps:
            proof = row["evidence"]
            proof["reliability"] = "low"
            proof["reasons"].append("overlapping_background")
            proof.setdefault("alternatives", []).append(
                {
                    "bounds_pt": list(other["shape"].bounds),
                    "labels": other["evidence"]["labels"],
                    "reasons": other["evidence"]["reasons"],
                }
            )
    unbound = [
        {**t.record(), "reason": "no_unique_closed_face"}
        for t in marks
        if not any(r["shape"].contains(t.anchor) for r in rows)
    ]
    for row in rows:
        row["evidence"]["unbound_labels"] = unbound
    return rows
