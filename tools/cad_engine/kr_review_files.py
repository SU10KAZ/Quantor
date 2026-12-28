"""Проверки пары IFC и реестра, подготовленных kr_ifc_review."""

import hashlib
import json
from pathlib import Path

import ifcopenshell
from kr_revision_diff import compare
from shapely import Polygon, get_parts, normalize, to_wkb, union_all


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_group(path: Path):
    """Только локальные вертикальные призмы Quantor в мм."""
    report = json.loads(path.with_suffix(".review.json").read_bytes())
    raw = path.with_suffix(".json").read_bytes()
    if (
        digest(path.read_bytes()) != report["ifc_sha256"]
        or digest(raw) != report["ledger_sha256"]
    ):
        raise ValueError("IFC или реестр подменён")
    rows = json.loads(raw)
    by_id = {r["gid"]: r for r in rows}
    model = ifcopenshell.open(str(path))
    shapes = {}
    for e in model.by_type("IfcElement"):
        gid = e.GlobalId
        if gid in shapes or gid not in by_id or e.Tag != by_id[gid]["tag"]:
            raise ValueError("Несовпадение идентификаторов")
        row = by_id[gid]

        def ring(curve):
            return [point.Coordinates for point in curve.Points]

        parts = []
        for item in e.Representation.Representations[0].Items:
            a = item.SweptArea
            if item.Depth != row["z1"] - row["z0"]:
                raise ValueError("Несовпадение высот")
            parts.append(
                Polygon(
                    ring(a.OuterCurve), [ring(h) for h in getattr(a, "InnerCurves", ())]
                )
            )
        poly = union_all(parts)
        if (
            not poly.is_valid
            or poly.is_empty
            or abs(poly.area * (row["z1"] - row["z0"]) / 1e9 - row["volume"]) > 1e-7
        ):
            raise ValueError("Ошибка профиля или объёма")
        shapes[gid] = poly
        row["shape_sha256"] = digest(
            to_wkb(normalize(poly), byte_order=1, output_dimension=2)
        )
    if len(rows) != len(shapes) or len(rows) != report["elements"]:
        raise ValueError("Неполный реестр")
    return report, rows, shapes


def openings(report, rows, shapes):
    """Внутренние кольца плит и проекция нижележащей балки на отверстие в её плите."""
    holes = {
        r["gid"]: [Polygon(h) for p in get_parts(shapes[r["gid"]]) for h in p.interiors]
        for r in rows
        if r["kind"] in {"floor_slab", "foundation_slab"}
    }
    checks = []
    for beam in report["beams"]:
        if beam["decision"] != "preview":
            continue
        gid = beam["gid"]
        host = beam["plate"]
        hits = [h.intersection(shapes[gid]).area for h in holes[host]]
        checks.append(
            {"gid": gid, "host": host, "overlap_mm2": sum(hits), "accepted": False}
        )
    return {
        "rings": {g: len(v) for g, v in holes.items() if v},
        "beams": checks,
        "accepted": False,
    }


def changes(before, after):
    a, old, _ = before
    b, new, _ = after
    if a["group"] != b["group"]:
        raise ValueError("Разные группы")
    return dict(
        **compare(old, new),
        same_pdf=a["source_sha256"] == b["source_sha256"],
        same_revision=a["revision_id"] == b["revision_id"],
    )
