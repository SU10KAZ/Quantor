"""Model edits for a verified projection of a source plan onto Quantor geometry."""

from kr_candidate_guard import guard
from kr_net_ifc import _props, _read
from kr_net_layers import volume
from kr_ring_precision import restore_rings
from shapely import Polygon, STRtree, from_wkb


def tune_voids(model, rows, evidence):
    """Update only closed curves, avoiding changes to outer edges, levels and contacts."""
    report = {}
    for gid, items in evidence.items():
        row = rows[gid]
        if not row["kind"].endswith("slab") or any(
            r["view"] != row["view"] or row["tag"] != f"{r['view']}:{r['key']}:1"
            for r in items
        ):
            raise ValueError("origin_mismatch")
        entity = model.by_guid(gid)
        before = _read(entity)
        if len(before) != 1:
            continue
        profiles = [s.SweptArea for s in entity.Representation.Representations[0].Items]
        rings = {r["ring"]: from_wkb(r["shape"]) for r in items}
        if len(rings) != len(items):
            raise ValueError("duplicate_source_ring")
        changed = set()
        plan = []
        for profile in profiles:
            if not getattr(profile, "InnerCurves", None):
                continue

            def coords(curve):
                return [p.Coordinates for p in curve.Points]

            poly = Polygon(
                coords(profile.OuterCurve), [coords(c) for c in profile.InnerCurves]
            )
            improved, results = restore_rings(poly, rings)
            keys = {k for k, v in results.items() if v == "ok"}
            if not keys:
                continue
            if changed & keys:
                raise ValueError("ambiguous_profile")
            changed.update(keys)
            for curve, old, new in zip(
                profile.InnerCurves, poly.interiors, improved.interiors, strict=True
            ):
                if not old.equals(new):
                    if model.get_total_inverses(curve) != 1:
                        raise ValueError("shared_profile")
                    plan.append((curve, curve.Points, list(new.coords)[:-1]))
        if not plan:
            continue
        z0, z1, poly = before[0]
        neighbours = []
        for other in model.by_type("IfcElement"):
            if other.GlobalId == gid:
                continue
            r = rows[other.GlobalId]
            if r["z0"] > z1 or r["z1"] < z0:
                continue
            neighbours.extend(_read(other))
        tree = STRtree([p[2] for p in neighbours])
        allowed = set()
        for curve, old, xy in plan:
            old_hole = Polygon([v.Coordinates for v in old])
            new_hole = Polygon(xy)
            added = old_hole.difference(new_hole)
            removed = new_hole.difference(old_hole)
            conflict = False
            for index in tree.query(old_hole.union(new_hole)):
                a, b, shape = neighbours[index]
                if (
                    max(a, z0) < min(b, z1) and added.intersection(shape).area > 1e-8
                ) or (
                    max(a, z0) == min(b, z1) and removed.intersection(shape).area > 1e-8
                ):
                    conflict = True
                    break
            if conflict:
                continue
            (key,) = [k for k in changed if rings[k].equals(new_hole)]
            allowed.add(key)
            points = [model.createIfcCartesianPoint(pt) for pt in xy]
            curve.Points = [*points, points[0]]
            for point in set(old):
                if model.get_total_inverses(point) == 0:
                    model.remove(point)
        if not allowed:
            continue
        changed = allowed
        after = _read(entity)
        if len(after) != 1 or after[0][:2] != (z0, z1):
            raise ValueError("shape_changed")
        v = volume(after)
        report[gid] = {
            "rings": sorted(changed),
            "before_m3": volume(before),
            "after_m3": v,
        }
        row["volume"] = v
        _props(
            model,
            entity,
            row,
            v,
            "Контуры вырезов из масок КР до округления координат.",
        )
    return report


def check_new(existing, proposals):
    layers = {}
    for key, p in proposals.items():
        if not p.get("evidence") or not p.get("view") or not p.get("key"):
            raise ValueError("missing_source")
        layers[key] = [(p["z0"], p["z1"], from_wkb(p["shape"]))]
    return guard(existing, layers)


def align_plate(source, host):
    """Align the outer ring to the export grid only when it meets the witnessed slab."""
    from math import sqrt

    from kr_pdf_detail import similarity

    if (
        not isinstance(source, Polygon)
        or source.is_empty
        or not source.is_valid
        or not isinstance(host, Polygon)
    ):
        return None
    target = Polygon(
        [(round(x), round(y)) for x, y in source.exterior.coords],
        [r.coords for r in source.interiors],
    )
    if not target.is_valid or target.is_empty or target.minimum_clearance < 0.05:
        return None
    if (
        source.hausdorff_distance(target) > sqrt(0.5) + 1e-6
        or similarity(source, target) < 0.995
    ):
        return None
    if (
        target.intersection(host).area > 1e-8
        or target.exterior.intersection(host.exterior).length
        < target.exterior.length / 4
    ):
        return None
    return target


def validate_beam(patch, host, body):
    """Check that the parsed labelled section and the actual supporting plate agree."""
    info = patch["evidence"]
    top = info["top_mm"]
    z0, z1 = patch["z0"], patch["z1"]
    if (
        patch["kind"] != "beam"
        or not info["section_check"].get("ok")
        or info["section_check"]["code"] != "exact"
        or not info.get("label_pt")
        or (top - info["h_mm"], top - info["slab_t_mm"]) != (z0, z1)
        or z1 <= z0
        or info["b_mm"] <= 0
        or host["kind"] != "floor_slab"
        or host["view"] != patch["view"]
        or host["gid"] != info["plate"]
        or host["z1"] != top
        or host["z0"] != z1
    ):
        raise ValueError("inconsistent_beam")
    from shapely import union_all

    surface = union_all([s for a, b, s in body if a == z1])
    s = patch["shape"]
    if (
        s.is_empty
        or not s.is_valid
        or s.area < 0.98 * info["mask_mm2"]
        or s.difference(surface).area > 1e-6
        or abs(s.area * (z1 - z0) / 1e9 - info["shape_m3"]) > 1e-6
    ):
        raise ValueError("beam_profile")


def readback_error(entity, expected_m3):
    """Fail closed if the independent solid reader cannot reproduce a proposal."""
    from math import isfinite

    from ifcopenshell import geom
    from ifcopenshell.util.shape import get_volume

    if not isfinite(expected_m3) or expected_m3 <= 0:
        return "volume", None
    try:
        model = geom.create_shape(geom.settings(), entity)
        value = abs(get_volume(model.geometry))
    except RuntimeError:
        return "geometry", None
    if (
        not isfinite(value)
        or value <= 0
        or abs(value - expected_m3) > max(1.0e-6, 1.0e-6 * expected_m3)
    ):
        return "volume", value
    return "ok", value
