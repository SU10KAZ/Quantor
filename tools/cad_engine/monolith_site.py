"""Пробная площадка КР. Геометрия только в изолированном процессе CAD."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import TYPE_CHECKING

import numpy as np
import pymupdf
from cad_monolith.plan_evidence import slab_tags
from cad_monolith.plan_masks import _vertical_tiles
from cad_monolith.raster_tiles import _assemble_clean_raster
from cad_monolith.zone_review import (
    dashed_frame,
    dashed_tracks,
    leader_targets,
    local_heights,
    stable_zones,
)
from monolith_site_contacts import (
    align_edge,
    basement_depth,
    foundation_depth,
    paired_detail,
    perimeter,
    section_marks,
    technical_ceiling,
    technical_islands,
)
from monolith_view_masks import _lines_of, window
from monolith_zones import _center
from shapely import set_precision, union_all
from shapely.affinity import affine_transform, translate
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

if TYPE_CHECKING:
    from numpy.typing import NDArray


def polygons(shape: BaseGeometry) -> list[Polygon]:
    if shape.is_empty or not shape.area:
        return []
    if isinstance(shape, Polygon):
        return [shape]
    return [p for child in shape.geoms for p in polygons(child)]


def parts(shape: BaseGeometry) -> list[list[list[tuple[float, float]]]]:
    return [
        [list(p.exterior.coords), *(list(h.coords) for h in p.interiors)] for p in polygons(shape)
    ]


def geometry(rings: list[list[list[tuple[float, float]]]]) -> BaseGeometry:
    shapes = [Polygon(r[0], r[1:]) for r in rings]
    if not shapes or any(not p.is_valid or p.area <= 0 for p in shapes):
        raise ValueError("invalid_site_polygon")
    return union_all(shapes)


@dataclass(frozen=True)
class Frame:
    size_pt: tuple[float, float]
    offset_mm: tuple[float, float]
    mm_per_pt: float
    bounds: list[float]
    rotation: int

    def visual_rect(self) -> tuple[float, float, float, float]:
        w, h = self.size_pt
        a, b, c, d = self.bounds
        return w * a, h * b, w * c, h * d

    def project(self, shape: BaseGeometry, *, raw: bool = False) -> BaseGeometry:
        k = self.mm_per_pt / 1000
        x, y = (v / 1000 for v in self.offset_mm)
        if raw and self.rotation == 90:
            return affine_transform(shape, (0, -k, -k, 0, x + self.size_pt[0] * k, y))
        return affine_transform(shape, (k, 0, 0, -k, x, y))

    def visual(self, shape: BaseGeometry) -> BaseGeometry:
        k = 1000 / self.mm_per_pt
        x, y = self.offset_mm
        return affine_transform(shape, (k, 0, 0, -k, -x * k / 1000, y * k / 1000))

    def raster(self, page: pymupdf.Page, rate: float) -> tuple[NDArray[np.uint8], float, float]:
        win = window(page, self.bounds)
        if (win[2] - win[0]) * (win[3] - win[1]) * rate**2 > 60_000_000:
            raise ValueError("raster_budget")
        arr, x, y, _ = _assemble_clean_raster(page.parent, page, win, rate)
        gray = arr[:, :, 0].copy()
        gray[np.ptp(arr, axis=2) > 10] = 0
        if self.rotation == 90:
            return np.rot90(gray, -1), self.size_pt[0] - y - gray.shape[0] / rate, x
        return gray, x, y


@dataclass
class Patch:
    shape: BaseGeometry
    top: int
    thickness: int | None
    source: str

    def output(self) -> dict[str, object]:
        return {
            "parts_m": parts(self.shape),
            "top_mm": self.top,
            "thickness_mm": self.thickness,
            "source": self.source,
        }


def scan_slab(
    page: pymupdf.Page,
    frame: Frame,
    slab: BaseGeometry,
    split: bool,
    common_tops: set[int] | None = None,
    *,
    long_frames: bool = False,
) -> tuple[list[Patch], list[tuple[int, BaseGeometry]], list[int]]:
    rect = frame.visual_rect()
    lines = _lines_of(page)
    visual = frame.visual(slab)
    zones: list[Patch] = []
    if split:
        tags = slab_tags(lines, rect, [])
        circles = []
        segments = []
        matrix = page.rotation_matrix
        for path in page.get_drawings():
            bounds = path["rect"] * matrix
            items = path["items"]
            if (
                len(items) == 4
                and all(s[0] == "c" for s in items)
                and 0 < bounds.width <= 6
                and abs(bounds.width - bounds.height) < 0.3
            ):
                circles.append(((bounds.x0 + bounds.x1) / 2, (bounds.y0 + bounds.y1) / 2))
            for entry in items:
                if entry[0] == "l":
                    start, end = entry[1] * matrix, entry[2] * matrix
                    segments.append(((start.x, start.y), (end.x, end.y)))
        if len(circles) * len(segments) > 5_000_000:
            raise ValueError("leader_budget")
        targets = leader_targets(tags, circles, segments)
        gray, x, y = frame.raster(page, 2)
        review = stable_zones(gray, x, y, 2, visual, tags, targets=targets)
        for zone in review.zones:
            if zone.top_mm is None or any(not tags[i].top for i in zone.tags):
                continue
            zones.append(Patch(frame.project(zone.shape), zone.top_mm, zone.thickness_mm, "fill"))
        # Тонкие перемычки соединяют две разные зоны. Для конфликтующих
        # подписей требуем устойчивость от общего до более крупного ядра.
        conflicts = set()
        if common_tops and "conflict" in review.rejected.values():
            finer = stable_zones(gray, x, y, 2, visual, tags, kernels=(9, 17), targets=targets)
            for zone in finer.zones:
                if zone.top_mm not in common_tops or not all(
                    tags[i].top and review.rejected.get(i) == "conflict" for i in zone.tags
                ):
                    continue
                projected = frame.project(zone.shape)
                if not any(z.shape.intersection(projected).area > 1e-6 for z in zones):
                    zones.append(Patch(projected, zone.top_mm, zone.thickness_mm, "fill"))
            conflicts = {
                i
                for i, reason in finer.rejected.items()
                if reason == review.rejected.get(i) == "conflict"
            }
        # У оставшейся связной группы проверяем только отметку, затем
        # восстанавливаем условный минимум из исходных подписей.
        if common_tops and conflicts:
            groups = stable_zones(
                gray, x, y, 2, visual, [replace(t, thickness_mm=1) for t in tags], targets=targets
            )
            for zone in groups.zones:
                if zone.top_mm not in common_tops or not all(
                    tags[i].top and i in conflicts for i in zone.tags
                ):
                    continue
                depths = {tags[i].thickness_mm for i in zone.tags}
                projected = frame.project(zone.shape)
                if len(depths) > 1 and not any(
                    z.shape.intersection(projected).area > 1e-6 for z in zones
                ):
                    zones.append(Patch(projected, zone.top_mm, min(depths), "remainder_assumed"))
        del gray
    heights = [(mm, line) for mm, line in local_heights(lines) if line.inside(rect)]
    frames: list[tuple[int, BaseGeometry]] = []
    if heights:
        rate = 3
        gray, x, y = frame.raster(page, rate)
        horizontal, vertical = dashed_tracks(gray, rate), dashed_tracks(gray.T, rate)
        for mm, line in heights:
            u, v = _center(line)
            box = dashed_frame(horizontal, vertical, u - x, v - y, frame.mm_per_pt)
            if box is None and long_frames:
                box = dashed_frame(horizontal, vertical, u - x, v - y, frame.mm_per_pt, 7000)
            if box is None:
                continue
            boundary = frame.project(translate(box, x, y))
            if slab.covers(boundary):
                frames.append((mm, boundary))
    return zones, frames, [mm for mm, _ in heights]


def column_size(shape: BaseGeometry, sizes: list[list[int]], tolerance: float) -> bool:
    rect = shape.minimum_rotated_rectangle
    if not isinstance(rect, Polygon) or shape.area < 0.9 * rect.area:
        return False
    lengths = [math.dist(a, b) * 1000 for a, b in pairwise(rect.exterior.coords)]
    return any(
        max(abs(min(lengths) - s), abs(max(lengths) - long)) <= tolerance for s, long in sizes
    )


def share(a: BaseGeometry, b: BaseGeometry) -> float:
    return min(1.0, a.intersection(b).area / a.area) if a.intersects(b) else 0.0


def scan_vertical(
    page: pymupdf.Page, frame: Frame, elements: list[dict], view: str
) -> dict[str, BaseGeometry]:
    review = [
        e
        for e in elements
        if e["class"] == "review"
        and e["details"].get("view") == view
        and e["details"].get("reason") == "outside_grid"
        and e["details"].get("origin", "vertical") == "vertical"
    ]
    if not review:
        return {}
    source = _vertical_tiles(page.parent, page, window(page, frame.bounds), frame.mm_per_pt, [])
    result = {}
    for e in review:
        raw = geometry(e["polygons_pt"])
        if any(share(raw, s) >= 0.98 and share(s, raw) >= 0.98 for s in source):
            result[e["id"]] = frame.project(raw, raw=True)
    return result


def partition(
    slab: BaseGeometry, zones: list[Patch], frames: list[tuple[int, BaseGeometry]], nominal: int
) -> list[Patch]:
    """Рамка задаёт полную толщину, а не добавку. Верх — по охватывающей зоне."""
    zones = [Patch(z.shape.intersection(slab), z.top, z.thickness, z.source) for z in zones]
    caps = []
    for mm, boundary in frames:
        if not slab.covers(boundary) or any(
            boundary.intersects(other) for _, other in frames if other is not boundary
        ):
            continue
        band = boundary.buffer(0.25).difference(boundary)
        neighbors = [z for z in zones if z.shape.intersects(band) and share(band, z.shape) > 0.01]
        if len({(z.top, z.thickness) for z in neighbors}) != 1:
            continue
        owner = neighbors[0]
        if (
            not owner.thickness
            or mm <= owner.thickness
            or sum(share(band, z.shape) for z in neighbors) < 0.5
        ):
            continue
        if any(share(boundary, z.shape) > 0.001 and z.top != owner.top for z in zones):
            continue
        caps.append(Patch(boundary, owner.top, mm, "frame"))
    taken = union_all([z.shape for z in caps])
    result = list(caps)
    for z in zones:
        shape = z.shape.difference(taken)
        if shape.area:
            result.append(Patch(shape, z.top, z.thickness, z.source))
    rest = slab.difference(union_all([z.shape for z in result]))
    if rest.area > 1e-6:
        result.append(Patch(rest, nominal, None, "surface"))
    # Одинаковая сетка 0,01 мм для смежных полигонов при сериализации.
    for z in result:
        z.shape = set_precision(z.shape, 0.00001)
    result = [z for z in result if z.shape.area]
    combined = union_all([z.shape for z in result])
    if (
        combined.symmetric_difference(slab).area > max(0.001, slab.area * 0.00001)
        or sum(z.shape.area for z in result) - combined.area > 1e-5
    ):
        raise ValueError("site_partition")
    return result


def supports(
    source: dict[str, BaseGeometry],
    original: list[BaseGeometry],
    neighbors: dict[str, list[BaseGeometry]],
    below: BaseGeometry,
    above: BaseGeometry,
    sizes: list[list[int]],
    tolerance: float,
    continuations: list[BaseGeometry],
    barriers: dict[str, BaseGeometry] | None = None,
) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    for uid, g in source.items():
        if any(share(g, other) > 0.01 for other in original) or any(
            share(g, other) > 0.01 for key, other in source.items() if key != uid
        ):
            continue
        scores = [
            (min(share(g, h), share(h, g)), k)
            for k, items in neighbors.items()
            if not barriers or k not in barriers or share(g, barriers[k]) <= 0.01
            for h in items
            if g.intersects(h)
        ]
        score, peer = max(scores, default=(0.0, None))
        low, high = share(g, below), share(g, above)
        kind = "unresolved"
        continuous = any(min(share(g, h), share(h, g)) >= 0.85 for h in continuations)
        if score >= 0.65 and high >= 0.85 and (low >= 0.85 or continuous):
            kind = "column" if column_size(g, sizes, tolerance) else "vertical"
        result.append(
            {
                "id": uid,
                "kind": kind,
                "parts_m": parts(g),
                "peer": peer,
                "overlap": score,
                "below": low,
                "above": high,
            }
        )
    return result


def _overrides(data: dict, key: str, slab: BaseGeometry, row: dict, probe: dict) -> list[Patch]:
    item = data["overrides"][key]
    dx, dy = data["offsets"][key]
    if "zones" in item:
        scan = item["scan"]
        if row["top_mm"] != scan["tops_mm"][-1]:
            raise ValueError("site_top_conflict")
        zones = [
            Patch(translate(geometry(z["parts_m"]), dx, dy), top, t, z["source"])
            for z, top, t in zip(item["zones"], scan["tops_mm"], scan["thickness_mm"], strict=True)
        ]
        if union_all([z.shape for z in zones]).symmetric_difference(slab).area > 0.0001:
            raise ValueError("site_zone_offset")
        probe["pages"] = [
            item["section_page"],
            *[e["page"] for e in item["evidence"] if e["kind"] == "slab_note"],
        ]
        probe["notes"].append(
            f"Сечение {scan['detail']}: общий низ {item['bottom_mm'] / 1000:+.3f} м. "
            "Большая зона — остаток по допущению."
        )
        return zones
    shape = translate(geometry(item["parts_m"]), dx, dy)
    if (
        row["top_mm"] != item["top_mm"]
        or row["thickness_mm"] != item["thickness_mm"]
        or slab.difference(shape).area > 1e-5
        or shape.area > slab.area * 1.001
    ):
        raise ValueError("site_opening_offset")
    probe["notes"].append(
        f"Оси сверены со смежными планами. Исправлено вырезов: {item['changed']}."
    )
    if item["section"]:
        probe["pages"] = [item["section"]]
    return [Patch(shape, item["top_mm"], item["thickness_mm"], "opening")]


def _scan(
    pdf: pymupdf.Document, pages: dict[int, dict], data: dict, key: str, split: bool
) -> tuple[list[Patch], list[tuple[int, BaseGeometry]], list[int], dict[str, BaseGeometry]]:
    number = int(key.split(".")[0])
    page = pdf[number - 1]
    record = pages[number]
    frame = Frame(**data["frames"][key])
    if (
        page.rotation != frame.rotation
        or frame.rotation not in (0, 90)
        or [round(page.rect.width, 2), round(page.rect.height, 2)] != list(frame.size_pt)
    ):
        raise ValueError("site_page_frame")
    rings = data["site"]["views"][key]["slabs_m"]
    if record["sheet"]["kind"] == "vertical":
        return [], [], [], scan_vertical(page, frame, record["elements"], key)
    if rings:
        shared = None
        if (
            record["sheet"]["kind"] == "foundation"
            or "антресол" in record["sheet"]["title"].casefold()
        ):
            shared = {int(z) for z in data["text"]["sections"]}
        extended = (
            split
            and any(
                r["slab_view"] == key and r["zone"] == "underground" and not r["separate"]
                for r in data["site"]["levels"]
            )
            and any("покрытия подземной" in t for t in data["text"]["titles"].get(str(number), []))
        )
        return *scan_slab(page, frame, geometry(rings), split, shared, long_frames=extended), {}
    return [], [], [], {}


def _long_cap(
    pdf: pymupdf.Document,
    data: dict,
    key: str,
    top: int,
    mm: int,
    shape: BaseGeometry,
    zones: list[Patch],
) -> tuple[int, str, set[int]] | None:
    """За пределами обычного поиска нужна явная ссылка на узел и толщина из записки."""
    number = int(key.split(".")[0])
    text = data["text"]
    notes = [
        n
        for n in text["notes"]
        if "в уровне пола +1-го этажа" in n["quote"].casefold()
        and "капителями) толщиной" in n["quote"].casefold()
    ]
    if (
        not notes
        or not text["sections"].get(str(top))
        or any(_unconfirmed_heights([mm], n["quote"]) for n in notes)
    ):
        return None
    band = shape.buffer(0.25).difference(shape)
    owners = [z for z in zones if share(band, z.shape) > 0.01]
    if not owners or any(z.source != "fill" or z.top != top or not z.thickness for z in owners):
        return None
    frame = Frame(**data["frames"][key])
    lines = _lines_of(pdf[number - 1])
    rect = frame.visual_rect()
    detail = paired_detail(lines, rect, frame.visual(shape).bounds)
    if not detail:
        return None
    sheets = [
        m[1] for line in lines if (m := re.search(r"Сечения показаны на листе\s+(\d+)$", line.text))
    ]
    titles = [
        line.text.casefold().removeprefix("план ")
        for line in lines
        if line.inside(rect) and line.text.casefold().startswith("план плиты покрытия подземной")
    ]
    if len(sheets) != 1 or len(titles) != 1:
        return None
    pages = [int(p) for p, names in text["titles"].items() if names == ["сечения " + titles[0]]]
    if len(pages) != 1 or not 1 <= pages[0] <= len(pdf) or pages[0] == number:
        return None
    page = pdf[pages[0] - 1]
    cuts = _lines_of(page)
    if not any(
        line.text == sheets[0]
        and line.bounds[0] > page.rect.width * 0.8
        and line.bounds[1] > page.rect.height * 0.8
        for line in cuts
    ):
        return None
    marks = section_marks(cuts).get(detail, set())
    if not {top, top - mm} <= marks or any(
        not z.thickness or top - z.thickness not in marks for z in owners
    ):
        return None
    return pages[0], detail, {n["page"] for n in notes}


def _site_partition(
    pdf: pymupdf.Document,
    data: dict,
    row: dict,
    slab: BaseGeometry,
    zones: list[Patch],
    frames: list[tuple[int, BaseGeometry]],
    probe: dict,
) -> list[Patch]:
    checked = []
    details = []
    extended = 0
    for mm, shape in frames:
        x, y, u, v = shape.bounds
        if max(u - x, v - y) > 6.00001:
            extended += 1
            if extended > 32:
                raise ValueError("site_detail_budget")
            proof = _long_cap(pdf, data, row["slab_view"], row["top_mm"], mm, shape, zones)
            if proof is None:
                continue
            details.append((shape, proof))
        checked.append((mm, shape))
    result = partition(slab, zones, checked, row["top_mm"])
    for shape, (page, detail, sources) in details:
        snapped = set_precision(shape, 0.00001)
        if any(z.source == "frame" and z.shape.equals(snapped) for z in result):
            probe["pages"] = sorted({*probe["pages"], page, *sources})
            probe["notes"].append(f"Удлинённая капитель: сечение {detail}, PDF {page}.")
    return result


def _intermediate(row: dict) -> bool:
    return row["zone"] == "podium" and row["slab_view"] == row["vertical_view"]


def _column_grid(
    g: BaseGeometry, towers: dict[str, BaseGeometry], technical: dict[str, BaseGeometry]
) -> str | None:
    """Между корпусами — стилобат. Границу и перекрытие проекций не угадываем."""
    if not towers or towers.keys() != technical.keys():
        return None
    owners = [
        grid
        for grid, tower in towers.items()
        if share(g, tower) > 0.01 or share(g, technical[grid]) > 0.01
    ]
    if not owners:
        return "podium"
    if len(owners) == 1:
        grid = owners[0]
        if share(g, towers[grid]) >= 0.85 and share(g, technical[grid]) >= 0.85:
            return grid
    return None


def _outline_sizes(
    g: BaseGeometry, sizes: set[tuple[int, int]], scale: float
) -> set[tuple[int, int]]:
    """Внешняя кромка толстого штриха. Только фильтр класса, не замена контура номиналом."""
    if not isinstance(g, Polygon) or g.interiors:
        return set()
    rect = g.minimum_rotated_rectangle
    if not isinstance(rect, Polygon) or g.area < 0.93 * rect.area:
        return set()
    lengths = [math.dist(a, b) * 1000 for a, b in pairwise(rect.exterior.coords)]
    short, long = min(lengths), max(lengths)
    return {
        (a, b)
        for a, b in sizes
        if -0.25 * scale <= short - a <= min(1.5 * scale, 100, a * 0.2)
        and -0.25 * scale <= long - b <= min(1.5 * scale, 100, b * 0.2)
    }


def _column_trace(
    g: BaseGeometry, traces: list[BaseGeometry], notes: list[dict], scale: float, peer_scale: float
) -> float | None:
    if not notes or len({n["group"] for n in notes}) != len(notes):
        return None
    sizes = {(a, b) for n in notes for a, b in n["sizes"]}
    possible = _outline_sizes(g, sizes, scale)
    if not possible:
        return None
    matches = [
        (h, score)
        for h in traces
        if g.intersects(h) and (score := min(share(g, h), share(h, g))) >= 0.92
    ]
    if len(matches) != 1:
        return None
    h, score = matches[0]
    if g.centroid.distance(h.centroid) > 0.03 or not _outline_sizes(h, possible, peer_scale):
        return None
    return score


def _podium_columns(
    pdf: pymupdf.Document,
    data: dict,
    row: dict,
    following: list[dict],
    slabs: dict[str, BaseGeometry],
    probe: dict,
) -> None:
    """Поворот или смена сечения: на плане покрытия ищем след именно верхней колонны."""
    key, peer = row["vertical_view"], row["slab_view"]
    text = data["text"]
    number, base = key.split(".")[0], peer.split(".")[0]
    if (
        row.get("vertical_zone") != "podium"
        or row["zone"] != "underground"
        or base == number
        or not text.get("column_notes")
        or not text["sections"].get(str(row["top_mm"]))
        or not any(
            "вертикальных элементов +1-го этажа" in t for t in text["titles"].get(number, [])
        )
        or not any("покрытия подземной" in t for t in text["titles"].get(base, []))
    ):
        return
    tower_rows = [r for r in following if r["zone"] == "tower"]
    if not tower_rows:
        return
    first = [r for r in tower_rows if r["top_mm"] == tower_rows[0]["top_mm"]]
    middle = [r for r in following if _intermediate(r) and r["top_mm"] < first[0]["top_mm"]]
    if any(not r["grid"] for r in first + middle):
        return
    towers = {
        r["grid"]: union_all([Polygon(p.exterior) for p in polygons(slabs[r["slab_view"]])])
        for r in first
    }
    technical = {r["grid"]: slabs[r["slab_view"]] for r in middle}
    if (
        len(towers) != len(first)
        or len(technical) != len(middle)
        or towers.keys() != technical.keys()
    ):
        return
    sources = [key, peer, *(r["slab_view"] for r in first + middle)]
    for view in sources:
        residual = data["site"]["views"][view]["residual_mm"]
        if residual is None or residual > 10:
            return
    candidates = [
        s
        for s in probe["supports"]
        if s["kind"] == "unresolved" and s["below"] >= 0.85 and s["above"] >= 0.85
    ]
    if not candidates:
        return
    frame = Frame(**data["frames"][peer])
    page = pdf[int(base) - 1]
    flags: list[str] = []
    raw = _vertical_tiles(pdf, page, window(page, frame.bounds), frame.mm_per_pt, flags)
    if flags or len(candidates) * len(raw) > 1_000_000:
        return
    traces = [frame.project(h, raw=True) for h in raw]
    added: Counter[str] = Counter()
    pages = {int(k.split(".")[0]) for k in sources}
    for item in candidates:
        g = geometry(item["parts_m"])
        grid = _column_grid(g, towers, technical)
        if grid is None:
            continue
        notes = [n for n in text["column_notes"] if n["grid"] == grid]
        score = _column_trace(g, traces, notes, data["frames"][key]["mm_per_pt"], frame.mm_per_pt)
        if score is None:
            continue
        item.update(kind="column", peer=peer, overlap=score)
        added["стилобат" if grid == "podium" else f"К{grid}"] += 1
        pages.update(p for n in notes for p in (n["heading_page"], n["page"]))
    if added:
        probe["pages"] = sorted({*probe["pages"], *pages, *text["sections"][str(row["top_mm"])]})
        counts = ", ".join(f"{name}: {count}" for name, count in sorted(added.items()))
        probe["notes"].append(
            f"Колонны по следам покрытия {peer} и сечениям надземной части ({counts}). "
            "Совпадение в плане не подтверждает высоту и передачу нагрузки."
        )


def _adjacent(
    rows: list[dict],
    slabs: dict[str, BaseGeometry],
    originals: dict[str, list[BaseGeometry]],
    reviewed: dict[str, dict[str, BaseGeometry]],
) -> tuple[dict[str, list[BaseGeometry]], dict[str, BaseGeometry]]:
    """До первого основного плана. Через технический уровень — только в свободной проекции."""
    peers = {}
    barriers = {}
    blocked: list[BaseGeometry] = []
    for row in rows:
        key = row["vertical_view"]
        if not key:
            break
        peers[key] = [*originals[key], *reviewed.get(key, {}).values()]
        if blocked:
            barriers[key] = union_all(blocked)
        if not _intermediate(row):
            break
        blocked.extend([slabs[row["slab_view"]], *peers[key]])
    return peers, barriers


def _span(
    g: BaseGeometry,
    row: dict,
    patches: dict[str, list[Patch]],
    next_rows: list[dict],
    slabs: dict[str, BaseGeometry],
    originals: dict[str, list[BaseGeometry]],
    technical: int | None = None,
) -> tuple[int, int] | None:
    tops = {
        p.top
        for p in patches.get(row["slab_view"], [])
        if p.thickness and share(g, p.shape) >= 0.85
    }
    bottom = next(iter(tops)) if len(tops) == 1 else row["top_mm"]
    ceiling = row["vertical_top_mm"] if row["vertical_top_mm"] is not None else technical
    for nxt in next_rows:
        # Несколько корпусов могут иметь один уровень. Следующий этаж не заменяет его.
        if nxt["zone"] == "tower" and nxt["top_mm"] != next_rows[0]["top_mm"]:
            break
        key = nxt["slab_view"]
        contacts = [
            (p.top - p.thickness, share(g, p.shape))
            for p in patches.get(key, [])
            if p.thickness and p.shape.intersects(g)
        ]
        if not contacts and nxt["thickness_mm"]:
            contacts.append((nxt["top_mm"] - nxt["thickness_mm"], share(g, slabs[key])))
        # При стыке двух толщин не заводим весь след внутрь капители.
        # Частичный контакт ограничивает условный верх, но не доказывает опору.
        limits = [z for z, coverage in contacts if coverage > 0.01 and z > bottom]
        if limits:
            top = min(limits)
            if sum(c for z, c in contacts if z == top) >= 0.85:
                return bottom, top
            if _intermediate(nxt) and any(
                min(share(g, h), share(h, g)) >= 0.85 for h in originals[key]
            ):
                return bottom, top
            if ceiling and bottom < ceiling:
                return bottom, min(top, ceiling)
            return None
        if _intermediate(nxt) and share(g, slabs[key]) <= 0.01:
            if any(min(share(g, h), share(h, g)) >= 0.85 for h in originals[key]):
                return bottom, nxt["top_mm"]
            continue
        if technical and _intermediate(row) and nxt["zone"] == "podium" and not _intermediate(nxt):
            # Вне контура перекрытия сквозное сечение на следующем плане
            # продолжается до его верха. В контуре — лишь до низа плиты.
            through = any(
                min(share(g, h), share(h, g)) >= 0.85
                for h in originals.get(nxt["vertical_view"], [])
            )
            fraction = share(g, slabs[key])
            if fraction <= 0.01 and through:
                return bottom, nxt["top_mm"]
            if fraction >= 0.75 and technical > bottom:
                return bottom, technical
        if nxt["zone"] != "tower" or share(g, slabs[key]) > 0.01:
            break
    if ceiling and not technical and ceiling > bottom and bottom != row["top_mm"]:
        return bottom, ceiling
    return None


def _normalize_title(s: str) -> str:
    return s.replace("–", "-").replace(" и схема вертикальных элементов кровли", " кровли")


def _podium_remainder(
    zones: list[Patch], top: int, depth: int, projection: BaseGeometry, others: BaseGeometry
) -> bool:
    """Граница гипотезы — пересечение с планом корпуса. Вне маски ничего не добавляем."""
    seeds = [p for p in zones if p.source == "fill" and p.top == top and p.thickness == depth]
    if not seeds or any(share(p.shape, projection) < 0.98 for p in seeds):
        return False
    if any(
        p.source == "fill"
        and (p.top, p.thickness) != (top, depth)
        and share(p.shape, projection) > 0.02
        for p in zones
    ):
        return False
    rest = [p for p in zones if p.source == "surface" and p.top == top]
    if len(rest) != 1:
        return False
    region = set_precision(projection.difference(others), 0.00001)
    remainder = rest[0]
    shape = remainder.shape.intersection(region)
    if shape.area < 0.001:
        return False
    remainder.shape = remainder.shape.difference(region)
    if not remainder.shape.area:
        zones.remove(remainder)
    zones.append(Patch(shape, top, depth, "remainder_assumed"))
    return True


def _unconfirmed_heights(labels: list[int], quote: str) -> list[int]:
    # В одной строке могут стоять «+5.350», «450 и 750мм» и «-300,350мм».
    # К рамкам относится только перечень толщин капителей, в том числе без пробела до мм.
    match = re.search(r"капител[^;|]*?толщиной\s+([\d,\sи]+)мм\b", quote, re.IGNORECASE)
    sizes = {int(n) for n in re.findall(r"\d+", match[1])} if match else set()
    return sorted(set(labels) - sizes)


def _coverage_note(text: dict, row: dict, probe: dict, zones: list[Patch]) -> None:
    """В заголовке кровли может быть другая отметка, чем у несущей плиты."""
    top = row["top_mm"]
    notes = [
        n
        for n in text["notes"]
        if "плиты покрытий на отм" in n["quote"].casefold() and f"{top / 1000:+.3f}" in n["quote"]
    ]
    if len(notes) != 1 or str(top) not in text["sections"]:
        raise ValueError("unverified_roof")
    note = notes[0]
    thickness = row["thickness_mm"]
    if thickness is None:
        sizes = {z.thickness for z in zones if z.top == top}
        if len(sizes) != 1:
            raise ValueError("ambiguous_roof")
        thickness = sizes.pop()
    if not re.search(rf"-\s*{thickness}\s*мм\b", note["quote"]):
        raise ValueError("roof_thickness_conflict")
    probe["pages"] = sorted({note["page"], *text["sections"][str(top)]})
    probe["notes"].append(note["quote"])
    if any(z.top != top for z in zones):
        probe["notes"].append("Дополнительные отметки плана требуют проверки по сечениям.")


def build(pdf: pymupdf.Document, records: list[dict], data: dict) -> dict[str, dict]:
    pages = {p["page"]: p for p in records}
    site = data["site"]
    text = data["text"]
    views = site["views"]
    rows = sorted(site["levels"], key=lambda r: r["top_mm"])
    probes: dict[str, dict] = {}
    patches: dict[str, list[Patch]] = {}
    reviewed: dict[str, dict[str, BaseGeometry]] = {}
    originals = {k: [geometry([part]) for part in v["verticals_m"]] for k, v in views.items()}
    slabs = {k: geometry(v["slabs_m"]) for k, v in views.items() if v["slabs_m"]}
    counts = Counter(r["slab_view"] for r in rows)
    scan_keys = {r["slab_view"] for r in rows if r["thickness_mm"] is None}
    roofs = {
        r["slab_view"]
        for r in rows
        if r["zone"] == "tower"
        and not r["vertical_view"]
        and "кровли"
        in (pages[int(r["slab_view"].split(".")[0])]["sheet"].get("title") or "").casefold()
    }
    scan_keys.update(roofs)
    scan_keys.update(r["slab_view"] for r in rows if _intermediate(r))
    vertical_rows = [
        r for r in rows if r["vertical_view"] and r["zone"] != "tower" and not r["separate"]
    ]
    base_walls = [r["vertical_view"] for r in vertical_rows if r["zone"] == "underground"][:2]
    boundary = (
        perimeter([originals[k] for k in base_walls], text) if len(set(base_walls)) == 2 else None
    )
    scan_keys.update(
        r["vertical_view"] for r in vertical_rows if r["vertical_view"] != r["slab_view"]
    )
    scan_keys.update(data["overrides"])
    for key in sorted(scan_keys):
        number = key.split(".")[0]
        sheet = pages[int(number)]["sheet"]
        probe = probes[key] = {"notes": [], "pages": []}
        titles = text["titles"].get(number, [])
        title = (sheet.get("title") or "").casefold()

        if key not in data["overrides"] and (
            len(titles) != 1
            or not title
            or _normalize_title(title) not in _normalize_title(titles[0]).split(", ")
        ):
            probe["notes"].append("Нет согласованного штампа распознавания.")
            continue
        if key in roofs and all(r["thickness_mm"] for r in rows if r["slab_view"] == key):
            (roof,) = (r for r in rows if r["slab_view"] == key)
            _coverage_note(text, roof, probe, [])
            continue
        if sheet["mode"] == "revit_raster_tiles" and "parts_m" not in data["overrides"].get(
            key, {}
        ):
            zones, frames, labels, items = _scan(
                pdf, pages, data, key, key not in data["overrides"]
            )
        else:
            zones, frames, labels, items = [], [], [], {}
        probe["labels_mm"] = labels
        if sheet["kind"] == "vertical":
            reviewed[key] = items
            continue
        if counts[key] != 1:
            raise ValueError("repeated_site_slab")
        (row,) = (r for r in rows if r["slab_view"] == key)
        slab = slabs[key]
        if row["zone"] == "underground" and boundary and not row["separate"] and zones:
            aligned = align_edge(slab, boundary, data["frames"][key]["mm_per_pt"])
            if aligned.area > slab.area + 1e-6:
                probe["notes"].append(
                    f"Наружный край условно доведён до контура стен {', '.join(base_walls)}; "
                    "вырезы сохранены."
                )
                slab = slabs[key] = aligned
                probe["pages"].extend(int(k.split(".")[0]) for k in base_walls)
        if key in roofs:
            _coverage_note(text, row, probe, zones)
            probe["notes"].append(row["note"])
        elif key in data["overrides"]:
            zones = _overrides(data, key, slab, row, probe)
            if zones[0].source == "opening":
                patches[key] = zones
                continue
            notes = [
                e["quote"] for e in data["overrides"][key]["evidence"] if e["kind"] == "slab_note"
            ]
            unexpected = [
                mm for mm in set(labels) if not any(re.search(rf"\b{mm}\s*мм", s) for s in notes)
            ]
            if unexpected:
                probe["notes"].append(
                    f"Нет подтверждения в записке: {sorted(unexpected)} мм. Проверить узел."
                )
                frames = [(mm, g) for mm, g in frames if mm not in unexpected]
        elif row["separate"]:
            # Не переносим соседние плиты, повторённые в дополнительном виде.
            notes = [n for n in text["notes"] if "технического подполья" in n["quote"].casefold()]
            zones = [
                z
                for z in zones
                if any(
                    f"{z.top / 1000:+.3f}" in n["quote"]
                    and re.search(rf"-\s*{z.thickness}\s*мм\b", n["quote"])
                    for n in notes
                )
            ]
            probe["pages"] = sorted({n["page"] for n in notes})
            frames = []
            if zones and any(
                z.top == row["top_mm"] and str(z.top) in text["sections"] for z in zones
            ):
                slab = union_all([z.shape for z in zones])
            else:
                continue
        elif row["zone"] == "podium" and "покрытия" in title:
            notes = [
                n
                for n in text["notes"]
                if "плиты покрытий на отм" in n["quote"].casefold()
                and any(f"{z.top / 1000:+.3f}" in n["quote"] for z in zones)
            ]
            if len(notes) != 1 or not any(
                str(z.top) in text["sections"]
                and f"{z.top / 1000:+.3f}" in notes[0]["quote"]
                and re.search(rf"\b{z.thickness}(?!\d)", notes[0]["quote"].split(";")[-1])
                for z in zones
            ):
                raise ValueError("unverified_podium")
            probe["notes"].append(notes[0]["quote"])
            probe["pages"].append(notes[0]["page"])
        if key in roofs or (row["zone"] == "podium" and "покрытия" in title):
            quote = next(q for q in probe["notes"] if "плиты покрытий" in q.casefold())
            unknown = _unconfirmed_heights(labels, quote)
            if unknown:
                sizes = ", ".join(map(str, unknown))
                probe["notes"].append(f"Записка не подтверждает h = {sizes} мм. Проверить узел.")
                frames = [(mm, g) for mm, g in frames if mm not in unknown]
        if not zones:
            continue
        for z in zones:
            for n in text["sections"].get(str(z.top), []):
                if n not in probe["pages"]:
                    probe["pages"].append(n)
        patches[key] = _site_partition(pdf, data, row, slab, zones, frames, probe)
        minimum = None
        if sheet["kind"] == "foundation":
            # В автоматических масках нет details.tags. Оба типа публикации
            # сверяем с исходным PDF в границах именно этого вида.
            frame = Frame(**data["frames"][key])
            tags = slab_tags(_lines_of(pdf[int(number) - 1]), frame.visual_rect(), [])
            top = row["top_mm"]
            if tags and all(t.top and t.top.z_mm == top for t in tags):
                minimum = foundation_depth(text, top, {t.thickness_mm for t in tags}, probe)
        elif _intermediate(row):
            matches = [
                n
                for n in text["notes"]
                if n.get("grid") == row["grid"]
                and "плита технического подполья на отм" in n["quote"].casefold()
            ]
            if (
                len(matches) == 1
                and all(
                    z.thickness == row["thickness_mm"]
                    and str(z.top) in text["sections"]
                    and f"{z.top / 1000:+.3f}" in matches[0]["quote"].replace(",", ".")
                    for z in zones
                )
                and f"{row['top_mm'] / 1000:+.3f}" in matches[0]["quote"].replace(",", ".")
                and re.search(rf"-\s*{row['thickness_mm']}\s*мм\b", matches[0]["quote"])
            ):
                minimum = row["thickness_mm"]
                probe["pages"].append(matches[0]["page"])
                probe["notes"].append(
                    "Перепады по заливке и разрезу. Для остатка условно принят верх из штампа."
                )
            else:
                del patches[key]
                probe["notes"].append(
                    "Перепады технического уровня не подтверждены запиской и разрезом."
                )
        elif "антресол" in title:
            probe["notes"].append(
                "Частичное перекрытие. При общем верхе и разных толщинах в одной "
                "заливке показана условно меньшая толщина."
            )
        elif row["zone"] == "underground":
            minimum = basement_depth(title, text, row["top_mm"], zones, probe)
            if minimum:
                probe["notes"].append(
                    f"Остаток перекрытия условно показан толщиной {minimum} мм по записке и плану."
                )
        if minimum:
            for p in patches[key]:
                if p.source == "surface":
                    p.thickness = minimum
                    p.source = "remainder_assumed"
            if _intermediate(row):
                lines = _lines_of(pdf[int(number) - 1])
                rect = Frame(**data["frames"][key]).visual_rect()
                cuts = section_marks(lines, rect)
                linked = {
                    name: marks
                    for name, marks in cuts.items()
                    if sum(line.inside(rect) and line.text == name for line in lines) == 2
                }
                technical_islands(patches[key], originals[key], linked, probe)
    ceilings = {}
    for i, row in enumerate(rows):
        if not _intermediate(row) or row["slab_view"] not in probes:
            continue
        following = [r for r in rows[i + 1 :] if not r["separate"] and not _intermediate(r)]
        if not following or following[0]["zone"] != "podium":
            continue
        above = following[0]
        roof = above["slab_view"]
        key = row["slab_view"]
        probe = probes[key]
        ceiling = technical_ceiling(row, above, patches.get(roof, []), text, probe)
        if ceiling is None or ceiling <= row["top_mm"]:
            continue
        ceilings[key] = ceiling
        probe["notes"].append(
            f"Условный верх вертикалей под плитой корпуса: {ceiling / 1000:+.3f} м. "
            "Сквозные сечения вне плиты сверены со следующим планом."
        )
        if len(following) < 2 or following[1]["zone"] != "tower":
            continue
        towers = [
            r
            for r in following[1:]
            if r["top_mm"] == following[1]["top_mm"] and r["zone"] == "tower"
        ]
        same = [r["slab_view"] for r in towers if r["grid"] == row["grid"]]
        if len(same) != 1:
            continue
        others = union_all([slabs[r["slab_view"]] for r in towers if r["grid"] != row["grid"]])
        depth = above["top_mm"] - ceiling
        if _podium_remainder(patches[roof], above["top_mm"], depth, slabs[same[0]], others):
            probes[roof]["notes"].append(
                f"К{row['grid']}: в пределах следующего плана {same[0]} "
                f"остаток условно показан толщиной {depth} мм. Проверить границы и капители."
            )
            probes[roof]["pages"] = sorted(
                {*probes[roof]["pages"], *probe["pages"], int(same[0].split(".")[0])}
            )
    # Один и тот же участок покрытия показан и на антресоли, и на общем
    # плане. Сохраняем нижний вид, не поднимаем его повтор до уровня пола.
    for i, r in enumerate(rows):
        k = r["slab_view"]
        if r["separate"] or k not in patches or r["zone"] != "underground":
            continue
        for earlier in rows[:i]:
            base = earlier["slab_view"]
            if earlier["separate"] or base not in patches or earlier["zone"] != "underground":
                continue
            shared = {p.top for p in patches[base] if p.source == "fill"} & {
                p.top for p in patches[k] if p.source == "fill"
            }
            if not shared:
                continue
            # На плане антресоли есть и стены, и рампа под верхней плитой.
            # Их проекция не доказывает, что верхняя плита повторяется.
            walls = originals.get(earlier["vertical_view"], [])
            rings = [
                Polygon(g.exterior)
                for g in walls
                if isinstance(g, Polygon)
                and g.interiors
                and Polygon(g.exterior).area > 0.5 * slabs[k].area
            ]
            interior = union_all(rings) if len(rings) == 1 else Polygon()
            repeat = union_all(
                [p.shape for p in patches[base] if p.top in shared and p.source != "surface"]
            )
            if interior.area:
                repeat = repeat.union(
                    union_all([p.shape for p in patches[base] if p.source == "surface"]).difference(
                        interior
                    )
                )
            if repeat.is_empty:
                continue
            transferred = []
            for z in patches[k]:
                if z.source == "fill" and z.top in shared:
                    # Явная подпись сильнее предположения на той же отметке.
                    # Оставляем участок в составе нижнего плана при его изоляции.
                    for p in patches[base]:
                        if p.top == z.top and p.source in {"surface", "remainder_assumed"}:
                            common = p.shape.intersection(z.shape)
                            if not common.area:
                                continue
                            transferred.append(replace(z, shape=common))
                            p.shape = p.shape.difference(z.shape)
                            z.shape = z.shape.difference(common)
                if z.top in shared or z.source == "surface":
                    mask = (
                        repeat
                        if z.source == "surface"
                        else union_all(
                            [
                                p.shape
                                for p in patches[base]
                                if p.top == z.top and p.source != "surface"
                            ]
                        )
                    )
                    z.shape = set_precision(z.shape.difference(mask), 0.00001)
            patches[base] = [p for p in patches[base] if p.shape.area]
            patches[base].extend(transferred)
            patches[k] = [p for p in patches[k] if p.shape.area]
            probes[k]["notes"].append(
                f"Совпадающие отметки покрытия показаны один раз, на виде {base}."
            )
            probes[base]["notes"].append(
                f"Здесь также показаны пониженные участки покрытия с вида {k}. "
                "При разнесении они перемещаются вместе с антресолью."
            )
            probes[base]["pages"].append(int(k.split(".")[0]))
            if any(p.source == "surface" and p.top in shared for p in patches[base]):
                probes[k]["notes"].append(
                    "Совпадение на участках без толщины принято условно. Проверить границы."
                )
    for k, zones in patches.items():
        probes[k]["patches"] = [z.output() for z in zones]
        if probes[k].get("labels_mm"):
            probes[k]["notes"].append(
                f"Рамок в пробе: {sum(z.source == 'frame' for z in zones)}. "
                f"Подписей h: {len(probes[k]['labels_mm'])}."
            )
    for i, row in enumerate(vertical_rows):
        key = row["vertical_view"]
        next_rows = [r for r in rows if not r["separate"] and r["top_mm"] > row["top_mm"]]
        if not next_rows:
            continue
        probe = probes.setdefault(key, {"notes": [], "pages": []})
        if key in reviewed:
            neighbors, barriers = _adjacent(vertical_rows[:i][::-1], slabs, originals, reviewed)
            ahead, blocked = _adjacent(vertical_rows[i + 1 :], slabs, originals, reviewed)
            neighbors.update(ahead)
            barriers.update(blocked)
            for nxt in next_rows:
                if nxt["top_mm"] != next_rows[0]["top_mm"]:
                    break
                if nxt["zone"] == "tower" and nxt["vertical_view"]:
                    neighbors[nxt["vertical_view"]] = originals[nxt["vertical_view"]]
            # Техническая плита занимает лишь часть пролётов. Для остальных
            # проверяем опору на основном перекрытии. Сквозная колонна требует
            # совпадающего следа на схеме прямо под антресолью.
            stop = next(
                (
                    r["top_mm"]
                    for r in next_rows
                    if r["slab_view"] != r["vertical_view"] or r["zone"] == "tower"
                ),
                next_rows[0]["top_mm"],
            )
            above = union_all([slabs[r["slab_view"]] for r in next_rows if r["top_mm"] <= stop])
            lower = vertical_rows[i - 1]["vertical_view"] if i else None
            continuations = []
            if lower and "антресол" in pages[int(key.split(".")[0])]["sheet"]["title"].casefold():
                continuations = neighbors[lower]
            found = supports(
                reviewed[key],
                originals[key],
                neighbors,
                slabs[row["slab_view"]],
                above,
                text["sizes"],
                data["frames"][key]["mm_per_pt"],
                continuations,
                barriers,
            )
            probe["supports"] = found
            probe["pages"] = sorted(
                {n["page"] for n in text["notes"] if n["quote"].startswith("Колонны")}
            )
            probe["notes"].append(
                f"Повторная обводка PDF: {len(reviewed[key])}. "
                "Проверены опора, соседний вид и сечения записки."
            )
            if row["slab_view"] in patches:
                _podium_columns(pdf, data, row, next_rows, slabs, probe)
        shapes = [*originals[key], *(geometry(s["parts_m"]) for s in probe.get("supports", []))]
        ceiling = ceilings.get(key)
        probe["spans_mm"] = [
            _span(g, row, patches, next_rows, slabs, originals, ceiling) for g in shapes
        ]
    for lower, upper in pairwise(vertical_rows):
        a, b = lower["vertical_view"], upper["vertical_view"]
        if not (
            a in reviewed
            and b in reviewed
            and "антресол" in pages[int(b.split(".")[0])]["sheet"]["title"].casefold()
        ):
            continue
        # Промежуточный план — не сплошное перекрытие. Вне его плиты у двух
        # совпадающих следов общая условная граница, без разрыва на толщину.
        upper_items = [
            *originals[b],
            *(geometry(s["parts_m"]) for s in probes[b]["supports"] if s["kind"] != "unresolved"),
        ]
        lower_items = [*originals[a], *(geometry(s["parts_m"]) for s in probes[a]["supports"])]
        for j, g in enumerate(lower_items):
            if share(g, slabs[upper["slab_view"]]) > 0.01:
                continue
            if not any(min(share(g, h), share(h, g)) >= 0.85 for h in upper_items):
                continue
            span = probes[a]["spans_mm"][j]
            probes[a]["spans_mm"][j] = (span[0] if span else lower["top_mm"], upper["top_mm"])
            if j >= len(originals[a]):
                s = probes[a]["supports"][j - len(originals[a])]
                if s["kind"] == "unresolved" and s["below"] >= 0.85:
                    s["kind"] = (
                        "column"
                        if column_size(g, text["sizes"], data["frames"][a]["mm_per_pt"])
                        else "vertical"
                    )
        probes[a]["notes"].append(
            "Вне плиты антресоли проверено продолжение вертикалей по следующей схеме."
        )
    for row in vertical_rows:
        vertical = probes.get(row["vertical_view"])
        if vertical and (missing := vertical.get("spans_mm", []).count(None)):
            vertical["notes"].append(
                f"Без индивидуальной высоты: {missing} (включая спорные). "
                "Показаны по общей схеме или только следом."
            )
    return probes
