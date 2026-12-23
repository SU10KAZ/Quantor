"""Replay locally with python -B -m tools.cad_engine.zones_kr13_boundaries_replay."""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from collections import Counter
from dataclasses import replace
from math import dist
from pathlib import Path
from time import perf_counter

import pymupdf
from shapely.geometry import LineString, Point, Polygon

from .zones_kr13 import XY, Sheet, propose
from .zones_kr13_boundaries import (
    Ink,
    Plan,
    Target,
    Witness,
    frame_check,
    iou,
    quarter_arc,
    verify,
)
from .zones_kr13_replay import BASE, load

OUT = BASE.parent / "kr13/06b"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def extract(page: pymupdf.Page, scale: float) -> Ink:
    if page.rotation:
        raise ValueError("unregistered PDF rotation")
    lines = []
    arcs = []
    gray = []
    for path in page.get_cdrawings():
        if path["type"] not in ("s", "fs"):
            continue
        items = path["items"]
        segments = [(item[1], item[2]) for item in items if item[0] == "l"]
        if (
            len(segments) >= 5
            and len(segments) == len(items)
            and all(dist(a[1], b[0]) < 0.05 for a, b in itertools.pairwise(segments))
        ):
            coords = [a for a, _ in segments] + [segments[-1][1]]
            if quarter_arc(coords, scale):
                arcs.append(LineString(coords))
                continue
        color = path.get("color")
        for a, b in segments:
            if dist(a, b) < 3:
                continue
            line = LineString([a, b])
            if color and min(color) > 0.3 and max(color) - min(color) < 0.05:
                gray.append(line)
            elif color and max(color) < 0.3:
                lines.append(line)
    dims = tuple(
        Point((x + u) / 2, (y + v) / 2)
        for x, y, u, v, text, *_ in page.get_text("words")
        if re.fullmatch(r"\d{3,5}", text)
    )
    return Ink(tuple(lines), tuple(arcs), tuple(gray), dims)


def geometry(
    path: Path, s: Sheet, page: pymupdf.Page, sha: str
) -> tuple[Target, dict[str, int]]:
    meta = json.loads((BASE / f"{path.stem}.meta").read_bytes())
    raw = json.loads((BASE / f"v131/{path.stem}.json").read_bytes())
    frame = meta["frame"]
    if not (
        digest(BASE / f"{path.stem}.dxf") == sha == meta["dxf"] == raw["dxf_sha256"]
        and frame["confirmed"]
        and frame["units"] == raw["units"] == "mm"
        and frame["mm_per_pdf_point"] == s.mm_pt
        and page.number == s.page
    ):
        raise ValueError("frame provenance mismatch")
    ox, oy = frame["origin_pt"]

    def convert(points: list[XY]) -> list[XY]:
        return [(ox + x / s.mm_pt, oy - y / s.mm_pt) for x, y in points]

    walls = tuple(
        Polygon(
            convert(w["polygon"]["shell"]), [convert(h) for h in w["polygon"]["holes"]]
        )
        for w in raw["constructions"]
    )
    ink = extract(page, s.mm_pt)
    good, total = frame_check(walls, ink)
    doors = []
    gaps = []
    unresolved = []
    for op in raw["openings"]:
        if op["kind"] == "door" and op["status"] == "ok" and op.get("lintel"):
            doors.append(Polygon(convert(op["lintel"])))
        elif op["kind"] == "gap" and op.get("lintel"):
            gaps.append(Polygon(convert(op["lintel"])))
        else:
            unresolved.append(Point(convert([op["center"]])[0]))
    plan = Plan(s.mm_pt, walls, tuple(doors), tuple(gaps), tuple(unresolved), ink)
    target = Target(plan)
    return target, {
        "wall_hits": good,
        "wall_checks": total,
        "walls": len(walls),
        "doors": len(doors),
        "gaps": len(gaps),
        "arcs": len(ink.arcs),
        "faces": len(target.faces),
    }


def anchors(path: Path, s: Sheet) -> dict[str, XY]:
    # Archived room-component proof precedes contour generation. Use only its
    # label location, never its component or the original polygon.
    trace = json.loads(path.with_suffix(".trace").read_bytes())
    points = {}
    for key, pt, _ in trace["proof"]:
        found = [
            c for n, c in s.circles if n == key.rpartition("/")[2] and dist(pt, c) <= 1
        ]
        if len(found) == 1 and key not in points:
            points[key] = found[0]
        else:
            raise ValueError("ambiguous trace")
    return points


def split_screen(
    target: Target, s: Sheet, points: dict[str, XY]
) -> list[dict[str, object]]:
    merged = [z.row for z in s.zones if "+" in z.row.key]
    blind = replace(s, zones=tuple(z for z in s.zones if "+" not in z.row.key))
    results: list[dict[str, object]] = []
    for row in merged:
        keys = row.key.split("+")
        reasons = set()
        if any(z.source != "auto" for z in s.zones):
            reasons.add("protected")
        if len({k.partition("/")[0] for k in keys}) != 1:
            reasons.add("multiple_owners")
        cells: list[Polygon] = []
        for key in keys:
            pt = points[key]
            cell = target.face(pt)
            if cell is None:
                reasons.add("no_closed_cell")
                continue
            if any(cell.equals(other) for other in cells):
                reasons.add("same_cell")
            reasons.update(target.problems(blind, cell, key, pt))
            cells.append(cell)
        if not reasons:
            # A common separating barrier is required, not just distant faces.
            separator = False
            for wall in target.plan.walls:
                # Both cells must touch the same construction, not just two
                # close fragments around an unmodelled void.
                touching = {
                    i
                    for i, c in enumerate(cells)
                    if c.boundary.intersection(wall.buffer(1 / s.mm_pt)).length
                    >= 500 / s.mm_pt
                }
                if len(touching) == len(cells) and all(
                    LineString([points[keys[0]], points[k]]).crosses(wall)
                    for k in keys[1:]
                ):
                    separator = True
                    break
            if not separator:
                reasons.add("no_common_wall")
        results.append(
            {
                "key": row.key,
                "reasons": sorted(reasons),
                "outlines": [] if reasons else [list(c.exterior.coords) for c in cells],
            }
        )
    return results


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    start = perf_counter()
    idx = json.loads((BASE / "index.json").read_bytes())
    jobs = {j["job"]: j for j in idx["jobs"]}
    src = BASE / "28.pdf"
    revision = digest(src)
    doc = idx["docs"][28]
    if revision != doc["sha"]:
        raise ValueError("wrong PDF revision")
    targets = {}
    frames = {}
    sheets = []
    locations = {}
    with pymupdf.open(src) as pdf:
        for path in sorted((BASE / "rooms/parts/edge").glob("*.zones")):
            job = jobs[path.stem]
            s = load(path, pdf, revision)
            if job["page"] != s.page or job["r"] != doc["r"] or s.page in targets:
                raise ValueError("wrong job")
            if any(z.source != "auto" for z in s.zones):
                raise ValueError("protected sheet")
            sheets.append(s)
            targets[s.page], frames[s.page] = geometry(path, s, pdf[s.page], job["dxf"])
            locations[s.page] = anchors(path, s)
        loaded = perf_counter()
        by_id = {(s.page, z.row.key): z.poly for s in sheets for z in s.zones}
        stats: Counter[str] = Counter()
        issues: Counter[str] = Counter()
        for s in sheets:
            target = targets[s.page]
            page = pdf[s.page]
            points = locations[s.page]
            splits = split_screen(target, s, points)
            stats["merged"] += len(splits)
            stats["separable"] += sum(not item["reasons"] for item in splits)
            singles = [z.row for z in s.zones if z.apartment and "+" not in z.row.key]
            records = []
            for parity in (None, 0, 1):
                real = parity is None
                rows = s.missing if parity is None else tuple(singles[parity::2])
                keys = {r.key for r in rows}
                blind = replace(
                    s,
                    zones=tuple(z for z in s.zones if z.row.key not in keys),
                    missing=rows,
                )
                nominations, refused = propose(
                    blind, [p for p in sheets if p.page != s.page]
                )
                proposals = {a.key: a for a in nominations}
                for row in rows:
                    candidate = proposals.get(row.key)
                    if real and not candidate:
                        continue
                    pt = candidate.center if candidate else points[row.key]
                    peers = (
                        [
                            Witness(i, k, by_id[i, k], targets[i])
                            for i, k in candidate.witnesses
                        ]
                        if candidate
                        else []
                    )
                    cell, result = verify(target, blind, row, pt, peers)
                    prefix = "real" if real else "blind"
                    stats[prefix] += 1
                    stats[prefix + "_nominated"] += int(bool(candidate))
                    stats[prefix + "_closed"] += int(cell is not None)
                    stats[prefix + "_retained"] += int(not result["reasons"])
                    record: dict[str, object] = {
                        "key": row.key,
                        "mode": prefix,
                        "center": pt,
                        "refusal": refused.get(row.key),
                        "outline": list(cell.exterior.coords)
                        if cell is not None
                        else None,
                        **result,
                    }
                    # Reference is opened only after the decision. Reproduce v1 IoU
                    # solely as a comparison metric, not to choose target geometry.
                    if not real:
                        ref = by_id[s.page, row.key]
                        record["trace_match"] = dist(points[row.key], pt) <= 1
                        record["reference_iou"] = (
                            iou(cell, ref) if cell is not None else None
                        )
                        if candidate:
                            old = iou(candidate.outline, ref)
                            record["before_iou"] = old
                            if old < 0.90:
                                record["posthoc_original"] = target.evidence(ref)
                                page.draw_polyline(
                                    list(ref.exterior.coords),
                                    color=(0.85, 0, 0),
                                    width=0.9,
                                )
                                for w in peers:
                                    page.draw_polyline(
                                        list(w.poly.exterior.coords),
                                        color=(1, 0.45, 0),
                                        width=0.6,
                                    )
                                if cell is not None:
                                    page.draw_polyline(
                                        list(cell.exterior.coords),
                                        color=(0, 0.6, 0.35),
                                        width=1,
                                    )
                            stats["old_mismatch"] += int(old < 0.90)
                            stats["lost_old_match"] += int(
                                old >= 0.9 and bool(result["reasons"])
                            )
                    else:
                        for reason in result["reasons"]:
                            issues[reason] += 1
                        for w in peers:
                            page.draw_polyline(
                                list(w.poly.exterior.coords),
                                color=(1, 0.45, 0),
                                width=0.8,
                            )
                        if cell is not None:
                            page.draw_polyline(
                                list(cell.exterior.coords),
                                color=(0, 0.6, 0.35),
                                width=1.2,
                            )
                        page.draw_circle(
                            pt,
                            8,
                            color=(1, 0, 0) if result["reasons"] else (0, 0.4, 1),
                            width=1,
                        )
                    records.append(record)
            (OUT / f"page-{s.page}.json").write_text(
                json.dumps(
                    {"records": records, "splits": splits}, indent=2, allow_nan=False
                ),
                encoding="utf8",
            )
            if records:
                for door in target.plan.doors:
                    page.draw_polyline(
                        list(door.exterior.coords), color=(0, 0.3, 1), width=0.6
                    )
                for arc in target.plan.ink.arcs:
                    page.draw_polyline(list(arc.coords), color=(0.7, 0, 0.8), width=0.6)
                page.get_pixmap().save(OUT / f"page-{s.page}.png")
        summary = {
            "revision": revision,
            "frames": frames,
            "counts": stats,
            "real_flags": issues,
            "load_s": loaded - start,
            "replay_with_snapshots_s": perf_counter() - loaded,
        }
        (OUT / "summary.json").write_text(
            json.dumps(summary, indent=2), encoding="utf8"
        )
        print(summary)


if __name__ == "__main__":
    main()
