"""Recheck the sealed local KR13/08 sample. Never merge A and B."""

import hashlib
import json
from collections import Counter
from dataclasses import asdict
from itertools import combinations
from math import fsum, isclose, ulp
from pathlib import Path
from typing import NotRequired, TypedDict

from outline_quantity_audit import Balance, combine, finite, positive, valid
from shapely import MultiPolygon, Polygon, union_all
from shapely.affinity import affine_transform
from shapely.errors import ShapelyError

ROOT = Path("private/cad-outline")
BASE = ROOT / "recheck/kr13/08"
OUT = BASE.parent / "12c"
BOOKS = ("341-3", "342-2", "346-1", "346-2")
VERTICAL = {"wall", "column", "pillar", "core", "vertical"}
type Rings = list[list[list[tuple[float, float]]]]
type Report = dict[str, object]


class Local(TypedDict):
    poly_pt: list[tuple[float, float]]
    t_local_mm: float
    t_zone_mm: float
    area_m2: float


class Details(TypedDict, total=False):
    area_gross_m2: float
    area_net_m2: float
    local_thickenings: list[Local]
    zone: str
    other_zone: Report
    view: str
    kind: str
    t_mm: float


Element = TypedDict(
    "Element",
    {
        "id": str,
        "class": str,
        "details": NotRequired[Details],
        "area_pt2": float,
        "polygons_pt": Rings,
        "polygons_mm": NotRequired[Rings],
    },
)


class Scale(TypedDict):
    status: str
    mm_per_pt: float
    file_sha256: str


class Page(TypedDict):
    page: int
    scale: Scale
    elements: list[Element]
    status: str


class Floor(TypedDict):
    grid: str
    floor: int
    view: str
    thickness_mm: float
    top_mm: float
    vertical_top_mm: float | None
    area_m2: float
    volume_m3: float


class Vertical(TypedDict):
    id: str
    polygons_m: Rings


class Preview(TypedDict):
    floors: list[Floor]
    shapes_m: dict[str, Rings]
    verticals_m: dict[str, list[Vertical]]
    total_m3: float
    by_grid_m3: dict[str, float]
    source_sha256: str
    snapshot_sha256: str
    accepted: bool


def shape(rings: Rings) -> MultiPolygon:
    return MultiPolygon([Polygon(p[0], p[1:]) for p in rings])


def areas(g: MultiPolygon) -> list[float]:
    groups = sorted(
        (
            len(p.interiors),
            p.area,
            Polygon(p.exterior).area,
            *sorted(Polygon(h).area for h in p.interiors),
        )
        for p in g.geoms
    )
    return [area for group in groups for area in group[1:]]


def inverse_error(pt: MultiPolygon, metric: MultiPolygon, factor: float) -> float | None:
    """Area spectrum only, not a geometry or registration check."""
    if not valid(pt) or not valid(metric) or not positive(factor):
        return None
    if sorted(len(p.interiors) for p in pt.geoms) != sorted(len(p.interiors) for p in metric.geoms):
        return None
    back = affine_transform(metric, [1 / factor, 0, 0, 1 / factor, 0, 0])
    if not isinstance(back, MultiPolygon) or not valid(back):
        return None
    return max(
        max(abs(b / a / factor**2 - 1), abs(c / a - 1))
        for a, b, c in zip(areas(pt), areas(metric), areas(back), strict=True)
    )


def consistent_layout(pairs: list[tuple[MultiPolygon, MultiPolygon]], factor: float) -> bool:
    """One common signed axis permutation + translation, not a trusted global frame."""
    if not pairs or not positive(factor) or any(not valid(a) or not valid(b) for a, b in pairs):
        return False
    first, target = pairs[0]
    for sx in (factor, -factor):
        for sy in (factor, -factor):
            for matrix in ([sx, 0.0, 0.0, sy], [0.0, sx, sy, 0.0]):
                base = affine_transform(first, [*matrix, 0, 0])
                shift = [target.bounds[i] - base.bounds[i] for i in (0, 1)]
                magnitude = max(1.0, *map(abs, (*base.bounds, *target.bounds, *shift)))
                tolerance = 32 * ulp(magnitude)
                if tolerance > 1e-8:
                    continue
                if all(
                    affine_transform(a, [*matrix, *shift])
                    .normalize()
                    .equals_exact(b.normalize(), tolerance)
                    for a, b in pairs
                ):
                    return True
    return False


def projection(g: MultiPolygon, k: float) -> Balance:
    """Shell includes interiors, but NOT notches already absent from the outer path."""
    factor = (k / 1000) ** 2
    shells = fsum(Polygon(p.exterior).area for p in g.geoms)
    rings = fsum(Polygon(h).area for p in g.geoms for h in p.interiors)
    if not isclose(shells - rings, g.area, rel_tol=1e-10):
        raise ValueError("shell_balance")
    return Balance(shells * factor, rings * factor, 0, g.area * factor)


def inspect_page(page: Page, counts: Counter[str]) -> Report:
    try:
        return _inspect_page(page, counts)
    except (TypeError, KeyError, AttributeError, IndexError, ArithmeticError, ShapelyError) as exc:
        raise ValueError("malformed_page") from exc


def _inspect_page(page: Page, counts: Counter[str]) -> Report:
    if len(page["elements"]) > 4096:
        raise ValueError("page_budget")
    rows = sorted(page["elements"], key=lambda e: e["id"])
    k = page["scale"]["mm_per_pt"] if page["scale"]["status"] == "confirmed" else None
    geoms = {e["id"]: shape(e["polygons_pt"]) for e in rows}
    if len(geoms) != len(rows):
        raise ValueError("duplicate_source")
    slabs = {e["id"]: geoms[e["id"]] for e in rows if e["class"] == "slab"}
    if len(slabs) > 64:
        raise ValueError("slab_budget")
    records: dict[str, Report] = {}
    for e in rows:
        ref, kind, info = e["id"], e["class"], e.get("details", Details())
        g = geoms[ref]
        counts[kind] += 1
        row: Report = {
            "class": kind,
            "view": info.get("view"),
            "projection_m2": None,
            "confirmed_m3": None,
            "reason": "candidate_no_verified_scope_z",
            "xy_check": "area_only_no_registration",
        }
        records[ref] = row
        if kind == "slab_hole":
            category = info.get("kind", "unspecified")
            counts[category] += 1
            row.update(owner=info.get("zone"), kind=category, adjacent=info.get("other_zone"))
            if info.get("other_zone"):
                counts["adjacent"] += 1
        if "polygons_mm" in e:
            mm = shape(e["polygons_mm"])
            counts["invalid_mm"] += int(not valid(mm))
            err = inverse_error(g, mm, k) if k is not None else None
            row["serialized_mm_relative_error"] = err
            counts["serialized_checked"] += int(err is not None)
            counts["serialized_area_drift"] += int(err is not None and err > 1e-8)
        else:
            counts["missing_mm"] += 1
        if not valid(g) or k is None or not positive(k):
            problem = "invalid_pt" if not valid(g) else "scale"
            counts[problem] += 1
            row["reason"] = problem
            continue
        local = affine_transform(g, [k, 0, 0, -k, 0, 0])
        error = inverse_error(g, local, k) if isinstance(local, MultiPolygon) else None
        row["local_relative_error"] = error
        if error is None or error > 1e-8:
            row["reason"] = "local_roundtrip"
            counts["local_roundtrip"] += 1
            continue
        counts["projection"] += 1
        balance = projection(g, k)
        row["projection_m2"] = asdict(balance)
        row["delta_pt2"] = g.area - e["area_pt2"]
        if kind == "slab_hole":
            owner = info.get("zone")
            targets = [slabs[owner]] if owner in slabs else list(slabs.values())
            if len(targets) != 1 or not valid(targets[0]) or (owner and owner not in slabs):
                relation = "owner_unknown"
            elif any(g.equals(Polygon(h)) for p in targets[0].geoms for h in p.interiors):
                relation = "already_ring"
            elif g.intersection(targets[0]).area > 0:
                relation = "material_overlap"
            elif g.boundary.intersection(targets[0].boundary).length > 0:
                relation = "edge_contact"
            else:
                relation = "unmatched"
            counts[relation] += 1
            row["relation"] = relation
        if kind == "slab":
            t = info.get("t_mm")
            if "area_net_m2" in info:
                row["delta_net_m2"] = balance.net - info["area_net_m2"]
            if "area_gross_m2" in info:
                row["shell_minus_reported_gross_m2"] = balance.gross - info["area_gross_m2"]
            row["conditional_base_m3"] = (
                balance.net * t / 1000 if t is not None and positive(t) else None
            )
            zones = info.get("local_thickenings", [])
            if len(zones) > 64:
                raise ValueError("local_budget")
            footprints = [Polygon(z["poly_pt"]) for z in zones]
            additions: list[Report] = []
            increments: list[float] = []
            for i, (z, xy) in enumerate(zip(zones, footprints, strict=True)):
                counts["local"] += 1
                area = xy.area * (k / 1000) ** 2 if valid(xy) else None
                reason = None
                if area is None or not g.covers(xy):
                    reason = "outside_or_invalid"
                elif (
                    t is None
                    or not positive(t)
                    or not positive(z["t_zone_mm"])
                    or not positive(z["t_local_mm"])
                    or t != z["t_zone_mm"]
                    or z["t_local_mm"] <= t
                ):
                    reason = "depth"
                elif any(
                    not valid(b) or b.relate_pattern(xy, "2********")
                    for j, b in enumerate(footprints)
                    if i != j
                ):
                    reason = "overlap"
                counts["local_" + (reason or "conditional")] += 1
                increment = None
                if reason is None and area is not None:
                    increment = area * (z["t_local_mm"] - z["t_zone_mm"]) / 1000
                    increments.append(increment)
                additions.append(
                    {
                        "index": i,
                        "area_m2": area,
                        "reason": reason,
                        "delta_m2": area - z["area_m2"] if area is not None else None,
                        "conditional_increment_m3": increment,
                    }
                )
            row["local"] = additions
            # Only the listed shell and explicit local records; not the pre-notch gross.
            if (
                t is not None
                and positive(t)
                and "local_thickenings" in info
                and len(increments) == len(zones)
            ):
                extra = fsum(increments)
                row["conditional_listed_m3"] = asdict(
                    Balance(
                        balance.gross * t / 1000,
                        balance.cuts * t / 1000,
                        extra,
                        balance.net * t / 1000 + extra,
                    )
                )
            row["base_reason"] = None if row["conditional_base_m3"] else "no_zone_thickness"
            row["notches"] = [
                cut["id"]
                for cut in rows
                if cut["class"] == "slab_hole"
                and cut.get("details", Details()).get("kind") == "notch"
                and cut.get("details", Details()).get("zone") == ref
            ]
            row["gross_before_notches_m2"] = None
            row["gross_reason"] = "no_independent_pre_cut_boundary"
    collisions = []
    for a, b in combinations(sorted(slabs), 2):
        if valid(slabs[a]) and valid(slabs[b]) and slabs[a].relate_pattern(slabs[b], "2********"):
            collisions.append((a, b))
    counts["zone_overlaps"] += len(collisions)
    return {"elements": records, "zone_overlaps": collisions, "status": page["status"], "k": k}


def preview_check(api: Preview, pages: list[Page]) -> Report:
    """Arithmetic of preview instances only; no assertion of a repeat schedule."""
    try:
        return _preview_check(api, pages)
    except (TypeError, KeyError, AttributeError, IndexError, ArithmeticError, ShapelyError) as exc:
        raise ValueError("malformed_preview") from exc


def _preview_check(api: Preview, pages: list[Page]) -> Report:
    if len(api["floors"]) > 128:
        raise ValueError("preview_budget")
    for level in api["floors"]:
        top, depth, link = level["top_mm"], level["thickness_mm"], level["vertical_top_mm"]
        if (
            type(level["floor"]) is not int
            or not level["grid"]
            or not level["view"]
            or not finite(top)
            or not positive(depth)
            or not finite(top - depth)
            or top - depth >= top
            or (link is not None and (not finite(link) or link <= top))
        ):
            raise ValueError("preview_interval")
    index = {(f["grid"], f["floor"]): f for f in api["floors"]}
    if api["accepted"] is not False or len(index) != len(api["floors"]) or not index:
        raise ValueError("unexpected_preview")
    previous: dict[str, float] = {}
    for (grid, _), level in sorted(index.items()):
        if grid in previous and level["top_mm"] - level["thickness_mm"] <= previous[grid]:
            raise ValueError("duplicate_or_overlapping_level")
        previous[grid] = level["top_mm"]
    floors: list[Report] = []
    balances: list[Balance] = []
    for (grid, number), f in sorted(index.items()):
        view = f["view"]
        (page,) = [p for p in pages if p["page"] == int(view.split(".")[0])]
        elements = [e for e in page["elements"] if e.get("details", Details()).get("view") == view]
        (slab,) = [e for e in elements if e["class"] == "slab"]
        g = shape(slab["polygons_pt"])
        scale = page["scale"]
        k = scale["mm_per_pt"]
        if scale["status"] != "confirmed" or not positive(k) or not positive(f["thickness_mm"]):
            raise ValueError("scale_or_depth")
        candidate = shape(api["shapes_m"][view])
        err = inverse_error(g, candidate, k / 1000)
        if err is None or err > 1e-8:
            raise ValueError("preview_slab")
        xy = projection(g, k)
        h = f["thickness_mm"] / 1000
        volume = Balance(xy.gross * h, xy.cuts * h, 0, xy.net * h)
        balances.append(volume)
        source = {e["id"]: shape(e["polygons_pt"]) for e in elements if e["class"] in VERTICAL}
        exported = {v["id"]: shape(v["polygons_m"]) for v in api["verticals_m"][view]}
        if (
            len(exported) != len(api["verticals_m"][view])
            or exported.keys() != source.keys()
            or len(source) != sum(e["class"] in VERTICAL for e in elements)
            or len(source) > 128
        ):
            raise ValueError("vertical_composition")
        if not consistent_layout(
            [(g, candidate), *((v, exported[r]) for r, v in source.items())], k / 1000
        ):
            raise ValueError("relative_layout")
        vertical_errors = {
            ref: inverse_error(v, exported[ref], k / 1000) for ref, v in source.items()
        }
        height = None
        target = index.get((grid, number + 1))
        if target is not None:
            bottom = target["top_mm"] - target["thickness_mm"]
            height = (bottom - f["top_mm"]) / 1000
            if not positive(height) or bottom != f["vertical_top_mm"]:
                raise ValueError("link")
        elif f["vertical_top_mm"] is not None:
            raise ValueError("gap")
        footprint = union_all(list(source.values()))
        area = footprint.area * (k / 1000) ** 2
        overlap = (fsum(v.area for v in source.values()) - footprint.area) * (k / 1000) ** 2
        reasons = []
        if height is None:
            reasons.append("no_next_level")
        if not source or any(v is None or v > 1e-8 for v in vertical_errors.values()):
            reasons.append("vertical_transfer")
        if overlap > 1e-9:
            reasons.append("vertical_overlap")
        vertical_balance = None
        components: dict[str, Balance] = {}
        if not reasons and height is not None:
            for ref, v in source.items():
                p = projection(v, k)
                components[ref] = Balance(p.gross * height, p.cuts * height, 0, p.net * height)
            vertical_balance = combine(list(components.values()))
            if not isclose(vertical_balance.net, area * height, rel_tol=1e-10):
                raise ValueError("vertical_balance")
        floors.append(
            {
                "grid": grid,
                "floor": number,
                "view": view,
                "slab": slab["id"],
                "shell_balance_m3": asdict(volume),
                "inverse_relative": err,
                "xy_check": "area_and_relative_layout_no_registration",
                "delta_area_m2": xy.net - f["area_m2"],
                "delta_m3": volume.net - f["volume_m3"],
                "vertical_inverse": vertical_errors,
                "vertical_components_m3": {ref: asdict(v) for ref, v in components.items()}
                if components
                else None,
                "vertical_shell_m3": asdict(vertical_balance) if vertical_balance else None,
                "conditional_frame_m3": (
                    asdict(combine([volume, vertical_balance])) if vertical_balance else None
                ),
                "vertical_union_m2": area,
                "vertical_overlap_m2": overlap,
                "conditional_height_m": height,
                "conditional_vertical_m3": area * height
                if not reasons and height is not None
                else None,
                "vertical_holds": reasons,
                "confirmed_m3": None,
                "reason": "unverified_repeat_and_z",
            }
        )
    total = combine(balances)
    (only_grid,) = {key[0] for key in index}
    return {
        "floors": floors,
        "preview_slab_arithmetic_m3": asdict(total),
        "delta_grid_m3": total.net - api["by_grid_m3"][only_grid],
        "delta_total_m3": total.net - api["total_m3"],
        "confirmed_m3": None,
        "reason": "unverified_composition",
    }


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sample(tag: str) -> Report:
    hashes: dict[str, str] = {}

    def digest(path: Path) -> str:
        hashes[path.as_posix()] = value = sha(path)
        return value

    books: dict[str, Report] = {}
    for book in BOOKS:
        variant = "volume-candidate-1" if book == "342-2" and tag == "b1" else "release-1"
        folder = ROOT / "recheck/real-quality" / variant / book
        pdf = ROOT / "release-1216" / book / "source.pdf"
        api_path = BASE / f"{tag}-{book[:3]}.json"
        mask_path = BASE / f"masks-{tag}-{book}.json"
        job_path = BASE / f"job-{tag}-{book}.json"
        for file in (api_path, job_path, folder / "stats.json", BASE / "audit.json"):
            digest(file)
        api = json.loads(api_path.read_bytes())
        masks = json.loads(mask_path.read_bytes())
        job = json.loads(job_path.read_bytes())
        stats = json.loads((folder / "stats.json").read_bytes())
        raw = json.loads((folder / "result.json").read_bytes())
        (src,) = [s for s in api["sources"] if s["filename"] == pdf.parent.name + ".pdf"]
        (artifact,) = [a for a in job["artifacts"] if a["name"] == "monolith_pages.json"]
        pdf_hash = digest(pdf)
        snapshot = digest(mask_path)
        pages: list[Page] = masks["pages"]
        original: list[Page] = raw["pages"]
        if not (
            pdf_hash
            == stats["sha"]
            == raw["source"]["pdf_sha256"]
            == masks["source"]["pdf_sha256"]
            == json.loads((BASE / "audit.json").read_bytes())["pdf"][book]
            and digest(folder / "result.json") == stats["result"]
            and snapshot == artifact["sha256"] == src["sha256"]
            and [p["page"] for p in pages]
            == stats["selected"]
            == masks["source"]["pages"]
            == [s["page_index"] for s in src["sheets"]]
        ):
            raise ValueError("provenance")
        counts: Counter[str] = Counter()
        for p, q in zip(pages, original, strict=True):
            if p["page"] != q["page"] or p["scale"] != q["scale"]:
                raise ValueError("sheet")
            if p["scale"]["status"] == "confirmed":
                (path,) = folder.glob(f"scales/p{p['page']:04d}*scale.json")
                if digest(path) != p["scale"]["file_sha256"]:
                    raise ValueError("scale_file")
            before = {e["id"]: e for e in q["elements"]}
            counts["removed"] += len(before) - len(p["elements"])
            for e in p["elements"]:
                prev = before[e["id"]]
                if any(e.get(k) != prev.get(k) for k in ("class", "polygons_pt", "polygons_mm")):
                    raise ValueError("mask_change")
        audit = {p["page"]: inspect_page(p, counts) for p in pages}
        preview: Preview | None = api["preview"]
        levels = None
        if preview and preview["source_sha256"] == pdf_hash:
            if preview["snapshot_sha256"] != snapshot:
                raise ValueError("snapshot")
            levels = preview_check(preview, pages)
        books[book] = {
            "pdf": pdf_hash,
            "mask": snapshot,
            "pages": audit,
            "counts": dict(counts),
            "preview": levels,
            "confirmed_m3": None,
            "reason": "candidate_only" if levels else "no_bound_levels",
        }
        print(tag, book, dict(counts))
    if any(sha(Path(path)) != value for path, value in hashes.items()):
        raise ValueError("changed_input")
    return {"sha256": hashes, "books": books}


if __name__ == "__main__":
    report = {tag: sample(tag) for tag in ("a1", "b1")}
    OUT.mkdir(exist_ok=True)
    (OUT / "audit.json").write_text(
        json.dumps(report, sort_keys=True, allow_nan=False, indent=2), encoding="utf8"
    )
