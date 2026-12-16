"""Ортосверка локальных сцен site_benchmark + site_trials с исходными PDF."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import time
from collections import defaultdict
from itertools import pairwise
from pathlib import Path
from typing import TypedDict
from uuid import NAMESPACE_URL, uuid5

import pymupdf
from cad_monolith.dimension_ticks import controls
from monolith_layers import dimensions
from monolith_site import geometry
from shapely import union_all
from shapely.geometry import Polygon, box
from shapely.geometry.base import BaseGeometry
from site_audit_text import documents, fragment_marks, schedule, special_levels
from site_contacts_check import Page, Part, View
from site_cut import audit_cut
from site_elevation import Profile, Storey, profiles
from site_ortho import (
    Basis,
    Render,
    back,
    compare,
    difference,
    holes,
    projected,
    reverse_edges,
    visual,
)
from site_register import Register
from site_trials import _index

_WALL = {"column", "pillar", "wall", "core_candidate", "vertical"}


class Scene(TypedDict):
    accepted: bool
    revision_id: str
    masks_sha256: str
    levels: list[Storey]
    views: dict[str, View]


def _read(book: Register, path: Path, name: str) -> dict:
    raw = path.read_bytes()
    book.files[name] = hashlib.sha256(raw).hexdigest()
    return json.loads(raw)


def _number(key: str) -> int:
    return int(key.split(".")[0])


def _source(record: Page, page: pymupdf.Page, key: str, vertical: bool) -> BaseGeometry:
    kinds = _WALL if vertical else {"slab", "foundation"}
    return union_all(
        [
            visual(geometry(e["polygons_pt"]), page)
            for e in record["elements"]
            if e["class"] in kinds
            and e["details"].get("view", f"{record['page']}.{e['details'].get('roi')}")
            == key
        ]
    )


def _plan(
    book: Register,
    key: str,
    grid: str,
    page_number: int,
    basis: Basis,
    levels: list[int],
    view: View,
    *,
    source: Page | None = None,
    tone: int | None = None,
    clip: BaseGeometry | None = None,
    window: list[float] | None = None,
) -> None:
    page = book.sheet(page_number)
    k = basis["mm_per_pt"]
    plates = projected(view["slabs_m"], basis, page)
    walls = projected(view["verticals_m"], basis, page)
    if not plates and not walls and not (window or clip is not None):
        book.view(key, page_number, grid, levels)
        book.add(key, "missing_plan", "Вид указан в модели, но все контуры отсутствуют")
        return
    outline = union_all(plates + walls).convex_hull
    # Не сравниваем с соседними секциями и штампами. У фрагмента есть
    # самостоятельная граница; у общего вида оставляем полосу вокруг модели.
    scope = clip if clip is not None else outline.buffer(1000 / k)
    if window:
        x, y, a, b = window
        w, h = page.rect.width, page.rect.height
        frame = box(x * w, y * h, a * w, b * h)
        scope = frame if clip is None else scope.intersection(frame)
    scope = scope.intersection(box(*page.rect))
    if scope.is_empty:
        book.view(key, page_number, grid, levels)
        book.add(key, "outside_view", "Вся проекция за пределами исходного вида")
        return
    crop = scope.buffer(8).intersection(box(*page.rect)).bounds
    book.view(key, page_number, grid, levels, crop)
    book.views[key]["basis"] = basis
    book.views[key]["data"]["pdf_rotation"] = page.rotation
    render = Render.read(page, crop)
    if not plates and not walls:
        book.add(key, "missing_plan", "Вид указан в модели, но все контуры отсутствуют")
    _reverse(book, key, render, plates + walls, scope)
    for role, shapes in (("slab", plates), ("vertical", walls)):
        vertical = role == "vertical"
        merged = union_all(shapes)
        if source:
            original = _source(source, page, key.split(":")[-1], vertical)
            if clip is not None:
                original = original.intersection(clip)
            if not original.is_empty or shapes:
                before, after = holes(original), holes(merged)
                book.views[key]["data"][f"{role}_roundtrip"] = {
                    "source_holes": len(before),
                    "source_hole_area_mm2": round(
                        sum(p.area for p in before) * k * k, 2
                    ),
                    "projected_holes": len(after),
                    "projected_hole_area_mm2": round(
                        sum(p.area for p in after) * k * k, 2
                    ),
                    "net_delta_mm2": round((merged.area - original.area) * k * k, 2),
                }
                if len(before) != len(after):
                    book.add(
                        key,
                        "hole_count",
                        f"Маска: {len(before)}, проекция: {len(after)}",
                        target=role,
                    )
                for change in difference(merged, original, k):
                    book.delta(key, change, role)
                book.checks["mask_roundtrips"] += 1
        if not shapes and not (vertical and tone is not None):
            continue
        overlap = sum(s.area for s in shapes) - merged.area
        if overlap > (25 / k) ** 2:
            book.add(
                key,
                "overlap",
                "Взаимное наложение контуров",
                merged.bounds,
                target=role,
                measurement={"overlap_mm2": round(overlap * k * k, 2)},
            )
        book.layer(key, role, merged)
        metrics, changes = compare(
            render, shapes, scope, k, vertical, tone if vertical else None
        )
        metrics["overlap_mm2"] = round(max(0.0, overlap) * k * k, 2)
        metrics["duplicates"] = len(shapes) - len({s.normalize().wkb for s in shapes})
        book.views[key]["data"][role] = metrics
        book.checks[role] += len(shapes)
        book.checks["fill_checks" if metrics["paint"] is not None else "edge_only"] += 1
        for change in changes:
            book.delta(key, change, role)
    book.checks["plan_views"] += 1


def _reverse(
    book: Register,
    key: str,
    render: Render,
    shapes: list[BaseGeometry],
    scope: BaseGeometry,
) -> None:
    view = book.views[key]
    page = book.sheet(view["page"])
    crop = pymupdf.Rect(view["bounds_pt"]) * page.derotation_matrix
    ticks = controls(page, (crop.x0, crop.y0, crop.x1, crop.y1), bold_ticks=True)
    matrix = page.rotation_matrix
    bars = [d.visual(matrix) for d in dimensions(ticks, view["basis"]["mm_per_pt"])]
    missing = reverse_edges(render, shapes, scope, bars=bars)
    view["data"]["pdf_edge_regions"] = len(missing)
    if bars:
        view["data"]["dimensions_pt"] = [[*d.segment, d.value] for d in bars]
    for delta in missing:
        book.delta(key, delta, "pdf")


def _contact(
    book: Register,
    key: str,
    basis: Basis,
    walls: list[Part],
    slab: list[Part],
    target: str,
    levels: list[int],
) -> None:
    """Выход за край с учётом отверстий. Не дополняет плиту под колонной."""
    page = book.sheet(_number(key.split(":")[-1]))
    if not slab:
        return
    base = geometry(slab)
    allowed = base.buffer(0.025)
    for i, part in enumerate(walls):
        foot = geometry([part])
        book.checks["contacts"] += 1
        outside = foot.difference(allowed)
        if outside.area <= 1e-8:
            continue
        shape = back(outside, basis, page)
        ratio = foot.difference(base).area / foot.area
        book.add(
            key,
            "detached" if foot.distance(base) > 0.025 else "edge",
            f"След {i + 1}: за пределами плиты {ratio:.1%}, выход более 25 мм",
            shape.bounds,
            target=f"{target} / {i + 1}",
            levels=levels,
            measurement={
                "outside_fraction": round(ratio, 6),
                "gap_mm": round(foot.distance(base) * 1000, 2),
                "tolerance_mm": 25,
            },
        )
        book.layer(key, "outside", shape)


def _crosscheck(book: Register, passport: dict, key: str, row: Storey) -> None:
    n = _number(row["slab_view"])
    match = re.search(r"\bэтаж\s+(\d+)$", row["label"], re.IGNORECASE)
    if not match:
        return
    floor = int(match[1])
    for check in passport["checks"].get(str(n), []):
        if check.get("floor") != floor or check["status"] == "context":
            continue
        book.checks["ocr_facts"] += 1
        for field in ("top_mm", "thickness_mm"):
            expected = check.get(field)
            value = row["top_mm"] if field == "top_mm" else row["thickness_mm"]
            if expected is not None and value is not None and value != expected:
                book.add(
                    key,
                    "ocr_conflict",
                    f"{row['label']}: в тексте PDF {check['page']} — {expected} мм, в модели {value} мм",
                    target=f"{field} / {floor} / {check['region_id']}",
                    levels=[row["top_mm"]],
                    measurement={
                        "expected": expected,
                        "observed": value,
                        "delta": value - expected,
                        "unit": "mm",
                    },
                )


def _scene(
    book: Register,
    grid: str,
    scene: Scene,
    frames: dict[str, Basis],
    pages: dict[int, Page],
    passport: dict,
    review: dict | None = None,
    *,
    scope: set[str] | None = None,
) -> None:
    if (
        scene["accepted"] is not False
        or scene["masks_sha256"] != book.masks
        or scene["revision_id"] != str(uuid5(NAMESPACE_URL, book.digest))
    ):
        raise ValueError("different_scene")
    views, rows = scene["views"], scene["levels"]
    targets: dict[str, list[int]] = defaultdict(list)
    for row in rows:
        for ref in {row["slab_view"], row["vertical_view"]}:
            if ref:
                targets[ref].append(row["top_mm"])
    if targets.keys() != views.keys():
        raise ValueError("unreferenced_view")
    # Тот же путь используется при локальной перепроверке site_repair.
    by_page: dict[int, list[dict]] = defaultdict(list)
    for section in passport.get("sections", []):
        cut = section.get("cut")
        if isinstance(cut, dict) and cut.get("grid") == grid:
            by_page[section["target"]].append(cut)
    for number, cuts in by_page.items():
        if len(cuts) != 1:
            book.checks["unregistered_cuts"] += 1
            continue
        checks = profiles(book.sheet(number), {r["top_mm"] for r in rows})
        audit_cut(book, grid, number, cuts[0], checks, rows, views)
    for ref, view in views.items():
        if scope is not None and ref not in scope:
            continue
        key = f"{grid}:{ref}"
        n = _number(ref)
        origin = frames[ref]
        evidence = review["evidence"][ref] if review else {}
        _plan(
            book,
            key,
            grid,
            n,
            origin,
            targets[ref],
            view,
            source=None if review else pages[n],
            tone=evidence.get("gray") if evidence.get("source") == "legend" else None,
            window=origin.get("bounds"),
        )
        for i, component in enumerate(evidence.get("other_contours", [])):
            if not component["inside_hull"]:
                book.checks["outside_scope"] += 1
                if component.get("separate_slab"):
                    shape = back(geometry(component["parts_m"]), origin, book.sheet(n))
                    book.layer(key, "held", shape)
                    book.add(
                        key,
                        "island",
                        "Соседняя секция: проверить отдельно, не переносить толщину",
                        shape.bounds,
                        target=f"part/{i}",
                    )
                continue
            shape = back(geometry(component["parts_m"]), origin, book.sheet(n))
            book.layer(key, "held", shape)
            book.add(
                key,
                "island",
                "Отдельная заливка внутри плана",
                shape.bounds,
                target=f"part/{i}",
            )
        if review and ref in review["hole_review"]:
            holes = review["hole_review"][ref]
            book.views[key]["data"]["holes"] = holes
            actual = sum(len(part) - 1 for part in view["slabs_m"])
            if actual != evidence["holes"]:
                book.add(
                    key,
                    "hole_count",
                    f"При извлечении вырезов: {evidence['holes']}, в проекции: {actual}",
                    measurement={
                        "expected": evidence["holes"],
                        "observed": actual,
                        "unit": "pcs",
                    },
                )
                continue
            for category, indices in holes.items():
                book.checks[f"holes_{category}"] += len(indices)
            rings = [r for part in view["slabs_m"] for r in part[1:]]
            for category in ("unresolved", "vertical_match", "conflict"):
                for index in holes[category]:
                    ring = Polygon(rings[index])
                    shape = back(ring, origin, book.sheet(n))
                    book.add(
                        key,
                        category,
                        f"Вырез {index + 1}",
                        shape.bounds,
                        target=f"hole/{index}",
                    )
    links: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for i, row in enumerate(rows):
        slab, wall, top = row["slab_view"], row["vertical_view"], row["top_mm"]
        key = f"{grid}:{slab}"
        if scope is None or slab in scope:
            _crosscheck(book, passport, key, row)
            book.checks["levels"] += 1
            if row["thickness_mm"] is None:
                book.add(
                    key, "no_thickness", "Показана только поверхность", levels=[top]
                )
        if not wall:
            continue
        links[slab, wall, "below"].append(top)
        end = row["vertical_top_mm"]
        if end is None:
            if scope is not None and wall not in scope:
                continue
            why = ""
            if review:
                block = next(
                    (
                        h
                        for h in review["held"]
                        if h.get("after_floor") == int(row["label"].split()[-1])
                    ),
                    None,
                )
                if block and block["reason"] == "intermediate_level":
                    why = f" · промежуточный уровень: {block['pages'] or block['other_marks_mm']}"
                elif block:
                    why = " · соседняя поверхность без толщины"
            book.add(
                f"{grid}:{wall}",
                "no_height",
                row["label"] + why,
                levels=[top],
                target=str(top),
            )
            continue
        upper = rows[i + 1] if i + 1 < len(rows) else None
        if (
            not upper
            or not upper["thickness_mm"]
            or not row["thickness_mm"]
            or (end <= top or end != upper["top_mm"] - upper["thickness_mm"])
        ):
            if scope is not None and wall not in scope:
                raise ValueError("invalid_neighbor_height")
            book.add(
                f"{grid}:{wall}",
                "height",
                f"Недопустимый верх {end} мм",
                levels=[top],
                target=str(top),
            )
            continue
        links[upper["slab_view"], wall, "above"].append(top)
    for (slab, wall, side), tops in links.items():
        if scope is not None and slab not in scope:
            continue
        _contact(
            book,
            f"{grid}:{slab}",
            frames[slab],
            views[wall]["verticals_m"],
            views[slab]["slabs_m"],
            f"{side} / {wall}",
            tops,
        )


def _details(
    book: Register,
    data: dict,
    layers: dict,
    pages: dict[int, Page],
    levels: dict[str, list[Storey]],
) -> None:
    for grid, views in data["grids"].items():
        for row in views:
            ref, top = row["view"], row["top_mm"]
            key = f"detail/{grid}:{ref}"
            _plan(
                book,
                key,
                grid,
                _number(ref),
                row["frame"],
                [top],
                row["geometry"],
                source=pages[_number(ref)],
            )
            levels[grid].append(
                Storey(
                    slab_view=ref,
                    vertical_view=None,
                    label=row["label"],
                    top_mm=top,
                    thickness_mm=row["thickness_mm"],
                    vertical_top_mm=None,
                )
            )
            if row["held_mark_mm"] is not None:
                book.add(
                    key, "unassigned", f"Выноска {row['held_mark_mm']} мм без области"
                )
    plans = {p["page"]: p for p in data["zone_candidates"]}
    for zone in layers["zones"]:
        n = zone["page"]
        plan = plans[n]
        grid = plan["grid"]
        key = f"local/{grid}:{n}.1"
        basis: Basis = {
            "size_pt": plan["size_pt"],
            "mm_per_pt": plan["mm_per_pt"],
            "rotation": plan["rotation"],
            "offset_mm": (0, 0),
        }
        tops = [p["top_mm"] for p in zone["patches"]]
        for item in zone.get("series", []):
            tops.append(item["top_mm"])
            levels[grid].append(
                Storey(
                    slab_view=f"{n}.1",
                    vertical_view=None,
                    label=f"Этаж {item['floor']}",
                    top_mm=item["top_mm"],
                    thickness_mm=item["thickness_mm"],
                    vertical_top_mm=None,
                )
            )
        if tops:
            _plan(
                book,
                key,
                grid,
                n,
                basis,
                tops,
                {"slabs_m": zone["slab_m"], "verticals_m": []},
            )
        else:
            book.view(key, n, grid, [])
        for patch in zone["patches"]:
            shape = back(geometry(patch["parts_m"]), basis, book.sheet(n))
            candidates = [
                el
                for el in pages[n]["elements"]
                if el["class"] == "zone"
                and el["details"].get("labels") == [patch["index"]]
                and el["details"].get("state") == "candidate"
            ]
            if len(candidates) == 1:
                original = visual(geometry(candidates[0]["polygons_pt"]), book.sheet(n))
                for delta in difference(shape, original, basis["mm_per_pt"]):
                    book.delta(key, delta, f"patch/{patch['index']}", [patch["top_mm"]])
                book.checks["mask_roundtrips"] += 1
            else:
                book.add(
                    key,
                    "unassigned",
                    "Неоднозначная область выноски",
                    shape.bounds,
                    levels=[patch["top_mm"]],
                    target=f"patch/{patch['index']}",
                )
            book.layer(key, "patch", shape)
            book.checks["patches"] += 1
        for held in zone["held"]:
            idx = held.get("element")
            bounds = None
            if idx is not None:
                raw = pages[n]["elements"][idx]["polygons_pt"]
                if raw:
                    shape = visual(geometry(raw), book.sheet(n))
                    bounds = shape.bounds
                    book.layer(key, "held", shape)
            book.add(key, "unassigned", held["reason"], bounds, target=f"element/{idx}")


def _fragments(
    book: Register, report: dict, layers: dict, pages: dict[int, Page]
) -> None:
    groups = {tuple(g["pages"]): g for g in report["fragment_alignment"]}
    for group in groups.values():
        if "held" in group:
            n = group["pages"][0]
            key = f"fragment:{n}.1"
            book.view(key, n, "fragment", [])
            book.add(key, "fragment", f"{group['pages']}: {group['held']}")
    for trial in layers["fragments"]:
        group = groups[tuple(trial["pages"])]
        if "held" in group or trial["accepted"] is not False:
            raise ValueError("unverified_fragment")
        surfaces = {s["page"]: s for s in trial["surfaces"]}
        for i, frame in enumerate(group["transforms"]):
            n = frame["page"]
            page = book.sheet(n)
            scale = pages[n]["scale"]
            k = scale and scale.get("mm_per_pt")
            if not isinstance(k, (int, float)):
                raise TypeError("missing_scale")
            basis: Basis = {
                "size_pt": (page.rect.width, page.rect.height),
                "rotation": 0,
                "mm_per_pt": k,
                "offset_mm": frame["offset_mm"],
            }
            refs = {
                e["details"].get("view")
                for e in pages[n]["elements"]
                if e["class"] in {"foundation", "slab", "vertical"}
            }
            if len(refs) != 1:
                raise ValueError("ambiguous_layer")
            key = f"fragment:{refs.pop()}"
            top = group["tops_mm"][i]
            slab = trial["layers"][i] if i != 1 else []
            walls = trial["layers"][1]
            clip = back(box(*trial["bounds"]), basis, page)
            _plan(
                book,
                key,
                "fragment",
                n,
                basis,
                [top],
                {"slabs_m": slab, "verticals_m": walls if i == 1 else []},
                source=pages[n],
                clip=clip,
            )
            if i == 1:
                book.add(key, "no_height", "Проверяются следы в диапазоне осей")
                continue
            _contact(book, key, basis, walls, slab, str(trial["pages"][1]), [top])
            surface = surfaces[n]
            restored = [
                part for patch in surface["patches"] for part in patch["parts_m"]
            ] + surface["surface_m"]
            original = geometry(slab)
            assembled = geometry(restored)
            if (
                assembled.symmetric_difference(original).area > 1e-8
                or sum(geometry([part]).area for part in restored) - assembled.area
                > 1e-8
            ):
                book.add(
                    key,
                    "partition",
                    "Разбиение по толщине не воспроизводит исходную плиту",
                    clip.bounds,
                )
            for patch in surface["patches"]:
                book.layer(key, "patch", back(geometry(patch["parts_m"]), basis, page))
                book.checks["patches"] += 1
            for index, part in enumerate(surfaces[n]["surface_m"]):
                shape = back(geometry([part]), basis, page)
                book.layer(key, "held", shape)
                book.add(
                    key,
                    "partial_depth",
                    "Без локальной марки",
                    shape.bounds,
                    target=str(index),
                )


def _sections(
    book: Register,
    passport: dict,
    grids: dict[str, list[Storey]],
    review: dict,
    *,
    section_pages: set[int] | None = None,
) -> None:
    indexed = {s["target"]: s for s in passport["sections"]}
    candidates: dict[str, set[int]] = defaultdict(set)
    for section in passport["sections"]:
        cut = section.get("cut")
        if isinstance(cut, dict) and isinstance(cut.get("grid"), str):
            candidates[cut["grid"]].add(section["target"])
    if "pairs" in grids:
        candidates["pairs"].update(int(n) for n in review["section_levels"])
    if any(grid.isdecimal() for grid in grids):
        candidates_pdf = (
            sorted(section_pages)
            if section_pages is not None
            else range(1, len(book.pdf) + 1)
        )
        for n in candidates_pdf:
            if str(n) in passport["plans"]:
                continue
            text = book.sheet(n).get_text()
            if not re.search(
                r"^Разрез(?:ы)?\s+[А-Я\d]+[-–][А-Я\d]+", text, re.MULTILINE
            ):
                continue
            names = set(re.findall(r"^Корпус[ \t]+(\d+)[ \t]*$", text, re.MULTILINE))
            if len(names) == 1:
                candidates[names.pop()].add(n)
    for grid, rows in grids.items():
        matched: set[int] = set()
        known = {row["top_mm"] for row in rows}
        for n in sorted(candidates[grid]):
            page = book.sheet(n)
            if n in indexed:
                book.sources[n] = [indexed[n]]
            checks = profiles(page, known)
            if grid == "pairs":
                checks = [p for p in checks if len(p.floors) >= 3]
            if not checks:
                continue
            key = f"section/{grid}:{n}"
            book.view(
                key,
                n,
                grid,
                sorted(
                    z
                    for z in known
                    if any(min(p.anchors) <= z <= max(p.anchors) for p in checks)
                ),
            )
            book.checks["sections"] += 1
            book.views[key]["data"]["section_mode"] = "z_only"
            book.views[key]["data"]["profiles"] = [
                {
                    "anchors": p.anchors,
                    "residual_pt": {
                        z: round(p.y(z) - y, 3) for z, y in p.anchors.items()
                    },
                    "floors": p.floors,
                    "origin": p.origin,
                    "pt_per_mm": p.slope,
                    "x": [p.left, p.right],
                }
                for p in checks
            ]
            special_levels(book, key, rows)
            for index, profile in enumerate(checks):
                for row in rows:
                    z = row["top_mm"]
                    changes = profile.check(row)
                    for delta in changes:
                        if delta.kind != "unmarked_z":
                            book.delta(
                                key, delta, f"{row['slab_view']} / {index} / {z}", [z]
                            )
                    if not min(profile.anchors) <= z <= max(profile.anchors):
                        continue
                    if z in profile.anchors:
                        matched.add(z)
                        book.checks["profile_hits"] += 1
                    y = profile.y(z)
                    bottom = profile.y(z - (row["thickness_mm"] or 0))
                    book.layer(
                        key,
                        "slab",
                        box(profile.left, y, profile.right, max(y + 0.3, bottom)),
                    )
                    end = row["vertical_top_mm"]
                    if end is not None:
                        book.layer(
                            key,
                            "vertical",
                            box(profile.left, profile.y(end), profile.left + 2, y),
                        )
            if grid == "pairs":
                _chains(
                    book,
                    key,
                    review["section_chains"].get(str(n), []),
                    [row for row in rows if row["vertical_view"]],
                    checks,
                )
        book.checks["section_levels"] += len(matched)
        book.checks["z_targets"] += len(known)
        for row in rows:
            z = row["top_mm"]
            if z in matched:
                continue
            for key, view in book.views.items():
                if view["grid"] in (grid, "roof") and key.endswith(
                    ":" + row["slab_view"]
                ):
                    book.add(
                        key,
                        "no_section",
                        f"Нет привязки {z} мм к разрезу",
                        levels=[z],
                        target=str(z),
                    )
                    break


def _chains(
    book: Register,
    key: str,
    chains: list[dict],
    rows: list[Storey],
    checks: list[Profile],
) -> None:
    book.views[key]["data"]["chains"] = chains
    by_z: dict[int, list[dict]] = defaultdict(list)
    for chain in chains:
        by_z[chain["mark_mm"]].append(chain)
    for lo, hi in pairwise(rows):
        z = lo["top_mm"]
        if z not in by_z:
            continue
        values = {
            c["short_mm"]
            for c in by_z[z]
            if c["short_mm"] + c["long_mm"] == hi["top_mm"] - z
        }
        if not values:
            continue
        if len(values) == 1 and hi["thickness_mm"] in values:
            continue
        bounds = [p.region(z) for p in checks if z in p.anchors]
        book.add(
            key,
            "chain_conflict" if len(values) > 1 else "chain_plan",
            f"{lo['label']} → {hi['label']}: цепочки "
            + "; ".join(
                f"{c['short_mm']} + {c['long_mm']} мм (X={c['x_pt']} pt)"
                for c in sorted(by_z[z], key=lambda c: c["x_pt"])
                if c["short_mm"] + c["long_mm"] == hi["top_mm"] - z
            )
            + f"; верхняя плита {hi['thickness_mm'] or '—'} мм",
            (
                min(b[0] for b in bounds),
                min(b[1] for b in bounds),
                max(b[2] for b in bounds),
                max(b[3] for b in bounds),
            )
            if bounds
            else None,
            levels=[z, hi["top_mm"]],
            target=f"{lo['slab_view']} / {z}",
        )


def _axis_review(book: Register, passport: dict) -> None:
    """Привязки вне сцены остаются на своём листе, без проекции по гипотезе."""
    for grid, network in passport.get("axis_networks", {}).items():
        ref = network["reference"]
        for view in network["isolated"]:
            key = f"axes/{grid}:{view}"
            book.view(key, _number(view), grid, [])
            paths = network.get("alternatives_mm", {}).get(view, {})
            text = f"Вид {view} вне сборки. Опора {ref}."
            for via, (dx, dy) in sorted(paths.items()):
                text += f" Через {via}: ΔX {dx:.1f}, ΔY {dy:.1f} мм."
            if view in network.get("conflicting_alternatives", []):
                book.add(key, "axis_conflict", text + " Сдвиги расходятся.", target=ref)
            else:
                book.add(key, "axis_isolated", text, target=ref)
        for edge in network["edges"]:
            a, b = edge["source"], edge["target"]
            book.checks["axis_pairs"] += 1
            if not edge["issues"]:
                continue
            key = f"{grid}:{b}"
            if key not in book.views:
                key = f"axes/{grid}:{b}"
            if key not in book.views:
                book.view(key, _number(b), grid, [])
            issues = edge["issues"]
            gap = all(reason.endswith(": мало общих осей") for reason in issues)
            text = f"{a} → {b}: " + "; ".join(issues)
            if edge.get("closure_mm") is not None:
                x, y = edge["closure_mm"]
                text += f". Невязка через {ref}: X {x:.1f}, Y {y:.1f} мм"
            book.add(
                key, "axis_gap" if gap else "axis_conflict", text, target=f"{a} → {b}"
            )


def audit(book: Register, base: Path, trial: Path, raw: Path) -> None:
    report = _read(book, base / "report.json", "report")
    passport = _read(book, base / "passport.json", "passport")
    frames = _read(book, base / "frames.json", "frames")
    scenes = _read(book, base / "scenes.json", "scenes")
    if (base / "recovery.json").exists():
        _read(book, base / "recovery.json", "recovery")
    masks = _read(book, raw, "masks")
    if (
        report["accepted"] is not False
        or any(
            d["pdf"] != book.digest or d["masks"] != book.masks
            for d in (frames, report)
        )
        or book.files["masks"] != book.masks
        or passport["masks_sha256"] != book.masks
        or passport["pdf_revision"] != str(uuid5(NAMESPACE_URL, book.digest))
    ):
        raise ValueError("different_revision")
    pages = {p["page"]: p for p in masks.get("document", masks)["pages"]}
    grids: dict[str, list[Storey]] = defaultdict(list)
    review = {}
    for grid, scene in scenes.items():
        _scene(book, grid, scene, frames["views"], pages, passport)
        grids[grid].extend(scene["levels"])
    _axis_review(book, passport)
    if (base / "pairs.json").exists():
        request = _read(book, base / "pairs.json", "pairs")
        review = _read(book, trial / "pairs/review.json", "pair_review")
        models = _read(book, trial / "pairs/scenes.json", "pair_scenes")
        if (
            request["pdf"] != book.digest
            or request["masks_sha256"] != book.masks
            or request["accepted"] is not False
            or review["accepted"] is not False
            or review["pairs_sha256"] != book.files["pairs"]
        ):
            raise ValueError("different_pairs")
        for grid, scene in models.items():
            _scene(book, grid, scene, request["views"], pages, passport, review)
            schedule(book, request, scene, passport)
            grids[grid].extend(scene["levels"])
        for ref, roofs in review.get("roofs", {}).items():
            for i, roof in enumerate(roofs):
                _plan(
                    book,
                    f"roof/{i}:{ref}",
                    "roof",
                    _number(ref),
                    request["views"][ref],
                    [roof["top_mm"]],
                    {"slabs_m": roof["parts_m"], "verticals_m": []},
                )
                grids["pairs"].append(
                    Storey(
                        slab_view=ref,
                        vertical_view=None,
                        label="Покрытие",
                        top_mm=roof["top_mm"],
                        thickness_mm=roof["thickness_mm"],
                        vertical_top_mm=None,
                    )
                )
    if (base / "details.json").exists() or any(
        "held" not in g for g in report["fragment_alignment"]
    ):
        layers = _read(book, trial / "layers.json", "layers")
        if (
            layers["pdf"] != book.digest
            or layers["masks"] != book.masks
            or layers["accepted"] is not False
        ):
            raise ValueError("different_layers")
        if (base / "details.json").exists():
            details = _read(book, base / "details.json", "details")
            if details["accepted"] is not False or details["masks"] != book.masks:
                raise ValueError("different_details")
            _details(book, details, layers, pages, grids)
        _fragments(book, report, layers, pages)
        fragment_marks(book, passport)
    elif report["fragment_alignment"]:
        _fragments(book, report, {"fragments": []}, pages)
    _sections(book, passport, grids, review)
    recovered: set[int] = set()
    if (trial / "fragments.json").exists():
        fragments = _read(book, trial / "fragments.json", "fragments")
        if (
            fragments["version"] != "site.fragments.v1"
            or fragments["accepted"] is not False
            or fragments["pdf"] != book.digest
            or fragments["masks"] != book.masks
        ):
            raise ValueError("different_fragments")
        for name, views in fragments["pages"].items():
            n = int(name)
            page = book.sheet(n)
            for i, item in enumerate(views):
                key = f"fragment/local:{n}.{i + 1}"
                book.view(key, n, "", [])
                k = item["scale"]["local_mm_per_pt"]
                contours = item["contours"]
                book.views[key]["data"]["titles"] = [item["title"]]
                for contour in contours:
                    shape = visual(geometry(contour["parts_pt"]), page)
                    role = "vertical" if item["vertical"] else "slab"
                    if not k or contour["source"] not in ("legend", "paired_labels"):
                        role = "held"
                    book.layer(key, role, shape)
                if contours:
                    recovered.add(n)
                scale = f"{k:.5f} мм/pt" if k else "масштаб не подтверждён"
                book.add(
                    key,
                    "fragment",
                    f"{item['title']} · {scale} · "
                    f"контуров на проверку: {len(contours)}. Без объединения и высот.",
                )
    documents(
        book,
        passport,
        review,
        {n for n, p in pages.items() if p["elements"]},
        recovered,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("benchmark", type=Path)
    parser.add_argument("trials", type=Path)
    parser.add_argument("--pdfs", type=Path, nargs="+", required=True)
    parser.add_argument("--cases", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--include-pdf",
        action="store_true",
        help="Скопировать исходные PDF в частный каталог сверки",
    )
    args = parser.parse_args()
    start = time.perf_counter()
    pdfs = _index(args.pdfs)
    masks = _index([p / "masks.json" for p in args.cases])
    index = json.loads((args.trials / "index.json").read_bytes())
    if index["accepted"] is not False or not index["cases"]:
        raise ValueError("not_a_trial")
    if set(index["cases"]) != {
        p.parent.name for p in args.benchmark.glob("*/report.json")
    }:
        raise ValueError("incomplete_trial")
    args.out.mkdir()
    results = {}
    for name, case in index["cases"].items():
        digest, snapshot = case["pdf"], case["masks"]
        if (
            not re.fullmatch(r"[1-9]\d*", name)
            or digest not in pdfs
            or snapshot not in masks
        ):
            raise ValueError(f"missing_source: {name}")
        with pymupdf.open(pdfs[digest]) as pdf:
            directory = args.out / name
            book = Register(pdf, digest, snapshot, directory)
            before = time.perf_counter()
            audit(book, args.benchmark / name, args.trials / name, masks[snapshot])
            results[name] = book.result()
            (directory / "contours.json").write_text(
                json.dumps(results[name], ensure_ascii=False, allow_nan=False),
                encoding="utf-8",
            )
            checked = time.perf_counter()
            book.render_pages()
            results[name]["timings_ms"] = {
                "checks_and_contours": round(1000 * (checked - before), 2),
                "png": round(1000 * (time.perf_counter() - checked), 2),
            }
            if args.include_pdf:
                shutil.copyfile(pdfs[digest], directory / "source.pdf")
                results[name]["original"] = f"{name}/source.pdf"
            print(name, book.checks, len(book.issues), flush=True)
    elapsed = round(1000 * (time.perf_counter() - start), 2)
    data = {
        "version": "site.audit.v1",
        "accepted": False,
        "cases": results,
        "elapsed_ms": elapsed,
    }
    text = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    (args.out / "register.json").write_text(text, encoding="utf-8")
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    (args.out / "audit.html").write_text(
        template.replace("__REGISTER__", text.replace("<", "\\u003c")), encoding="utf-8"
    )
    print(elapsed)


if __name__ == "__main__":
    main()
