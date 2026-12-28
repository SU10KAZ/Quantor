"""Доля исходных замечаний с подтверждённым расчётным решением."""

from collections import Counter


def score(rows, queue, status, audit, logs, *, baseline_ids):
    expected = set(baseline_ids)
    index = {r["id"]: r for r in rows}
    pending = [i for c in queue["cases"] for i in c["ids"]]
    fixed = queue["fixed"]
    if (
        not expected
        or len(expected) != len(baseline_ids)
        or index.keys() != expected
        or len(index) != len(rows)
        or len(pending) != len(set(pending))
        or set(pending) & fixed.keys()
        or set(pending) | fixed.keys() != expected
    ):
        raise ValueError("invalid_baseline")
    bygroup = {a["group"]: a for a in audit}
    if (
        len(bygroup) != len(audit)
        or not {r["group"] for r in rows if r["gid"]} <= bygroup.keys()
    ):
        raise ValueError("incomplete_audit")
    bad = {
        g
        for g, a in bygroup.items()
        if a["lost"]
        or a["degraded"]
        or a["extra"]
        or not 0 <= sum(a["clashes"]) < 1e-12
        or not 0 <= a["err"] < 1e-6
    }
    pairs = {
        g: {tuple(sorted(pair)) for rec in doc["logs"] for pair in rec["pairs"]}
        for g, doc in logs.items()
    }

    def verified(r):
        i = r["id"]
        g = r["group"]
        kind = r["type"]
        if i not in fixed or g in bad:
            return False
        why = fixed[i]["reason"]
        if kind == "overlap":
            return why == "net" and tuple(sorted([r["gid"], r["linked"]])) in pairs.get(
                g, set()
            )
        if kind == "hole":
            h = logs.get(g, {}).get("holes", {}).get(r["gid"])
            return bool(
                why == "hole"
                and h
                and h["index"] == r["ring"]
                and 0 <= h["after_mm2"] < min(h["before_mm2"], 1)
            )
        t = status.get(i)
        if not t or t["now"] != 2 or not t["parts"] or not t["opposite"]:
            return False
        if kind == "clearance":
            return why in ("support", "plate", "contact")
        if kind not in ("change", "blocked") or t["opposite"] != 2:
            return False
        if why in ("height", "partition"):
            return t["z1"] == r["target"]
        return (
            why in ("step", "drop")
            and t["z1"] == r["z1"]
            and any(k.endswith(":" + why) for k in t["tags"])
        )

    passed = {i for i, r in index.items() if verified(r)}

    def split(fn):
        total = Counter(fn(r) for r in rows)
        ok = Counter(fn(index[i]) for i in passed)
        return {k: [ok[k], n] for k, n in sorted(total.items())}

    return {
        "verified": len(passed),
        "total": len(expected),
        "percent": round(100 * len(passed) / len(expected), 1),
        "failed": sorted(fixed.keys() - passed),
        "bad_groups": sorted(bad),
        "types": split(lambda r: r["type"]),
        "projects": split(lambda r: r["group"].split("-")[0]),
        "one_sided": sum(
            index[i]["type"] == "clearance" and status[i]["opposite"] != 2
            for i in passed
        ),
    }
