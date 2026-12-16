"""Build a revision snapshot in an isolated CAD worker from a local run manifest."""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple, NotRequired, TypeAlias, TypedDict

import pymupdf as fitz
from shapely import Geometry, LineString, Point, Polygon, box, union_all
from shapely.ops import polygonize

Shape: TypeAlias = list[list[list[float]]]


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check(ok: bool, key: str) -> None:
    if not ok:
        raise ValueError(key)


def rect(box: list[float]) -> Shape:
    x, y, u, v = box
    return [[[x, y], [u, y], [u, v], [x, v], [x, y]]]


class OpeningSign(TypedDict):
    bounds: list[float]
    ring: list[list[float]]
    elbow: list[float]
    state: str
    reasons: list[str]
    strong_sides: int
    witnesses: int


Edges: TypeAlias = dict[tuple[int, float], list[tuple[float, float, float]]]


class OpeningLines(NamedTuple):
    edges: Edges
    joints: dict[tuple[float, float, float], set[tuple[float, float]]]


def opening_lines(page: fitz.Page, *, solid_only: bool) -> OpeningLines:
    """Один проход по исходным штрихам для знаков и лестничных маршей."""
    # Ключ ребра — направление и постоянная координата в исходных pt PDF.
    edges: Edges = defaultdict(list)
    joints: dict[tuple[float, float, float], set[tuple[float, float]]] = defaultdict(
        set
    )
    for path in page.get_cdrawings():
        if path["type"] != "s" or not path["width"]:
            continue
        if solid_only and (
            path.get("dashes") != "[] 0" or path.get("stroke_opacity", 1) != 1
        ):
            continue
        width = round(path["width"], 3)
        if width <= 0:
            continue
        for item in path["items"]:
            if solid_only and item[0] in {"re", "qu"}:
                if item[0] == "qu":
                    # PyMuPDF сворачивает замкнутые полилинии в Quad. Не
                    # подменяем наклонную или скошенную рамку её габаритом.
                    a0, a1, a2, a3 = item[1]
                    xs = {round(p[0], 2) for p in (a0, a1, a2, a3)}
                    ys = {round(p[1], 2) for p in (a0, a1, a2, a3)}
                    if (
                        len(xs) != 2
                        or len(ys) != 2
                        or any(
                            (s[0] == t[0]) == (s[1] == t[1])
                            for s, t in itertools.pairwise((a0, a1, a3, a2, a0))
                        )
                    ):
                        continue
                    x0, x1 = sorted(xs)
                    y0, y1 = sorted(ys)
                else:
                    x0, y0, x1, y1 = (round(v, 2) for v in item[1])
                for pos in (y0, y1):
                    edges[0, pos].append((x0, x1, width))
                for pos in (x0, x1):
                    edges[1, pos].append((y0, y1, width))
                continue
            if item[0] != "l":
                continue
            start, end = [(round(x, 2), round(y, 2)) for x, y in item[1:]]
            if start[0] == end[0] or start[1] == end[1]:
                k = int(start[0] == end[0])
                lo, hi = sorted((start[k], end[k]))
                edges[k, start[1 - k]].append((lo, hi, width))
            else:
                joints[*start, width].add(end)
                joints[*end, width].add(start)
    for spans in edges.values():
        spans.sort()
    return OpeningLines(edges, joints)


def _outset(
    edges: Edges,
    axis: int,
    pos: float,
    lo: float,
    hi: float,
    direction: int,
    pen: float,
) -> Polygon | None:
    """Уступ наружу: один разрыв, две полки от его концов и ребро между ними."""
    parts: list[tuple[float, float]] = []
    for a, b, width in edges.get((axis, pos), []):
        if width <= pen or b <= lo or a >= hi:
            continue
        if parts and a <= parts[-1][1]:
            parts[-1] = parts[-1][0], max(parts[-1][1], b)
        else:
            parts.append((a, b))
    if len(parts) != 2 or parts[0][0] > lo or parts[1][1] < hi:
        return None
    left, right = parts[0][1], parts[1][0]

    def ledges(t: float) -> set[float]:
        return {
            end
            for a, b, width in edges.get((1 - axis, t), [])
            for start, end in [(a, b) if direction > 0 else (b, a)]
            if width > pen and start == pos and 0 < abs(end - pos) < (right - left)
        }

    offsets = ledges(left) & ledges(right)
    if len(offsets) != 1:
        return None
    outer = offsets.pop()
    if not any(
        a == left and b == right and width > pen
        for a, b, width in edges.get((axis, outer), [])
    ):
        return None
    return box(left, pos, right, outer) if axis == 0 else box(pos, left, outer, right)


def extra_openings(
    page: fitz.Page,
    draft: Shape,
    verticals: list[Shape],
    known: list[list[float]],
    *,
    solid_lines: OpeningLines | None = None,
) -> list[OpeningSign]:
    """Ломаный знак от угла к углу, включая узкие и смежные части одного проёма.

    Ищем на листе тот же штрих, что и у ранее найденных знаков. Одна сторона
    может прерываться дверью, общая граница рядом стоящих знаков бывает тонкой.
    Добавляем лишь маски на проверку, не меняя кольца плиты.
    """
    if len(known) < 2:
        return []
    plate = Polygon(draft[0], draft[1:]).buffer(0.03)
    walls = union_all([Polygon(p[0], p[1:]) for p in verticals])
    prior = union_all([box(a, b, c, d) for a, b, c, d in known])
    solid_only = solid_lines is not None
    edges, joints = solid_lines or opening_lines(page, solid_only=False)

    def covered(k: int, t: float, lo: float, hi: float, pen: float) -> bool:
        end = lo
        for a, b, w in edges.get((k, t), []):
            if w >= pen and a <= end + 0.03:
                end = max(end, b)
        return end >= hi - 0.03

    strokes: dict[tuple[float, float, float, float], tuple[float, float, float]] = {}
    witnesses: dict[float, set[int]] = defaultdict(set)
    for (x, y, w), ends in joints.items():
        if len(ends) != 2:
            continue
        (a, b), (c, d) = sorted(ends)
        if min(c - a, abs(b - d)) < 6 * w:
            continue
        # Угол знака расположен вблизи одного из двух других углов рамки.
        u, v = (x - a) / (c - a), (y - d) / (b - d)
        if not (0 < u < 1 and 0 < v < 1 and (max(u, v) < 0.42 or min(u, v) > 0.58)):
            continue
        bounds = (a, min(b, d), c, max(b, d))
        if bounds in strokes:
            continue
        strokes[bounds] = (x, y, w)
        if solid_only and len(strokes) > 2048:
            raise ValueError("opening_budget")
        for index, r in enumerate(known):
            if all(abs(i - j) < 0.05 for i, j in zip(bounds, r, strict=True)):
                witnesses[w].add(index)
                break
    extra: list[OpeningSign] = []
    for bounds, (x, y, w) in sorted(strokes.items()):
        if len(witnesses[w]) < 2:
            continue
        a, b, c, d = bounds
        sides = [(0, b, a, c), (1, c, b, d), (0, d, a, c), (1, a, b, d)]
        strong = sum(covered(*s, w * 1.25) for s in sides)
        if strong < 2:
            continue
        shape = box(*bounds)
        complete = all(covered(*s, w) for s in sides)
        if (strong == 2 or solid_only) and not complete:
            # Ступенчатый проём: рамка захватила бы участок плиты за уступом.
            segments = []
            for (axis, t), spans in edges.items():
                if not bounds[1 - axis] <= t <= bounds[3 - axis]:
                    continue
                for start_pt, end_pt, pen in spans:
                    left = max(start_pt, bounds[axis])
                    right = min(end_pt, bounds[axis + 2])
                    if pen <= w or left >= right:
                        continue
                    points = (
                        [(left, t), (right, t)]
                        if axis == 0
                        else [(t, left), (t, right)]
                    )
                    segments.append(LineString(points))
                    if solid_only and len(segments) > 512:
                        raise ValueError("opening_budget")
            faces = [
                poly
                for poly in polygonize(union_all(segments))
                if poly.bounds == bounds
                and not poly.interiors
                and poly.contains(Point(x, y))
            ]
            if len(faces) == 1:
                shape = faces[0]
            elif strong == 2 or faces:
                continue
            elif solid_only:
                for side, direction in zip(sides, (-1, 1, 1, -1), strict=True):
                    if covered(*side, w):
                        continue
                    step = _outset(edges, *side, direction, w)
                    if (
                        step is not None
                        and plate.covers(step)
                        and step.intersection(walls).area <= 0.00001 * step.area
                        and not step.intersection(prior).area
                    ):
                        expanded = shape.union(step)
                        if isinstance(expanded, Polygon):
                            shape = expanded
        start, end = sorted(joints[x, y, w])
        if solid_only and not shape.covers(LineString([start, (x, y), end])):
            continue
        if (
            not plate.covers(shape)
            or shape.intersection(walls).area > 0.01 * shape.area
            or shape.intersection(prior).area > 0.01 * shape.area
        ):
            continue
        prior = prior.union(shape)
        extra.append(
            {
                "bounds": list(bounds),
                "ring": [list(point) for point in shape.exterior.coords],
                "elbow": [x, y],
                "state": "review",
                "reasons": ["linework_symbol"]
                if complete or len(shape.exterior.coords) > 5
                else ["linework_symbol", "incomplete_frame"],
                "strong_sides": strong,
                "witnesses": len(witnesses[w]),
            }
        )
    return extra


def _floors(text: str) -> set[int]:
    match = re.fullmatch(r"(\d{1,3})(?:\s*(-|–|и)\s*(\d{1,3}))?", text)
    if not match:
        return set()
    start = int(match[1])
    end = int(match[3] or start)
    if not 0 < start <= end:
        return set()
    return {start, end} if match[2] == "и" else set(range(start, end + 1))


def _axis_shift(
    source: dict[str, float], centers: dict[str, list[float]], mm_per_pt: float
) -> float | None:
    # Дополнительный фрагмент на том же листе может повторять часть осей.
    # Перенос задают только однозначные марки, остальные проверяют его.
    offsets = [
        [v - origin for v in centers[name]]
        for name, origin in source.items()
        if centers.get(name)
    ]
    anchors = [row[0] for row in offsets if len(row) == 1]
    if len(anchors) < 3 or mm_per_pt <= 0:
        return None
    shift = statistics.median(anchors)
    if any(sum(abs(v - shift) * mm_per_pt <= 25 for v in row) != 1 for row in offsets):
        return None
    return shift


class OpeningPlan(TypedDict):
    page: int
    grid: str
    floors: set[int]
    axes: dict[str, list[float]]
    tags: list[tuple[str, float, float]]


def opening_plans(doc: fitz.Document) -> Iterator[OpeningPlan]:
    """Планы с легендой и марками отверстий в текстовом слое того же PDF."""
    for index in range(len(doc)):
        page = doc[index]
        text = page.get_text()
        if "Отверстие в перекрытии" not in text or "Марка отверстия" not in text:
            continue
        titles = re.findall(r"(?m)^Корпус (\w+)\. План ([^\n]+?) этаж", text)
        if len(titles) != 1 or page.rotation not in (0, 90):
            continue
        grid, title = titles[0]
        floors = _floors(title)
        if not floors:
            continue
        matrix = page.rotation_matrix
        # Подложка осевой марки: центр квадрата, а не центр асимметричной надписи.
        markers = [
            rect
            for path in page.get_cdrawings()
            if path["type"] == "f"
            and (rect := fitz.Rect(path["rect"]) * matrix)
            and 0.97 * rect.width <= rect.height <= 1.03 * rect.width
        ]
        axes: dict[str, list[float]] = defaultdict(list)
        tags = []
        for word in page.get_text("words"):
            label = word[4]
            bounds = fitz.Rect(*word[:4]) * matrix
            center = (bounds.tl + bounds.br) / 2
            if label.startswith(grid + "/"):
                name = label[len(grid) + 1 :]
                for marker in markers:
                    if (
                        center in marker
                        and bounds.height < marker.height < 4 * bounds.height
                    ):
                        point = (marker.tl + marker.br) / 2
                        axes[name].append(point.y if name.isdecimal() else point.x)
            elif re.fullmatch(r"[А-Яа-я][А-Яа-я0-9.+]{0,12}", label):
                tags.append((label, center.x, center.y))
        yield OpeningPlan(
            page=page.number + 1, grid=grid, floors=floors, axes=axes, tags=tags
        )


def opening_notes(
    plans: list[OpeningPlan],
    title: str,
    grid: str,
    axes_x: dict[str, float],
    axes_y: dict[str, float],
    mm_per_pt: float,
    elements: list[dict[str, object]],
) -> None:
    """Только свидетельства для просмотра. Подпись не определяет границы выреза."""
    match = re.search(r"несущих конструкций (.+?) этаж", title)
    floors = _floors(match[1]) if match else set()
    if (
        not floors
        or not all(k.isdecimal() for k in axes_x)
        or any(k.isdecimal() for k in axes_y)
    ):
        return
    for plan in plans:
        if plan["grid"] != grid or floors.isdisjoint(plan["floors"]):
            continue
        dx = _axis_shift(axes_y, plan["axes"], mm_per_pt)
        dy = _axis_shift(axes_x, plan["axes"], mm_per_pt)
        if dx is None or dy is None:
            continue
        labels = [(s, Point(x - dx, y - dy)) for s, x, y in plan["tags"]]
        for element in elements:
            parts, details = element["polygons_pt"], element["details"]
            if element["class"] != "shaft_review" or not isinstance(parts, list):
                continue
            shape = Polygon(parts[0][0], parts[0][1:])
            hits = sorted({s for s, point in labels if shape.contains(point)})
            if isinstance(details, dict) and hits:
                details.setdefault("opening_notes", []).append(
                    f"PDF {plan['page']}: {', '.join(hits)}"
                )


class Tag(TypedDict):
    lines: list[list[list[float]]]
    mm: int
    tops: list[str]
    zone: int | None


class Label(TypedDict):
    raw: list[float]
    top_raw: list[float]
    state: str
    mm: int
    tops: list[str]


class Zone(TypedDict):
    rings: Shape
    tags: list[int]
    state: str
    mm: NotRequired[int | None]
    parents: NotRequired[list[int]]


def polygons(geometry: Geometry) -> Iterator[Polygon]:
    if isinstance(geometry, Polygon) and geometry.area > 0:
        yield geometry
    elif hasattr(geometry, "geoms"):
        for item in geometry.geoms:
            yield from polygons(item)


def make_zone(
    g: Polygon, state: str, parents: list[int], ids: list[int], mm: int | None
) -> Zone:
    check(g.is_valid and g.area > 0, "zone")
    rings = [[list(p) for p in r.coords] for r in [g.exterior, *g.interiors]]
    return Zone(rings=rings, state=state, parents=parents, tags=ids, mm=mm)


def label_inside(g: Polygon, tag: Tag, label: Label) -> bool:
    check(tag["mm"] == label["mm"] and tag["tops"] == label["tops"], "zone label")
    lines = tag["lines"]
    if len(lines) > 1:
        return False
    points = (
        [Point(lines[0][-1])]
        if lines
        else [
            Point((x + u) / 2, (y + v) / 2)
            for x, y, u, v in (label["raw"], label["top_raw"])
        ]
    )
    return all(g.contains(p) and p.distance(g.boundary) > 0.5 for p in points)


def partition(zones: list[Zone], tags: list[Tag], labels: list[Label]) -> list[Zone]:
    """Keep intersections unassigned. Recheck label evidence on each remaining component."""
    shapes = [Polygon(z["rings"][0], z["rings"][1:]) for z in zones]
    check(all(g.is_valid and g.area > 0 for g in shapes), "invalid zone")
    shared = union_all(
        [a.intersection(b) for a, b in itertools.combinations(shapes, 2)]
    )
    if shared.area == 0:
        return zones
    observed = [label for label in labels if label["state"] != "legend"]
    check(len(observed) == len(tags), "zone labels")
    result: list[Zone] = []
    for tag in tags:
        tag["zone"] = None
    for i, (z, shape) in enumerate(zip(zones, shapes, strict=True)):
        for g in polygons(shape.difference(shared)):
            ids = [
                idx for idx in z["tags"] if label_inside(g, tags[idx], observed[idx])
            ]
            for idx in ids:
                check(tags[idx]["zone"] is None, "duplicate zone label")
                tags[idx]["zone"] = len(result)
            candidate = (
                z["state"] in ("candidate", "overlap")
                and len({(tags[j]["mm"], tuple(tags[j]["tops"])) for j in ids}) == 1
            )
            result.append(
                make_zone(
                    g,
                    "candidate" if candidate else "unmarked",
                    [i],
                    ids,
                    tags[ids[0]]["mm"] if candidate else None,
                )
            )
    for g in polygons(shared):
        parents = [
            i for i, shape in enumerate(shapes) if g.intersection(shape).area > 1e-10
        ]
        check(len(parents) >= 2, "unknown zone overlap")
        result.append(make_zone(g, "ambiguous_intersection", parents, [], None))
    restored = [Polygon(z["rings"][0], z["rings"][1:]) for z in result]
    merged = union_all(restored)
    check(merged.symmetric_difference(union_all(shapes)).area < 1e-6, "zone coverage")
    check(
        abs(sum(g.area for g in restored) - merged.area) < 1e-6, "double-counted zone"
    )
    return result


class SnapshotPage(TypedDict):
    page: int
    status: str
    sheet: dict[str, str]
    elements: list[dict[str, object]]
    totals: dict[str, dict[str, int]]
    axes: dict[str, object]
    scale: dict[str, object]
    diagnostics: dict[str, object]


class Sheet:
    def __init__(self, source: fitz.Page, visual: bool) -> None:
        self.page = source.number + 1
        self.size = [source.rect.width, source.rect.height]
        self.rotation = source.rotation
        self.inverse = source.derotation_matrix if visual else fitz.Identity
        self.elements: list[dict[str, object]] = []
        self.counts: Counter[str] = Counter()
        self.view = ""
        self.origin: dict[str, object] = {}

    def add(self, kind: str, parts: list[Shape], **details: object) -> None:
        m = self.inverse
        a, b, c, d, e, f = m.a, m.b, m.c, m.d, m.e, m.f
        polygons: list[Shape] = []
        for part in parts:
            geom = Polygon(part[0], part[1:])
            check(geom.is_valid and geom.area > 0, f"{self.view} {kind}")
            polygons.append(
                [
                    [[a * x + c * y + e, b * x + d * y + f] for x, y in ring.coords]
                    for ring in [geom.exterior, *geom.interiors]
                ]
            )
        self.counts[kind] += 1
        self.elements.append(
            {
                "id": f"{self.view}:{kind}:{self.counts[kind]}",
                "class": kind,
                "polygons_pt": polygons,
                "details": dict(self.origin, view=self.view, **details),
            }
        )

    def finish(
        self,
        title: str,
        kind: str,
        mode: str,
        regions: list[object],
        fits: dict[str, float],
        buildings: list[str],
    ) -> SnapshotPage:
        scale = next(iter(fits.values())) if len(regions) == len(fits) == 1 else None
        return {
            "page": self.page,
            "status": "ready",
            "sheet": {"kind": kind, "title": title, "mode": mode},
            "elements": self.elements,
            "totals": {k: {"n": n} for k, n in self.counts.items()},
            "axes": {"coord_base": {"buildings": {key: {} for key in buildings}}},
            "scale": {
                "confirmed": scale is not None,
                "mm_per_pt": scale,
                "source": "axis_grid",
            },
            "diagnostics": {
                "page_size_pt": self.size,
                "rotation": self.rotation,
                "region_candidates": regions,
            },
        }


def prepare(manifest: Path, pdf: Path, output: Path) -> None:
    files = {
        k: manifest.parent / v for k, v in json.loads(manifest.read_bytes()).items()
    }
    hashes = {k: sha(p) for k, p in files.items()}
    data = {k: json.loads(p.read_bytes()) for k, p in files.items()}
    digest = sha(pdf)
    pages = []
    slabs = data.get("slabs")
    doc = fitz.open(pdf)
    if slabs is not None:
        index = data["index"]
        snapshot = hashes["index"]
        check(
            digest == index["pdf"] == slabs["pdf"] and index["axes"] == hashes["axes"],
            "source",
        )
        for k in (
            "evidence",
            "zones",
            "caps",
            "actions",
            "continuity",
            "prepare",
            "final",
        ):
            check(data[k]["index"] == snapshot == slabs["snapshot"], k)
        for k, h in data["prepare"]["inputs"].items():
            check(hashes[k] == h, k)
        check(hashes["actions"] == data["supports"]["actions"], "supports")
        check(
            hashes["evidence"] == slabs["evidence"]
            and hashes["alignment"] == slabs["alignment"],
            "slabs",
        )
        covered = set()
        for page in data["axes"]["pages"]:
            n = page["page"]
            s = Sheet(doc[n - 1], True)
            diag = page["diagnostics"]
            check(
                s.rotation == diag["rotation"] and s.size == diag["page_size_pt"],
                str(n),
            )
            fits: dict[str, float] = {}
            buildings = []
            modes = set()
            for region in diag["region_candidates"]:
                key = s.view = f"{n}.{region['roi']}"
                covered.add(key)
                row = index["records"][key]
                check(set(row["buildings"]) == region["building_axes"].keys(), key)
                if not row.get("counts"):
                    check(not row["buildings"], key)
                    continue
                modes.add(row["source"])
                scales = {}
                for g in row["buildings"]:
                    name = f"{key}.{g}"
                    buildings.append(g)
                    fit = data["alignment"]["views"][name]["fit"]
                    check(
                        fit["confirmed"]
                        and min(fit["digits_controls"], fit["letters_controls"]) > 0,
                        name,
                    )
                    fits[name] = scales[g] = fit["mm_per_pdf_point_fitted"]
                path = files["index"].with_name(key + ".json")
                check(sha(path) == row["sha256"], key)
                mask = json.loads(path.read_bytes())
                proof = data["evidence"]["records"][key]
                qa = data["prepare"]["records"][key]
                s.origin = {
                    "source": row["source"],
                    "mask_sha256": row["sha256"],
                    "scales": scales,
                }
                if mask["slab"]:
                    s.add(
                        "foundation" if row["kind"] == "foundation" else "slab",
                        mask["slab"],
                        tops=proof["tops_mm"],
                        thickness=proof["thickness_mm"],
                        tags=proof["tags"],
                        alerts=qa["alerts"],
                    )
                for i, (shape, item) in enumerate(
                    zip(mask["vertical"], proof["vertical"], strict=True)
                ):
                    s.add(
                        item["kind"],
                        [shape],
                        index=i,
                        classification=item,
                        heights=qa["heights"].get(str(i), []),
                    )
                for i, shape in enumerate(mask["openings"]):
                    s.add("slab_hole", [shape], index=i)
                for i, (frag, action) in enumerate(
                    zip(mask["review"], data["actions"]["records"][key], strict=True)
                ):
                    s.add(
                        "review",
                        [frag["rings"]],
                        index=i,
                        reason=frag["reason"],
                        proposal=action,
                        peers=qa["groups"].get(str(i)),
                        support=data["supports"]["records"].get(key, {}).get(str(i)),
                        steel=data["final"]["steel"].get(key, {}).get(str(i)),
                    )
                zones = data["zones"]["records"].get(key, {})
                for z in zones.get("zones", []):
                    s.add("zone", z["parts"], mm=z["mm"], top=z["top"], labels=z["ids"])
                for i, shape in enumerate(zones.get("unknown", [])):
                    s.add(
                        "unresolved_zone",
                        [shape],
                        index=i,
                        diagnostics=qa["residual"][i],
                    )
                frames = data["continuity"]["frames"].get(key, {})
                for i, cap in enumerate(data["caps"]["records"].get(key, [])):
                    recovered = frames.get(str(i))
                    if recovered or cap["status"] == "capital":
                        s.add(
                            "capital",
                            [rect((recovered or cap)["rect"])],
                            index=i,
                            mm=cap["mm"],
                            evidence=cap,
                            recovered=recovered,
                        )
                    elif "rect" in cap:
                        s.add(
                            "frame",
                            [rect(cap["rect"])],
                            index=i,
                            mm=cap["mm"],
                            evidence=cap,
                        )
                    else:
                        s.add(
                            "depth_label", [rect(cap["label"])], index=i, mm=cap["mm"]
                        )
            mode = "revit_raster_tiles" if modes == {"tiles"} else "vector_fill"
            pages.append(
                s.finish(
                    page["sheet"]["title"],
                    page["sheet"]["kind"],
                    mode,
                    diag["region_candidates"],
                    fits,
                    buildings,
                )
            )
        check(covered == index["records"].keys(), "coverage")
    else:
        snapshot = hashlib.sha256(
            json.dumps(hashes, sort_keys=True).encode()
        ).hexdigest()
        for name, run in data.items():
            check(run["pdf"] == digest and run.get("accepted", False) is False, name)
            for p, h in run.get("inputs", {}).items():
                check(sha(files[name].parent.parent / p) == h, p)
        check(
            data["scales"]["grid"] == hashes["grid"]
            and data["vertical"]["scales"] == hashes["scales"],
            "grid",
        )
        references = list(opening_plans(doc))
        for page, marks in data["marks"]["records"].items():
            n = int(page)
            s = Sheet(doc[n - 1], False)
            s.view = f"{n}.1"
            grid = data["grid"]["rows"][n - 1]
            check(
                grid["page"] == n
                and grid["rotation"] == s.rotation
                and grid["confirmed"] == grid["axes"],
                page,
            )
            g = str(grid["prefix"])
            axes = {
                "x_pt": grid["x"],
                "y_pt": grid["y"],
                "rotation_deg": grid["orientation"],
            }
            region = {
                "roi": 1,
                "bounds_norm": [0, 0, 1, 1],
                "axes": axes,
                "building_axes": {g: axes},
                "line_confirmed_marks": [*grid["x"], *grid["y"]],
            }
            fit = data["scales"]["records"][page]["fit"]
            check(
                fit["confirmed"]
                and min(fit["digits_controls"], fit["letters_controls"]) > 0,
                page,
            )
            alt = data["preview"]["records"][page]
            audit = data["edges"]["records"][page]
            vert = data["vertical"]["records"][page]
            zones = data["zones"]["records"][page]
            regions = partition(
                zones["zones"], zones["tags"], data["levels"]["records"][page]
            )
            draft = marks.get("draft") or alt["draft"]
            s.origin = {"source": "linework", "snapshot": snapshot}
            s.add(
                "slab",
                [draft],
                experimental=not bool(marks.get("draft")),
                audit=audit,
                deviation=alt.get("deviation"),
                point=alt.get("point"),
                tags=zones["tags"],
            )
            for shape in draft[1:]:
                s.add("slab_hole", [[shape]])
            for i, shape in enumerate(vert["vertical"]):
                s.add("vertical", [shape], index=i, outside=i in audit["outside"])
            for i, item in enumerate(vert["review"]):
                s.add("review", [item["rings"]], index=i, reason=item["reason"])
            for i, m in enumerate(marks["shafts"]):
                if m["state"] != "candidate" and i not in (alt.get("ids") or []):
                    s.add("shaft_review", [rect(m["bounds"])], index=i, diagnostics=m)
            known = [list(Polygon(ring).bounds) for ring in draft[1:]]
            known.extend(m["bounds"] for m in marks["shafts"])
            for hit in extra_openings(doc[n - 1], draft, vert["vertical"], known):
                s.add("shaft_review", [[hit["ring"]]], diagnostics=hit)
            if grid["orientation"] == 90 and not s.rotation:
                opening_notes(
                    references,
                    data["levels"]["titles"][page]["title"],
                    g,
                    grid["x"],
                    grid["y"],
                    fit["mm_per_pdf_point_fitted"],
                    s.elements,
                )
            for box in marks["stairs"]:
                s.add("stairs", [rect(box)])
            conflicts: dict[tuple[int, ...], list[Shape]] = {}
            for z in regions:
                if z["state"] == "ambiguous_intersection":
                    check(z.get("mm") is None and not z["tags"], "assigned overlap")
                    conflicts.setdefault(tuple(z["parents"]), []).append(z["rings"])
            for z in regions:
                parts = [z["rings"]]
                if z["state"] == "ambiguous_intersection":
                    parts = conflicts.pop(tuple(z["parents"]), [])
                    if not parts:
                        continue
                s.add(
                    "zone" if z["state"] == "candidate" else "unresolved_zone",
                    parts,
                    mm=z.get("mm"),
                    labels=z["tags"],
                    state=z["state"],
                    **({"parent_zones": z["parents"]} if "parents" in z else {}),
                )
            for tag in data["levels"]["records"][page]:
                if tag["state"] != "legend":
                    s.add(
                        "depth_label",
                        [rect(tag["raw"])],
                        mm=tag["mm"],
                        tops=tag["tops"],
                        state=tag["state"],
                    )
            pages.append(
                s.finish(
                    data["levels"]["titles"][page]["title"],
                    "combined",
                    "vector_hatch",
                    [region],
                    {g: fit["mm_per_pdf_point_fitted"]},
                    [g],
                )
            )
    sections: dict[str, dict[str, object]] = {}
    if slabs is not None:
        # Старый офлайн-комплект без cad_monolith остаётся пригоден для показа планов.
        from importlib.util import find_spec

        # В образе запуск с -I не добавляет каталог скрипта в sys.path.
        home = Path(__file__).resolve().parents[1]
        if home == Path("/opt/cad-engine"):
            sys.path[:0] = [
                "/app/tools/cad_engine",
                str(home / "generators/cad_monolith"),
            ]
        if find_spec("cad_monolith") is not None:
            from monolith_levels import check_sections
            from monolith_view_masks import _lines_of, section_grids

            grids = section_grids(
                [
                    r
                    for p in data["axes"]["pages"]
                    for r in p["diagnostics"]["region_candidates"]
                    if r.get("building_axes")
                ]
            )
            check_sections(
                doc, {p["page"] for p in pages}, {}, {}, _lines_of, grids, sections
            )
    bundle = {
        "pdf": digest,
        "snapshot": snapshot,
        "slabs": slabs,
        "document": {
            "generator_version": "mask_inputs.v1",
            "sections": sections,
            "pages": pages,
            "provenance": hashes,
        },
    }
    encoded = json.dumps(
        bundle, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()
    with output.open("xb") as stream:
        stream.write(encoded)
    print(
        output,
        len(encoded),
        len(pages),
        Counter(e["class"] for p in pages for e in p["elements"]),
    )


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
