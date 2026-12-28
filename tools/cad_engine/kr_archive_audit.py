"""Сверка групп КР при смене версии распознавания одного и того же PDF."""

import json
import math
from collections import defaultdict
from statistics import median

from kr_archive_pair import pair
from kr_frame_order import _views


def paper(data):
    """Положение марок в точках PDF не зависит от полей вокруг рамки."""
    out = {}
    for p in data["pages"]:
        d = p["diagnostics"]
        for r in d.get("region_candidates", []):
            axes = r.get("axes") or {}
            key = f"{p['page']}.{r['roi']}"
            xx, yy = axes.get("x_pt", {}), axes.get("y_pt", {})
            if not all(
                isinstance(q, dict)
                and len(set(q.values())) >= 2
                and all(
                    type(n) in (float, int) and math.isfinite(n) for n in q.values()
                )
                for q in (xx, yy)
            ):
                continue
            if key in out:
                raise ValueError("duplicate_frame")
            out[key] = [d.get("rotation"), d.get("page_size_pt"), xx, yy]
    return out


def frames(data):
    grids = _views(data)
    marks = paper(data)
    result = {}
    for p in data["pages"]:
        d = p["diagnostics"]
        regions = {r["roi"]: r["bounds_norm"] for r in d.get("region_candidates", [])}
        for v in (d.get("plan_views") or {}).get("views", []):
            i = v.get("roi")
            k = str(p["page"]) + (f".{i}" if i is not None else "")
            if k not in grids:
                continue
            if k in result:
                raise ValueError("duplicate_view")
            anchor, g = grids[k]
            result[k] = {
                "grid": g,
                "bounds": regions.get(i),
                "title": v.get("title") or "",
                "anchor": anchor,
                "paper": marks.get(k),
            }
    if result.keys() != grids.keys():
        raise ValueError("incomplete_frames")
    return result


def audit(before: bytes, after: bytes):
    old, new = json.loads(before), json.loads(after)
    if (
        not old["source"]["pdf_sha256"]
        or old["source"]["pdf_sha256"] != new["source"]["pdf_sha256"]
    ):
        raise ValueError("different_pdf")
    return compare_frames(frames(old), frames(new))


def compare_frames(a, b):
    def public(values):
        return {
            k: {name: v[name] for name in ("grid", "bounds", "title")}
            for k, v in values.items()
        }

    mapping = pair(public(a), public(b))
    # При иных полях листа проверяем только однозначную пару с теми же
    # координатами каждой физической марки на том же PDF и пересечением рамок.
    verified = []
    for k, code in list(mapping["rejected"].items()):
        if code != "bounds_conflict" or not b[k].get("paper"):
            continue

        sheet_number = k.partition(".")[0]

        def exact(frames, view, sheet=sheet_number):
            return [
                i
                for i, v in frames.items()
                if i.partition(".")[0] == sheet and v.get("paper") == view["paper"]
            ]

        candidates = exact(a, b[k])
        if len(candidates) != 1 or len(exact(b, b[k])) != 1:
            continue
        h = candidates[0]
        if h not in mapping["unmatched_before"]:
            continue
        x, y = a[h]["bounds"], b[k]["bounds"]
        if (
            not x
            or not y
            or any(max(x[i], y[i]) >= min(x[i + 2], y[i + 2]) for i in [0, 1])
        ):
            continue
        probe = pair(
            {h: {**public(a)[h], "bounds": None}}, {k: {**public(b)[k], "bounds": None}}
        )
        if probe["mapping"].get(k) != h:
            continue
        mapping["mapping"][k] = h
        mapping["shifts"][k] = probe["shifts"][k]
        del mapping["rejected"][k]
        mapping["unmatched_before"].remove(h)
        verified.append(k)
    groups = defaultdict(list)
    for k, v in b.items():
        groups[v["anchor"]].append(k)
    output = {}
    for anchor, views in groups.items():
        dest = {
            a[mapping["mapping"][k]]["anchor"] for k in views if k in mapping["mapping"]
        }
        shifts = [mapping["shifts"][k] for k in views if k in mapping["mapping"]]
        reason = None
        if len(views) != len(shifts):
            reason = "incomplete"
        elif len(dest) != 1:
            reason = "multiple_origins"
        elif any(max(x) - min(x) > 1 for x in zip(*shifts, strict=True)):
            reason = "inconsistent_shift"
        else:
            covered = {mapping["mapping"][k] for k in views}
            if covered != {k for k, v in a.items() if v["anchor"] in dest}:
                reason = "uncovered_archive_views"
        # Один перенос должен объяснять каждую общую ось каждого вида.
        fit = None
        if reason is None:
            dx, dy = [median(c) for c in zip(*shifts, strict=True)]
            residuals = []
            for k in sorted(views):
                old = a[mapping["mapping"][k]]["grid"]
                new = b[k]["grid"]
                for label in sorted(old.keys() & new.keys()):
                    x, y, c = old[label]
                    u, v, d = new[label]
                    sign = 1 if x * u + y * v > 0 else -1
                    residuals.append(
                        abs(
                            c / math.hypot(x, y)
                            - sign * (d + u * dx + v * dy) / math.hypot(u, v)
                        )
                    )
            worst = max(residuals)
            if worst > 1:
                reason = "joint_residual"
            else:
                fit = {
                    "shift_mm": [dx, dy],
                    "max_residual_mm": worst,
                    "common": len(residuals),
                }
        output[anchor] = {
            "views": sorted(views),
            "origins": sorted(dest),
            "reason": reason,
            "fit": fit,
            "accepted": False,
        }
    return {
        "paper_matches": sorted(verified),
        "frames": mapping,
        "groups": output,
        "accepted": False,
    }
