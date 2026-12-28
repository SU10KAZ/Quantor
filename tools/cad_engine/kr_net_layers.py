"""Проверочная раскладка общей геометрии, без изменения исходных контуров КР."""

from itertools import pairwise
from math import fsum

from kr_overlap_partition import partition
from kr_pair_check import clashes
from shapely import MultiPolygon, Polygon, get_parts, union_all


def _order(row):
    # Это только очередность учёта. Проектную принадлежность не устанавливает.
    return (not row["kind"].endswith("slab"), -row["z0"], row["gid"])


def _components(pairs):
    links = {}
    for a, b in pairs:
        links.setdefault(a, set()).add(b)
        links.setdefault(b, set()).add(a)
    while links:
        seen = set()
        todo = [min(links)]
        while todo:
            i = todo.pop()
            if i not in seen:
                seen.add(i)
                todo.extend(links.pop(i) - seen)
        yield sorted(seen)


def _profile(shape):
    parts = [s for s in get_parts(shape) if isinstance(s, Polygon) and s.area > 0]
    return MultiPolygon(parts) if len(parts) > 1 else parts[0] if parts else Polygon()


def volume(layers):
    return fsum((b - a) * s.area for a, b, s in layers) / 1e9


def check_layers(before, after):
    """Проверка каждой границы z и отсутствия потерь, в том числе разрывов."""
    if (
        not before
        or before.keys() != after.keys()
        or any(not p for p in after.values())
    ):
        raise ValueError("missing_body")
    zs = set()
    for data in (before, after):
        for layers in data.values():
            for a, b, s in layers:
                if not a < b or s.is_empty or not s.is_valid or s.area <= 0:
                    raise ValueError("invalid_cell")
                zs.update((a, b))
    for lo, hi in pairwise(sorted(zs)):

        def cut(data, lo=lo, hi=hi):
            return [(g, p) for g in data for a, b, p in data[g] if a <= lo and hi <= b]

        initial = cut(before)
        final = cut(after)
        original = union_all([p for _, p in initial])
        final_shape = union_all([p for _, p in final])
        if original.symmetric_difference(final_shape).area > 1e-4:
            raise ValueError("changed_union")
        if abs(fsum(p.area for _, p in final) - final_shape.area) > 1e-4:
            raise ValueError("overlap")
        bounds = dict(initial)
        if any(
            g not in bounds or p.difference(bounds[g]).area > 1e-4 for g, p in final
        ):
            raise ValueError("wrong_source")


def _assign(records, shapes):
    gids = [r["gid"] for r in records]
    result = {g: [] for g in gids}
    levels = sorted({z for r in records for z in (r["z0"], r["z1"])})
    for lo, hi in pairwise(levels):
        prior = []
        for row in records:
            if not row["z0"] <= lo < hi <= row["z1"]:
                continue
            g = row["gid"]
            poly = shapes[g]
            above = [p for p in prior if p.relate_pattern(poly, "2********")]
            part = _profile(poly.difference(union_all(above))) if above else poly
            prior.append(poly)
            if part.is_empty:
                continue
            chain = result[g]
            if chain and chain[-1][1] == lo and chain[-1][2].equals(part):
                chain[-1] = (chain[-1][0], hi, part)
            else:
                chain.append((lo, hi, part))
    return result


def split_group(rows, shapes):
    indexed = {r["gid"]: r for r in rows}
    if not indexed or len(indexed) != len(rows) or indexed.keys() != shapes.keys():
        raise ValueError("wrong_ledger")
    pairs = clashes((i, shapes[i], r["z0"], r["z1"]) for i, r in indexed.items())
    changed = {}
    logs = []
    for gids in _components(pairs):
        records = sorted([indexed[g] for g in gids], key=_order)
        proof = partition(records, {g: shapes[g] for g in gids})
        if proof["code"] != "partitioned":
            raise ValueError("volume_unverified")
        before = {g: [(indexed[g]["z0"], indexed[g]["z1"], shapes[g])] for g in gids}
        result = _assign(records, shapes)

        def risk(chain):
            return (
                not chain
                or any(
                    a[1] != b[0] or not a[2].relate_pattern(b[2], "2********")
                    for a, b in pairwise(chain)
                )
                or min(p.area for _, _, p in chain)
                < 0.01 * max(p.area for _, _, p in chain)
            )

        continuous = {
            g
            for g in gids
            if not indexed[g]["kind"].endswith("slab") and risk(result[g])
        }
        if continuous:
            alternative = _assign(
                sorted(records, key=lambda r: (r["gid"] not in continuous, _order(r))),
                shapes,
            )
            if all(alternative.values()):
                result = alternative
            else:
                continuous = set()
        check_layers(before, result)
        if abs(fsum(map(volume, result.values())) - proof["union_mm3"] / 1e9) > 1e-7:
            raise ValueError("quantity_mismatch")
        for g in gids:
            if (
                len(result[g]) != 1
                or result[g][0][:2] != before[g][0][:2]
                or not result[g][0][2].equals(shapes[g])
            ):
                changed[g] = result[g]
        logs.append(
            {
                "accepted": False,
                "gids": gids,
                "continuous": sorted(continuous),
                "pairs": [list(p) for p in sorted(pairs) if p[0] in before],
                "deducted_m3": proof["excess_mm3"] / 1e9,
                "shared": [
                    {
                        "gids": p["gids"],
                        "z0": p["z0"],
                        "z1": p["z1"],
                        "volume_m3": p["shape"].area * (p["z1"] - p["z0"]) / 1e9,
                    }
                    for p in proof["parts"]
                    if len(p["gids"]) > 1
                ],
            }
        )
    return changed, logs
