"""Две ортогональные замкнутые размерные цепи. Без доверия к готовому коэффициенту."""

import itertools
import json
import math
from collections import defaultdict


def closed_chains(raw):
    groups = defaultdict(list)
    for c in raw.get("controls", []):
        if (
            c.get("association_uses_nominal_scale") is not False
            or c.get("measured_between") != "source_dimension_ticks"
        ):
            continue
        if not c.get("dimension_tick_parts") or not all(c["dimension_tick_parts"]):
            continue
        a, b = c["endpoints_pt"]
        delta = [abs(x - y) for x, y in zip(a, b, strict=True)]
        axis = int(delta[1] > delta[0])
        if delta[1 - axis] > 0.1 or delta[axis] < 1 or not 0 < c["label_mm"] < 1e6:
            continue
        groups[axis, c["chain_id"]].append(
            (min(a[axis], b[axis]), max(a[axis], b[axis]), c["label_mm"], a[1 - axis])
        )
    pairs = [[], []]
    for (axis, key), parts in groups.items():
        parts.sort()
        if len(parts) < 2 or any(
            abs(x[1] - y[0]) > 0.15 for x, y in itertools.pairwise(parts)
        ):
            continue
        for (i, k), totals in groups.items():
            if axis != i or key == k:
                continue
            for a, b, n, line in totals:
                if (
                    abs(a - parts[0][0]) > 0.15
                    or abs(b - parts[-1][1]) > 0.15
                    or sum(p[2] for p in parts) != n
                ):
                    continue
                if not 1 < abs(line - parts[0][-1]) < 80:
                    continue
                scale = n / (b - a)
                if all(
                    abs((hi - lo) * scale - value) <= 5 for lo, hi, value, _ in parts
                ):
                    pairs[i].append(
                        {
                            "axis": i,
                            "parts": key,
                            "total": k,
                            "length_mm": n,
                            "spans": len(parts),
                            "mm_per_pt": scale,
                        }
                    )
    if not all(pairs):
        return None
    data = pairs[0] + pairs[1]
    ratio = sum(d["mm_per_pt"] for d in data) / len(data)
    if (
        not math.isfinite(ratio)
        or not 0 < ratio <= 500
        or any(abs(x["mm_per_pt"] / ratio - 1) > 0.001 for x in data)
    ):
        return None
    conflicts = [
        {
            "mm": v.get("label_mm"),
            "bbox": v.get("label_bbox"),
            "chain": v.get("chain_id"),
        }
        for v in raw.get("anchored_conflicts", [])
    ]
    return {"candidate_mm_per_pt": ratio, "controls": data, "conflicts": conflicts}


def supplement(rows, root):
    for row in rows:
        n, v = row["page"], row["view"]
        if not v or not row.get("bounds_norm") or row.get("shared_dimensions"):
            continue
        path = root / f"views/p{n:03d}_v{v:02d}/scale.json"
        raw = json.loads(path.read_bytes())
        if raw.get("source") == "operator_calibration":
            continue
        result = closed_chains(raw)
        if result:
            row["closed_chains"] = result
            if result["conflicts"] or (
                row["confirmed"]
                and abs(
                    row["mm_per_pdf_point_fitted"] / result["candidate_mm_per_pt"] - 1
                )
                > 0.001
            ):
                row.pop("mm_per_pdf_point_fitted", None)
                row.pop("scale_denominator_fitted", None)
                row.update(
                    confirmed=False,
                    reason="dimension_conflict",
                    message="Две размерные цепи сходятся. Проверьте конфликтующие размеры по координатам в отчёте.",
                    candidate_mm_per_pt=result["candidate_mm_per_pt"],
                )
