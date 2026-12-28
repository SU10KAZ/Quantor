"""Diagnostic loft between two measured rectangles in world XY, in mm."""

from ifcopenshell.util.placement import get_local_placement
from kr_net_ifc import _props, _read
from shapely import box


def loft(lower, upper, height):
    if not height > 0 or not all(
        p.is_valid
        and not p.is_empty
        and p.equals(p.envelope)
        and p.area > 0
        and not p.has_z
        for p in (lower, upper)
    ):
        raise ValueError("rectangles_required")
    mid = box(*[(a + b) / 2 for a, b in zip(lower.bounds, upper.bounds, strict=True)])
    return (lower.area + 4 * mid.area + upper.area) * height / 6e9


def inclined_trial(f, row, head, evidence, footing, obstacles):
    if (
        evidence.get("mode") not in ("continued", "progressive")
        or not evidence.get("match")
        or evidence.get("accepted") is not False
    ):
        raise ValueError("unconfirmed_trace")
    e = f.by_guid(row["gid"])
    [(z, h, p)] = _read(e)
    a, _, q = _read(f.by_guid(head))[0]
    if (
        a != h
        or (z, h) != (row["z0"], row["z1"])
        or z != get_local_placement(e.ObjectPlacement)[2, 3]
    ):
        raise ValueError("wrong_elevation")
    hull = p.union(q).convex_hull
    if not footing.covers(p) or any(
        lo < h and hi > z and s.intersection(hull).area > 0 for lo, hi, s in obstacles
    ):
        raise ValueError("unsafe_envelope")
    v = loft(p, q, h - z)
    # Shared vertices and outward-oriented planar quadrilaterals.
    verts = []
    for shape, d in [(p, 0.0), (q, h - z)]:
        x, y, u, w = shape.bounds
        verts.extend(
            f.createIfcCartesianPoint((i, j, d))
            for i, j in [(x, y), (u, y), (u, w), (x, w)]
        )

    def face(indices):
        loop = f.createIfcPolyLoop([verts[i] for i in indices])
        return f.createIfcFace([f.createIfcFaceOuterBound(loop, True)])

    faces = [face((3, 2, 1, 0)), face((4, 5, 6, 7))]
    for i in range(4):
        j = (i + 1) % 4
        faces.append(face((i, j, j + 4, i + 4)))
    rep = e.Representation.Representations[0]
    rep.Items = [f.createIfcFacetedBrep(f.createIfcClosedShell(faces))]
    rep.RepresentationType = "Brep"
    row.update(volume=round(v, 9), accepted=False)
    _props(
        f, e, row, v, "Пробный наклон между сечениями. Сверить по разрезу. Не для ВОР."
    )
    return hull
