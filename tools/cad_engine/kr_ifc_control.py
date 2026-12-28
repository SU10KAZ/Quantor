"""Локальная сверка IFC, исходных видов, пар и объёмов без повторного счёта."""

import argparse
import json
from collections import Counter, defaultdict
from itertools import combinations
from math import fsum, isclose
from pathlib import Path

from kr_body_review import contact
from kr_review_files import read_group
from kr_shared_space import split
from shapely import get_parts


def reconcile(report, rows, shapes):
    total = split(rows, shapes)
    by_id = {r["gid"]: r for r in rows}
    if not rows or len(rows) != len(by_id):
        raise ValueError("empty_or_duplicate")
    if report["accepted"] is not False or report["engineer_accepted"] is not False:
        raise ValueError("draft_required")

    def same(a, b):
        return isclose(a, b, abs_tol=1e-7, rel_tol=1e-10)

    if not same(report["occupied"]["union_m3"], total["union_m3"]) or not same(
        report["body_sum_m3"], fsum(r["volume"] for r in rows)
    ):
        raise ValueError("quantity_mismatch")

    def relation(g, h):
        return contact(
            {**by_id[g], "shape": shapes[g]}, {**by_id[h], "shape": shapes[h]}
        )

    def source(g):
        r = by_id[g]
        if r["view"] not in report["source_views"]:
            raise ValueError("unknown_view")
        return {
            "gid": g,
            "view": r["view"],
            "tag": r["tag"],
            "kind": r["kind"],
            "z0": r["z0"],
            "z1": r["z1"],
        }

    amounts = defaultdict(list)
    for cell in total["shared"]:
        for pair in combinations(sorted(cell["gids"]), 2):
            amounts[pair].append(cell["volume_m3"])
    seen = set()
    issues = []
    for item in report["clashes"]:
        g, h = key = tuple(sorted(item["pair"]))
        if key in seen or key not in amounts:
            raise ValueError("extra_pair")
        seen.add(key)
        check = relation(g, h)
        if (
            not check["ok"]
            or not same(check["volume_m3"], item["m3"])
            or not same(fsum(amounts[key]), item["m3"])
        ):
            raise ValueError("pair_volume")
        category = "overlap" if check["code"] == "overlap" else "precision_review"
        issues.append(
            {
                "code": category,
                "sources": [source(g), source(h)],
                "m3": item["m3"],
                "accepted": False,
            }
        )
    if seen != amounts.keys():
        raise ValueError("missing_pair")
    for face in report["faces"]:
        g, code = face["gid"], face["code"]
        refs = [source(g)]
        for h in face["neighbors"]:
            refs.append(source(h))
            if code == "clearance":
                interval = relation(g, h)
                if interval["code"] != "gap" or not same(
                    interval["gap_mm"], face["gap_mm"]
                ):
                    raise ValueError("gap_mismatch")
        if code == "clearance" and len(refs) == 1:
            raise ValueError("no_target")
        issues.append(
            {
                "code": code,
                "sources": refs,
                "side": face["side"],
                "gap_mm": face["gap_mm"],
                "accepted": False,
            }
        )
    lines = []
    for r in rows:
        k = r["gid"]
        lines.append(
            {
                **source(k),
                "volume_m3": r["volume"],
                "exclusive_m3": total["unique_m3"][k],
                "holes": sum(len(p.interiors) for p in get_parts(shapes[k])),
                "shape_sha256": r["shape_sha256"],
            }
        )
    return {
        "group": report["group"],
        "source_sha256": report["source_sha256"],
        "elements": lines,
        "issues": issues,
        "counts": dict(Counter(i["code"] for i in issues)),
        "shared": total["shared"],
        "union_m3": total["union_m3"],
        "accepted": False,
    }


def control(path):
    report, rows, shapes = read_group(path)
    return reconcile(report, rows, shapes)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("ifc", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    result = control(args.ifc)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False)
