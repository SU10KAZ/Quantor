"""Build a revision snapshot in an isolated CAD worker from a local run manifest."""

from __future__ import annotations

import hashlib
import itertools
import json
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import NotRequired, TypeAlias, TypedDict

import pymupdf as fitz
from shapely import Geometry, Point, Polygon, union_all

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
        a, b, c, d, e, f = self.inverse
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
    ) -> dict[str, object]:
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
