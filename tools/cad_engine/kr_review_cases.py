"""Причины ручной проверки. Все исходные замечания и решения остаются адресными."""

from collections import defaultdict


def cases(items, runs, removed):
    index = {r["id"]: r for r in items}
    if not index or len(index) != len(items) or not set(removed) <= index.keys():
        raise ValueError("invalid_index")
    batches = {}
    seen = set()
    for run in runs:
        for i in run["ids"]:
            r = index[i]
            z = r["z0"] if r["side"] == "bottom" else r["z1"]
            if (
                i in seen
                or r["type"] != "clearance"
                or r["group"] != run["group"]
                or r["view"] != run["view"]
                or r["side"] != run["side"]
                or z != run["z_mm"]
                or int(r["gap"]) != run["gap_mm"]
            ):
                raise ValueError("invalid_run")
            seen.add(i)
            batches[i] = min(run["ids"])
    if seen != {i for i, r in index.items() if r["type"] == "clearance"}:
        raise ValueError("missing_gap")
    opened = [r for r in items if r["id"] not in removed]
    faces = {
        (r["group"], r["gid"], r["z1"] + int(r["gap"])): batches[r["id"]]
        for r in opened
        if r["type"] == "clearance" and r["side"] == "top"
    }
    by_key = defaultdict(list)
    for r in opened:
        i = r["id"]
        key = ("single", i)
        if i in batches:
            key = ("gap", batches[i])
        elif r.get("target") is not None and r["type"] != "conflict":
            parent = faces.get((r["group"], r["gid"], r["target"]))
            key = (
                ("gap", parent)
                if parent
                else (
                    "height",
                    r["group"],
                    r["view"],
                    r["z0"],
                    r["z1"],
                    r["target"],
                    r["code"],
                )
            )
        by_key[r["group"], r["sha"], r["masks"], r["key"], key].append(i)
    output = []
    for group in by_key.values():
        members = sorted(
            group, key=lambda i: (index[i]["type"] != "clearance", index[i]["tag"], i)
        )
        output.append(
            {
                "ids": members,
                "bodies": len({index[i]["gid"] for i in members if index[i]["gid"]}),
                "accepted": False,
            }
        )
    return sorted(output, key=lambda t: (-len(t["ids"]), t["ids"][0]))
