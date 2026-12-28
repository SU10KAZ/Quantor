"""Поиск кандидатов АР по пропорциям сетки, без совмещения или подтверждения масштаба."""

from math import fsum, isfinite

from kr_grid_fit import fit


def screen(points, targets):
    """Масштаб подбирается по пролётам КР. Он не является независимым свидетельством."""
    out = {"accepted": False, "linked": False, "confirmed_scale": False, "matches": []}
    invalid = {"invalid_grid", "degenerate_grid", "ambiguous_mark"}
    if fit(points, points)["code"] in invalid:
        raise ValueError("invalid_source")
    if (
        len({t["group"] for t in targets}) != len(targets)
        or len({t["project"] for t in targets}) != 1
    ):
        raise ValueError("invalid_targets")
    for t in targets:
        target = t["grid"]
        if fit(target, target)["code"] in invalid:
            raise ValueError("invalid_target")
        for a, b in (("x", "y"), ("y", "x")):
            pairs = []
            for src, dst in [(points[a], target["x"]), (points[b], target["y"])]:
                common = sorted(src.keys() & dst.keys())
                if len(common) < 3:
                    break
                lo, hi = min(common, key=src.get), max(common, key=src.get)
                pairs.append((src[hi] - src[lo], abs(dst[hi] - dst[lo])))
            if len(pairs) < 2:
                continue
            base = fsum(x * x for x, _ in pairs)
            if not base:
                continue
            k = fsum(x * y for x, y in pairs) / base
            if not isfinite(k) or k <= 0:
                continue
            scaled = {
                axis: {m: v * k for m, v in row.items()} for axis, row in points.items()
            }
            proof = fit(scaled, target)
            if proof["ok"]:
                out["matches"].append(
                    {
                        "group": t["group"],
                        "hypothesis_mm_per_pt": k,
                        "common": proof["common"],
                        "residual_mm": proof["residual_mm"],
                        "angle": proof["angle"],
                    }
                )
                break
    out["matches"].sort(key=lambda m: m["group"])
    return out
