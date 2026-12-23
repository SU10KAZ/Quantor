"""Local read-only replay: python -B -m tools.cad_engine.zones_kr13_replay."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path
from time import perf_counter

import pymupdf
from shapely.geometry import Polygon

from .zones_kr13 import Proposal, Row, Sheet, Zone, audit, propose
from .zones_mark_audit import ZONES_SCHEMA, _detect_marks, _zone_polygon

BASE = Path("private/cad-outline/recheck/masonry-real")
OUT = BASE.parent / "kr13/06"


def load(path: Path, pdf: pymupdf.Document, revision: str) -> Sheet:
    size, doc = json.loads(path.read_bytes())
    page = pdf[doc["page_index"]]
    w, h = page.rect.width, page.rect.height
    if doc["schema"] != ZONES_SCHEMA or size != [w, h]:
        raise ValueError("wrong sheet or schema")
    digits, explicit = _detect_marks(page)
    trace = json.loads(path.with_suffix(".trace").read_bytes())
    quality = json.loads(path.with_suffix(".quality").read_bytes())
    zones: list[Zone] = []
    for z, status in zip(doc["zones"], quality, strict=True):
        if z["kind"] not in ("room_apartment", "room_mop"):
            continue
        poly = _zone_polygon(z, w, h)
        if poly is None:
            raise ValueError("invalid zone")
        # Only these archived generator outputs have known auto provenance.
        source = z.get("source", "auto")
        if z.get("finish_template_id") or z.get("accepted_at"):
            source = "human"
        zones.append(
            Zone(
                Row(z["room_mark"], z["name"], z["expl_area_m2"]),
                poly,
                z["apartment_no"] if z["kind"] == "room_apartment" else None,
                source,
                status,
            )
        )
    keys = {z.row.key for z in zones if z.apartment is None}
    mop = []
    for x, y, u, v, text, *_ in page.get_text("words"):
        if text in keys:
            pt = pymupdf.Point((x + u) / 2, (y + v) / 2) * page.rotation_matrix
            mop.append((text, (pt.x, pt.y)))
    return Sheet(
        revision,
        doc["page_index"],
        (w, h),
        doc["scale_mm_per_pt"],
        tuple((k, (x, y)) for k, _, (x, y) in trace["tags"]),
        tuple(digits),
        tuple(explicit),
        tuple(mop),
        tuple(zones),
        tuple(
            Row(r["room_mark"], r["name"], r["expl_area_m2"])
            for r in doc["unmatched_marks"]
        ),
    )


def snapshot(
    page: pymupdf.Page, s: Sheet, flags: list[set[str]], result: list[Proposal]
) -> None:
    def draw(poly: Polygon, color: tuple[float, float, float]) -> None:
        page.draw_polyline(
            [
                pymupdf.Point(x, y) * page.derotation_matrix
                for x, y in poly.exterior.coords
            ],
            color=color,
            width=1.6,
        )

    for z, reasons in zip(s.zones, flags, strict=True):
        draw(
            z.poly,
            (1, 0, 0)
            if "foreign" in reasons
            else ((1, 0.55, 0) if reasons else (0, 0.58, 0.32)),
        )
    for item in result:
        draw(item.outline, (0, 0.35, 1))
        p = pymupdf.Point(item.center) * page.derotation_matrix
        page.insert_text(p + (6, -6), item.key, color=(0, 0.25, 1), fontsize=10)
    page.get_pixmap().save(OUT / f"review-{s.page}.png")


def holdout(s: Sheet, peers: list[Sheet], parity: int) -> dict[str, int]:
    # Hide alternate single-room contours, keep their original table rows.
    singles = [z for z in s.zones if z.apartment and "+" not in z.row.key]
    hidden = {z.row.key: z for z in singles[parity::2]}
    partial = replace(
        s,
        zones=tuple(z for z in s.zones if z.row.key not in hidden),
        missing=tuple(z.row for z in hidden.values()),
    )
    found, _ = propose(partial, peers)
    counts: Counter[str] = Counter(hidden=len(hidden), proposed=len(found))
    details = []
    for item in found:
        truth = hidden[item.key].poly
        iou = truth.intersection(item.outline).area / truth.union(item.outline).area
        counts[hidden[item.key].status + ("_match" if iou >= 0.9 else "_mismatch")] += 1
        details.append(
            {
                "key": item.key,
                "iou": iou,
                "status": hidden[item.key].status,
                "witnesses": item.witnesses,
                "reference": list(truth.exterior.coords),
                "proposal": list(item.outline.exterior.coords),
            }
        )
    (OUT / f"holdout-{s.page}-{parity}.json").write_text(
        json.dumps(details), encoding="utf8"
    )
    return dict(counts)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    index = json.loads((BASE / "index.json").read_bytes())
    files = sorted((BASE / "rooms/parts/edge").glob("*.zones"))
    jobs = {j["job"]: j for j in index["jobs"]}
    summaries = []
    for number, pages in [(28, []), (4, [4, 5]), (46, [4, 5])]:
        started = perf_counter()
        path = BASE / f"{number}.pdf"
        with path.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        if sha != index["docs"][number]["sha"]:
            raise ValueError("revision mismatch")
        with pymupdf.open(path) as pdf:
            if pages:
                for i in pages:
                    pg = pdf[i]
                    digits, labels = _detect_marks(pg)
                    for _, center in digits + labels:
                        pg.draw_circle(
                            pymupdf.Point(center) * pg.derotation_matrix,
                            12,
                            color=(1, 0, 0),
                            width=3,
                        )
                    pg.get_pixmap(matrix=pymupdf.Matrix(0.5, 0.5)).save(
                        OUT / f"control-{number}-{i}.png"
                    )
                    summaries.append(
                        {
                            "doc": number,
                            "page": i,
                            "circles": len(digits),
                            "explicit": len(labels),
                            "status": "no_zone_bundle",
                        }
                    )
                continue
            sheets = [load(p, pdf, sha) for p in files]
            for path, s in zip(files, sheets, strict=True):
                job = jobs[path.stem]
                if job["page"] != s.page or job["r"] != index["docs"][number]["r"]:
                    raise ValueError("wrong plan")
            load_seconds = perf_counter() - started
            variants = []
            for name in (".", "linked"):
                peers = [load(BASE / "rooms" / name / p.name, pdf, sha) for p in files]
                for source, target in zip(peers, sheets, strict=True):
                    if source.page != target.page:
                        raise ValueError("variant sheet mismatch")
                    found, _ = propose(source, peers)
                    variants.append(
                        {
                            "variant": name,
                            "page": source.page,
                            "missing": len(source.missing),
                            "proposed": len(found),
                        }
                    )
            (OUT / "variants.json").write_text(
                json.dumps(
                    {"load_seconds": load_seconds, "replays": variants}, indent=2
                ),
                encoding="utf8",
            )
            for s in sheets:
                start = perf_counter()
                flags = audit(s)
                result, rejected = propose(s, sheets)
                elapsed = perf_counter() - start
                partial = replace(
                    s,
                    zones=tuple(
                        z for i, z in enumerate(s.zones) if not z.apartment or i % 2
                    ),
                )
                rerun, _ = propose(partial, sheets)
                original = {p.key: p.center for p in result}
                changed = {p.key: p.center for p in rerun}
                summaries.append(
                    {
                        "doc": number,
                        "page": s.page,
                        "zones": len(flags),
                        "mop": sum(not z.apartment for z in s.zones),
                        "issues": Counter(reason for f in flags for reason in f),
                        "clean": sum(not f for f in flags),
                        "missing": len(s.missing),
                        "proposed": len(result),
                        "left": len(rejected),
                        "seconds": elapsed,
                        "partial_new": len(changed.keys() - original.keys()),
                        "partial_lost_or_changed": sum(
                            changed.get(k) != pt for k, pt in original.items()
                        ),
                        "holdout": [holdout(s, sheets, i) for i in range(2)],
                    }
                )
                record = {
                    "revision": sha,
                    "page": s.page,
                    "units": "visual_pt",
                    "review_only": True,
                    "zones": [
                        {"key": z.row.key, "issues": sorted(f)}
                        for z, f in zip(s.zones, flags, strict=True)
                    ],
                    "rejected": rejected,
                    "candidates": [
                        {
                            "key": a.key,
                            "table": next(
                                {"name": r.name, "area": r.area}
                                for r in s.missing
                                if r.key == a.key
                            ),
                            "leader": next(
                                pt
                                for k, pt in s.leaders
                                if k == a.key.partition("/")[0]
                            ),
                            "center": a.center,
                            "witnesses": a.witnesses,
                            "iou": a.min_iou,
                            "outline": list(a.outline.exterior.coords),
                        }
                        for a in result
                    ],
                }
                (OUT / f"review-{s.page}.json").write_text(
                    json.dumps(record, indent=2), encoding="utf8"
                )
                snapshot(pdf[s.page], s, flags, result)
    (OUT / "summary.json").write_text(json.dumps(summaries, indent=2), encoding="utf8")
    print(summaries)


if __name__ == "__main__":
    main()
