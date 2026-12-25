"""Пробные перепады и захватки. Только в CAD-worker по исходному PDF и срезу."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from typing import TypedDict

import pymupdf
from cad_monolith.geometry_source import probe
from monolith_site import Frame, geometry, parts
from shapely import Point, Polygon, union_all
from shapely.geometry.base import BaseGeometry
from site_contacts_check import Alignment, Element, Page, Part, fragment
from site_sections import Word, paired_depths


class ZonePlan(TypedDict):
    page: int
    grid: str
    marks: list[int]
    series: list[tuple[int, int]]
    rotation: int
    size_pt: tuple[float, float]
    mm_per_pt: float


class Stack(Alignment):
    tops_mm: list[int]


class Patch(TypedDict):
    parts_m: list[Part]
    top_mm: int
    thickness_mm: int
    index: int


def _words(page: pymupdf.Page) -> list[Word]:
    return [
        ((x + u) / 2, (y + v) / 2, text)
        for x, y, u, v, text, *_ in page.get_text("words")
    ]


def _disjoint(items: list[Patch]) -> tuple[list[Patch], list[int]]:
    """Не вырезать один спорный слой из другого. Исключить обе стороны конфликта."""
    shapes = [geometry(p["parts_m"]) for p in items]
    bad: set[int] = set()
    cuts: dict[int, list[BaseGeometry]] = {}
    for i, shape in enumerate(shapes):
        for j in range(i):
            other = shapes[j]
            overlap = shape.intersection(other)
            if not overlap.area:
                continue
            # Погрешность записи координат PDF: полоска не шире 0,01 мм
            # у обеих границ остаётся поверхностью, без назначения толщины.
            if overlap.area <= 1e-6 * min(shape.area, other.area) and all(
                s.boundary.buffer(1e-5).covers(overlap) for s in (shape, other)
            ):
                cuts.setdefault(i, []).append(other)
                cuts.setdefault(j, []).append(shape)
            else:
                bad.update((i, j))
    return (
        [
            {**p, "parts_m": parts(shapes[i].difference(union_all(cuts[i])))}
            if i in cuts
            else p
            for i, p in enumerate(items)
            if i not in bad
        ],
        [items[i]["index"] for i in sorted(bad)],
    )


def _roundoff(source: BaseGeometry, projected: BaseGeometry) -> Polygon:
    """Сбой арифметики переноса: меняется только оболочка, кольца остаются дословно."""
    if (
        not isinstance(source, Polygon)
        or not source.is_valid
        or not isinstance(projected, Polygon)
        or len(source.interiors) != len(projected.interiors)
    ):
        raise ValueError("invalid_zone_projection")
    shell = Polygon(projected.exterior).buffer(1e-12, join_style=2)
    if not isinstance(shell, Polygon) or shell.is_empty or shell.interiors:
        raise ValueError("changed_shell")
    result = Polygon(shell.exterior, projected.interiors)
    if (
        not result.is_valid
        or abs(result.area - projected.area) > 1e-9
        or result.exterior.hausdorff_distance(projected.exterior) > 1e-9
    ):
        raise ValueError("changed_zone")
    return result


def _zone(
    zone: Element,
    labels: list[Element],
    tags: list[object],
    base: BaseGeometry,
    marks: list[int],
    words: list[Word],
    frame: Frame,
    retry: bool = False,
) -> Patch:
    data = zone["details"]
    keys = data.get("labels")
    if data.get("state") != "candidate" or not isinstance(keys, list) or len(keys) != 1:
        raise ValueError("ambiguous_labels")
    index = keys[0]
    if (
        type(index) is not int
        or not 0 <= index < len(labels)
        or len(tags) != len(labels)
    ):
        raise ValueError("invalid_index")
    tag, label = tags[index], labels[index]
    text = label["details"]
    depth, tops = text.get("mm"), text.get("tops")
    if (
        not isinstance(tag, dict)
        or tag.get("lines") != []
        or type(tag.get("zone")) is not int
        or tag.get("tops") != tops
        or tag.get("mm") != depth
        or text.get("state") != "inside"
        or type(depth) is not int
        or data.get("mm") != depth
        or not isinstance(tops, list)
        or len(tops) != 1
        or not isinstance(tops[0], str)
        or not re.fullmatch(r"[+−-]\d{1,3}[.,]\d{3}", tops[0])
    ):
        raise ValueError("no_direct_label")
    top = int(tops[0].translate(str.maketrans("−", "-", ".,")))
    shape = geometry(zone["polygons_pt"])
    if top not in marks or shape.difference(base).area > 1e-6:
        raise ValueError("outside_slab_or_title")
    centers = [
        i
        for i, el in enumerate(labels)
        if shape.covers(geometry(el["polygons_pt"]).centroid)
    ]
    pairs = paired_depths(words, shape, frame.rotation)
    if centers != [index] or pairs != [(top, depth)]:
        raise ValueError("pdf_label_mismatch")
    projected = frame.project(shape, raw=True)
    if not projected.is_valid:
        if not retry:
            raise ValueError("invalid_zone_projection")
        projected = _roundoff(shape, projected)
    return {
        "index": index,
        "top_mm": top,
        "thickness_mm": depth,
        "parts_m": parts(projected),
    }


def _series(
    plan: ZonePlan,
    labels: list[Element],
    tags: list[object],
    base: BaseGeometry,
    words: list[Word],
) -> list[dict[str, int]]:
    """Малая спорная компонента остаётся на проверке, без пробивки плиты."""
    series = plan["series"]
    if not series or len(labels) != 1 or len(tags) != 1:
        return []
    label = labels[0]
    mm = label["details"].get("mm")
    if (
        type(mm) is not int
        or label["details"].get("state") != "inside"
        or tags[0]
        != {"lines": [], "mm": mm, "zone": None, "tops": label["details"].get("tops")}
    ):
        return []
    center = geometry(label["polygons_pt"]).centroid
    rotation = plan["rotation"]
    if paired_depths(words, base, rotation) != [(series[0][1], mm)]:
        return []
    x, y = center.x, center.y
    for _, mark in series:
        hits = []
        for a, b, text in words:
            dx, dy = (y - b, a - x) if rotation == 90 else (a - x, b - y)
            if abs(dx) > 3 or not -18 <= dy <= -6 or not base.covers(Point(a, b)):
                continue
            if re.fullmatch(r"[+−-]\d{1,3}[.,]\d{3}", text):
                hits.append((a, b, int(text.translate(str.maketrans("−", "-", ".,")))))
        if len(hits) != 1 or hits[0][2] != mark:
            return []
        x, y, _ = hits[0]
    return [{"floor": f, "top_mm": z, "thickness_mm": mm} for f, z in series]


def zones(
    page: pymupdf.Page,
    data: Page,
    plan: ZonePlan,
    *,
    retry: frozenset[int] = frozenset(),
) -> dict[str, object]:
    size = plan["size_pt"]
    if (
        page.rotation != plan["rotation"]
        or page.rotation not in (0, 90)
        or any(abs(a - b) > 0.01 for a, b in zip(size, page.rect.br, strict=True))
        or not 0 < plan["mm_per_pt"] <= 500
    ):
        raise ValueError("invalid_page")
    frame = Frame(size, (0, 0), plan["mm_per_pt"], [0, 0, 1, 1], page.rotation)
    (slab,) = [e for e in data["elements"] if e["class"] == "slab"]
    base = geometry(slab["polygons_pt"])
    labels = [e for e in data["elements"] if e["class"] == "depth_label"]
    tags = slab["details"].get("tags")
    if not isinstance(tags, list):
        raise TypeError("missing_tags")
    words = _words(page)
    items = []
    held = []
    for i, el in enumerate(data["elements"]):
        # Участок толщины движка уже подписан и посчитан: слои собираются из зон человека.
        if "plate_mm" in el["details"]:
            continue
        if el["class"] in {"review", "unresolved_zone", "foundation"}:
            held.append(
                {"element": i, "reason": el["details"].get("reason") or el["class"]}
            )
            continue
        if el["class"] != "zone":
            continue
        try:
            items.append(
                _zone(el, labels, tags, base, plan["marks"], words, frame, i in retry)
            )
        except ValueError as exc:
            held.append({"element": i, "reason": str(exc)})
    valid, conflicts = _disjoint(items)
    projected = frame.project(base, raw=True)
    if not projected.is_valid:
        raise ValueError("invalid_base_projection")
    return {
        "page": data["page"],
        "grid": plan["grid"],
        "slab_m": parts(projected),
        "labels": paired_depths(words, base, page.rotation),
        "series": _series(plan, labels, tags, base, words),
        "patches": valid,
        "overlapping_labels": conflicts,
        "held": held,
    }


def _painted(
    page: pymupdf.Page, frame: Frame, z: int, clipped: BaseGeometry
) -> list[Patch]:
    source = probe(page, tuple(page.rect))
    if source.tile_count or source.unsupported or source.invalid_light_fills:
        raise ValueError("ambiguous_fill")
    words = _words(page)
    patches: list[Patch] = []
    for i, item in enumerate(source.paints):
        if not 205 <= item.gray <= 243:
            continue
        labels = set(paired_depths(words, item.shape, page.rotation))
        if len(labels) != 1:
            continue
        top, depth = labels.pop()
        if top != z:
            continue
        shape = frame.project(item.shape, raw=True).intersection(clipped)
        if shape.area > 1e-8:
            patches.append(
                {
                    "index": i,
                    "top_mm": z,
                    "thickness_mm": depth,
                    "parts_m": parts(shape),
                }
            )
    return patches


def stack(
    pdf: pymupdf.Document, group: Stack, pages: dict[int, Page]
) -> dict[str, object]:
    trial = fragment(group, pages)
    bottom, start, top = group["tops_mm"]
    if not bottom == start < top:
        raise ValueError("invalid_levels")
    layers = trial["layers"]
    if not isinstance(layers, list):
        raise TypeError("invalid_layers")
    surfaces = []
    for i in (0, 2):
        transform = group["transforms"][i]
        n = transform["page"]
        page, scale = pdf[n - 1], pages[n]["scale"]
        k = scale and scale.get("mm_per_pt")
        if page.rotation or not isinstance(k, (float, int)) or not math.isfinite(k):
            raise ValueError("invalid_scale")
        frame = Frame(
            (page.rect.width, page.rect.height),
            transform["offset_mm"],
            k,
            [0, 0, 1, 1],
            0,
        )
        base = geometry(layers[i])
        patches, conflicts = _disjoint(_painted(page, frame, group["tops_mm"][i], base))
        solids = [geometry(p["parts_m"]) for p in patches]
        covered = union_all(solids)
        remaining = parts(base.difference(covered))
        layers_m = solids + ([geometry(remaining)] if remaining else [])
        if (
            abs(sum(s.area for s in layers_m) - base.area) > 1e-8
            or base.symmetric_difference(union_all(layers_m)).area > 1e-8
        ):
            raise ValueError("invalid_partition")
        surfaces.append(
            {
                "page": n,
                "top_mm": group["tops_mm"][i],
                "patches": patches,
                "surface_m": remaining,
                "overlapping_paints": conflicts,
            }
        )
    trial["surfaces"] = surfaces
    return trial


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("masks", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    run(args.pdf, args.masks, args.report, args.report.with_name("layers.json"))


def run(source: Path, mask_path: Path, report_path: Path, target: Path) -> None:
    report = json.loads(report_path.read_bytes())
    raw = mask_path.read_bytes()
    with source.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if (
        report["accepted"] is not False
        or digest != report["pdf"]
        or hashlib.sha256(raw).hexdigest() != report["masks"]
    ):
        raise ValueError("different_input")
    masks = json.loads(raw)
    doc = masks.get("document", masks)
    pages = {p["page"]: p for p in doc["pages"]}
    zone_rows = []
    stacks = []
    with pymupdf.open(source) as pdf:
        if "document" in masks:
            details = json.loads(report_path.with_name("details.json").read_bytes())
            if details["accepted"] is not False or details["masks"] != report["masks"]:
                raise ValueError("different_details")
            for plan in details["zone_candidates"]:
                n = plan["page"]
                try:
                    zone_rows.append(zones(pdf[n - 1], pages[n], plan))
                except ValueError as exc:
                    zone_rows.append(
                        {"page": n, "patches": [], "held": [{"reason": str(exc)}]}
                    )
        for group in report["fragment_alignment"]:
            if "held" not in group:
                stacks.append(stack(pdf, group, pages))
    with target.open("x", encoding="utf-8") as out:
        json.dump(
            {
                "accepted": False,
                "pdf": digest,
                "masks": report["masks"],
                "zones": zone_rows,
                "fragments": stacks,
            },
            out,
            allow_nan=False,
        )


if __name__ == "__main__":
    main()
