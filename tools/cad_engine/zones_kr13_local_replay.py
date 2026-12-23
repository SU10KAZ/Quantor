"""Local replay: python -B -m tools.cad_engine.zones_kr13_local_replay."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from time import perf_counter

import pymupdf
import shapely as geo
from shapely.geometry import Polygon

from .zones_kr13 import propose
from .zones_kr13_boundaries import Plan, Target, Witness, iou, verify
from .zones_kr13_boundaries_replay import anchors, digest, geometry, split_screen
from .zones_kr13_local import Local, recover, strokes
from .zones_kr13_replay import BASE, load

OUT = BASE.parent / "kr13/06c"


class Compare:
    def __init__(self, old: Target, local: Local) -> None:
        self.old = old
        self.local = local
        scale = old.plan.scale
        self.pdf = Target(
            Plan(scale, local.walls + local.glass, local.doors, (), (), old.plan.ink)
        )
        # Never erase a CAD gap or a nearby unresolved door from the veto list.
        # A duplicate symbol is not a second opening.
        additions = tuple(p for p in local.doors if not old.doors.intersects(p))
        self.new = Target(
            replace(
                old.plan,
                walls=old.plan.walls + local.walls + local.glass,
                doors=old.plan.doors + additions,
            )
        )
        self.bands = [
            (key, geo.union_all(parts).buffer(old.tol))
            for key, parts in [
                ("glass", local.glass),
                ("door", additions),
                ("opaque", local.walls),
            ]
        ]
        self.additions = additions
        self.extra = self.pdf.solid.difference(old.solid.buffer(old.tol))

    def segments(self, poly: Polygon) -> dict[str, float]:
        """Disjoint perimeter lengths in pt, measured after the decision."""
        line = poly.boundary
        rest = line.difference(self.old.wall_band).difference(self.old.door_band)
        out = {"length": line.length, "before_missing": rest.length}
        for key, band in self.bands:
            left = rest.difference(band)
            out[key] = rest.length - left.length
            rest = left
        out["still_missing"] = rest.length
        out["intrusion_fraction"] = (
            poly.buffer(-self.old.tol).intersection(self.extra).area / poly.area
        )
        return out


def draw(
    page: pymupdf.Page, shapes: tuple[Polygon, ...], color: tuple[float, float, float]
) -> None:
    if not shapes:
        return
    layer = page.new_shape()
    for cell in shapes:
        layer.draw_polyline(list(cell.exterior.coords))
    layer.finish(color=color, width=0.8, closePath=False)
    layer.commit()


def main() -> None:
    OUT.mkdir(exist_ok=True, parents=True)
    start = perf_counter()
    idx = json.loads((BASE / "index.json").read_bytes())
    jobs = {j["job"]: j for j in idx["jobs"]}
    src = BASE / "28.pdf"
    revision = digest(src)
    doc = idx["docs"][28]
    if revision != doc["sha"]:
        raise ValueError("wrong revision")
    plans = {}
    sheets = []
    labels = {}
    frames = {}
    stats: Counter[str] = Counter()
    with pymupdf.open(src) as pdf:
        for path in sorted((BASE / "rooms/parts/edge").glob("*.zones")):
            s = load(path, pdf, revision)
            job = jobs[path.stem]
            if s.page != job["page"] or job["r"] != doc["r"] or s.page in plans:
                raise ValueError("wrong plan")
            if any(z.source != "auto" for z in s.zones):
                raise ValueError("protected")
            page = pdf[s.page]
            local = recover(strokes(page, s.mm_pt), s.mm_pt)
            old, frame = geometry(path, s, page, job["dxf"])
            plans[s.page] = Compare(old, local)
            labels[s.page] = anchors(path, s)
            frames[s.page] = {
                **frame,
                "pdf_opaque": len(local.walls),
                "pdf_glass": len(local.glass),
                "pdf_doors": len(local.doors),
                "nonoverlap_doors": len(plans[s.page].additions),
            }
            sheets.append(s)
        ready = perf_counter()
        by_id = {(s.page, z.row.key): z.poly for s in sheets for z in s.zones}
        for s in sheets:
            plan = plans[s.page]
            page = pdf[s.page]
            points = labels[s.page]
            splits = split_screen(plan.new, s, points)
            stats["merged"] += len(splits)
            stats["split_clean"] += sum(not item["reasons"] for item in splits)
            singles = [z.row for z in s.zones if z.apartment and "+" not in z.row.key]
            records = []
            draw(page, plan.local.walls, (0.1, 0.55, 0.85))
            draw(page, plan.local.glass, (0.65, 0.15, 0.8))
            draw(page, plan.local.doors, (0.1, 0.65, 0.25))
            for parity in (None, 0, 1):
                real = parity is None
                rows = s.missing if parity is None else tuple(singles[parity::2])
                keys = {r.key for r in rows}
                blind = replace(
                    s,
                    zones=tuple(z for z in s.zones if z.row.key not in keys),
                    missing=rows,
                )
                nominations, _ = propose(blind, [p for p in sheets if p.page != s.page])
                proposals = {a.key: a for a in nominations}
                for row in rows:
                    candidate = proposals.get(row.key)
                    if real and not candidate:
                        continue
                    pt = candidate.center if candidate else points[row.key]
                    peers = (
                        [
                            Witness(i, k, by_id[i, k], plans[i].old)
                            for i, k in candidate.witnesses
                        ]
                        if candidate
                        else []
                    )
                    before, prev = verify(plan.old, blind, row, pt, peers)
                    independent = plan.pdf.face(pt)
                    updated = [replace(w, target=plans[w.page].new) for w in peers]
                    cell, result = verify(plan.new, blind, row, pt, updated)
                    reasons = set(result["reasons"])
                    if "opening_changed" in prev["reasons"]:
                        reasons.add("previous_opening_conflict")
                    if (
                        independent is not None
                        and cell is not None
                        and iou(independent, cell) < 0.90
                    ):
                        reasons.add("independent_disagreement")
                    mode = "real" if real else "blind"
                    stats[mode] += 1
                    stats[mode + "_before"] += int(before is not None)
                    stats[mode + "_pdf"] += int(independent is not None)
                    stats[mode + "_after"] += int(cell is not None)
                    stats[mode + "_lost"] += int(before is not None and cell is None)
                    stats[mode + "_strict"] += int(not reasons)
                    record: dict[str, object] = {
                        "key": row.key,
                        "mode": mode,
                        "center": pt,
                        "before": before is not None,
                        "pdf_only": independent is not None,
                        "outline": list(cell.exterior.coords)
                        if cell is not None
                        else None,
                        "reasons": sorted(reasons),
                        "supports": result["supports"],
                        "peer_lengths": [plan.segments(w.poly) for w in peers],
                    }
                    # Reference geometry enters only here, after the decision.
                    if not real:
                        ref = by_id[s.page, row.key]
                        record.update(
                            lengths=plan.segments(ref),
                            peer_v1_iou=iou(candidate.outline, ref)
                            if candidate
                            else None,
                            before_iou=iou(before, ref) if before is not None else None,
                            after_iou=iou(cell, ref) if cell is not None else None,
                            pdf_iou=iou(independent, ref)
                            if independent is not None
                            else None,
                        )
                    if cell is not None and before is None:
                        draw(page, (cell,), (0.95, 0.35, 0))
                    if cell is not None and not reasons:
                        draw(page, (cell,), (0.0, 0.32, 0.1))
                        page.draw_circle(pt, 8, color=(0, 0.32, 0.1), width=1)
                    if real:
                        page.draw_circle(
                            pt,
                            8,
                            color=(1, 0, 0) if reasons else (0, 0.55, 0.25),
                            width=1,
                        )
                    records.append(record)
            features = {
                k: [list(p.exterior.coords) for p in polys]
                for k, polys in [
                    ("opaque", plan.local.walls),
                    ("glass", plan.local.glass),
                    ("door", plan.local.doors),
                ]
            }
            report = {
                "review_only": True,
                "visual_pt": features,
                "records": records,
                "splits": splits,
            }
            (OUT / f"page-{s.page}.json").write_text(
                json.dumps(report, indent=2, allow_nan=False), encoding="utf8"
            )
            page.get_pixmap().save(OUT / f"page-{s.page}.png")
        summary = {
            "revision": revision,
            "counts": stats,
            "frames": frames,
            "prepare_s": ready - start,
            "replay_s": perf_counter() - ready,
        }
        (OUT / "summary.json").write_text(
            json.dumps(summary, indent=2), encoding="utf8"
        )
        print(summary)


if __name__ == "__main__":
    main()
