"""Recessed plate with registered verticals starting at the nominal level."""

from kr_local_seat import step_area
from shapely import union_all


def paired_step(host, zone, details, start, end, lo, hi, protected, feet, heads):
    # Keep narrow regions at crossing objects on the original plate.
    # No extra concrete: the two regions must reproduce the host exactly.
    if not feet or any(
        not any(p.intersection(q).area > 0 for q in feet) for p in heads
    ):
        return None
    for extra in (0.0, 0.1, 0.5):
        masks = [p.buffer(extra, join_style="mitre") if extra else p for p in protected]
        cut = host.intersection(zone)
        reduced = cut.difference(union_all(masks))
        if reduced.area < 0.98 * cut.area:
            continue
        patch = step_area(host, reduced, details, start, end, lo, hi, [], feet)
        if patch is None or any(
            patch.relate_pattern(p, "2********") for p in protected
        ):
            continue
        if not host.covers(patch) or not host.difference(patch).union(patch).equals(
            host
        ):
            continue
        if all(patch.covers(p) for p in [*heads, *feet]):
            return patch
    return None


def matched_stems(patch, patches, rows, shapes):
    """A plate may be lowered under a vertical only with a full matching stem."""
    stems = [
        s for s in patches if s.get("basis") == "stem" and s.get("step") == patch["tag"]
    ]
    matched = set()
    for s in stems:
        i = s["mate"]
        r = rows[i]
        if (
            i in matched
            or s.get("accepted") is not False
            or s["kind"] != "vertical"
            or r["kind"] != "vertical"
            or not s["view"] == r["view"] == patch["view"]
            or s["z0"] != patch["z1"]
            or not s["z1"] == r["z0"] == patch["storey"] == s["storey"]
            or not s["shape"].equals(shapes[i])
            or not patch["shape"].covers(s["shape"])
        ):
            raise ValueError("unsafe_stem")
        matched.add(i)
    return matched
