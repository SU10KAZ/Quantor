"""Поправки к одной расчётной группе КР. Контуры в общей системе, мм."""

from kr_local_seat import offset_marks, split_foot, step_area
from shapely import union_all


def proposals(meta, rows, sh, maps, seat, active):
    """Вернуть добавки для export_net. Одна ревизия, без записи решений.
    rows, sh — тела и их профили по GlobalId, maps — маски по видам,
    seat — невязка посадки каждого вида. Подрезанные тела при проверке
    препятствий учитываются по полному исходному контуру.
    """
    if meta["accepted"] is not False or meta.get("engineer_accepted"):
        raise ValueError("draft_required")
    g = meta["group"]
    active = list(active)
    for item in active:
        if item["group"] == g and (
            item["revision"] != meta["revision_id"]
            or item["sha"] != meta["source_sha256"]
            or item["masks"] != meta["masks_sha256"]
        ):
            raise ValueError("different_revision")
    result = []

    def conflict(p, z, h):
        return any(
            t["z0"] < h and t["z1"] > z and p.relate_pattern(sh[j], "2********")
            for j, t in rows.items()
        )

    def add(w):
        if conflict(w["shape"], w["z0"], w["z1"]) or any(
            t["tag"] == w["tag"]
            or (
                t["z0"] < w["z1"]
                and t["z1"] > w["z0"]
                and t["shape"].relate_pattern(w["shape"], "2********")
            )
            for t in result
        ):
            raise ValueError("conflicting_proposals")
        result.append({**w, "accepted": False})

    for r in active:
        if g != r["group"] or r["type"] != "clearance":
            continue
        i = r["gid"]
        a = rows[i]
        b = rows[r["linked"].split(",")[0]]
        p = sh[i]
        lo = a["view"]
        hi = b["view"]
        if (
            a["tag"] != r["tag"]
            or a["view"] != r["view"]
            or a["z0"] != r["z0"]
            or a["z1"] != r["z1"]
        ):
            continue
        if not b["kind"].endswith("slab") or lo not in maps or hi not in maps:
            continue
        if r["side"] == "bottom":
            z = b["z1"]
            h = a["z0"]
            low_map = maps[hi]
            high_map = maps[lo]
            u = a["tag"].split(":")[1]
            if (
                a["kind"] != "vertical"
                or u not in high_map
                or not high_map[u]["shape"].equals(p)
            ):
                continue
            others = [
                (j, e["shape"])
                for j, e in low_map.items()
                if e["kind"] == "vertical" and e["shape"].intersection(p).area > 0
            ]
            if len(others) != 1:
                continue
            j, s = others[0]
            if any(
                t["view"] == hi and t["tag"].split(":")[1] == j for t in rows.values()
            ):
                continue
            levels = {
                t["z0"]
                for t in rows.values()
                if t["kind"] == "floor_slab" and t["z1"] == h and t["view"] == lo
            }
            if len(levels) != 1:
                continue
            (mid,) = levels
            if not z < mid < h:
                continue
            if (
                sum(
                    1
                    for t in rows.values()
                    if t["view"] == hi
                    and t["z0"] == z
                    and t["z1"] == mid
                    and t["kind"] == "vertical"
                )
                < 2
            ):
                continue
            deck = union_all(
                [
                    sh[k]
                    for k, t in rows.items()
                    if t["kind"] == "floor_slab" and t["z1"] == h and t["view"] == lo
                ]
            )
            cap = split_foot(s, p, seat[hi] + seat[lo], sh[b["gid"]], deck)
            if cap is None or conflict(p, z, mid) or conflict(cap, mid, h):
                continue
            add(
                {
                    "view": hi,
                    "tag": hi + ":" + j + ":seat",
                    "kind": "vertical",
                    "shape": p,
                    "z0": z,
                    "z1": mid,
                    "basis": "seat",
                    "mate": i,
                }
            )
            add(
                {
                    "view": hi,
                    "tag": hi + ":" + j + ":cap",
                    "kind": "vertical",
                    "shape": cap,
                    "z0": mid,
                    "z1": h,
                    "basis": "cap",
                    "mate": i,
                    "storey": z,
                }
            )
            continue
        if r["side"] != "top":
            continue
        z = a["z1"]
        h = b["z0"]
        low = a["z0"]
        top = b["z1"]
        if not b["kind"].endswith("slab") or z >= h or z != r["z1"]:
            continue
        lower = [
            e
            for v, es in maps.items()
            if v.split(".")[0] == lo.split(".")[0]
            and any(
                w["view"] == v
                and w["kind"].endswith("slab")
                and w["z1"] == low
                and sh[k].covers(p)
                for k, w in rows.items()
            )
            for e in es.values()
            if "zone" in e["kind"]
        ]
        upper = [
            e
            for e in maps[hi].values()
            if "zone" in e["kind"] or e["kind"] in ("capital", "beam")
        ]
        baseplate = union_all(
            [
                sh[k]
                for k, w in rows.items()
                if w["kind"].endswith("slab") and w["z1"] == low
            ]
        )
        marks = offset_marks(p, baseplate, sh[b["gid"]], low, z, h, lower, upper)
        if marks and not conflict(p, z, h):
            add(
                {
                    "view": lo,
                    "tag": a["tag"] + ":rise",
                    "kind": a["kind"],
                    "shape": p,
                    "z0": z,
                    "z1": h,
                    "storey": low,
                    "basis": "rise",
                    "marks": marks,
                    "source": i,
                }
            )
        for e in upper:
            d = e["details"]
            end = d.get("top_mm")
            tag = hi + ":" + e["key"] + ":step"
            if (
                e["kind"] != "zone"
                or end is None
                or end >= h
                or not e["shape"].covers(p)
                or any(w["tag"] == tag for w in result)
            ):
                continue
            protected = [
                sh[k]
                for k, w in rows.items()
                if k != b["gid"]
                and w["z1"] > z
                and w["z0"] <= top
                and e["shape"].intersects(sh[k])
            ]
            net = step_area(sh[b["gid"]], e["shape"], d, z, end, h, top, protected, [p])
            if net is not None:
                add(
                    {
                        "view": hi,
                        "tag": tag,
                        "shape": net,
                        "z0": z,
                        "z1": end,
                        "basis": "step",
                        "storey": top,
                        "source": b["gid"],
                        "detail": d,
                        "mate": i,
                    }
                )
    return result
