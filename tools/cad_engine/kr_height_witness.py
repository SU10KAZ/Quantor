"""Локализация спорной высоты на исходном профиле и слоях IFC, в мм."""

from math import isfinite

from kr_height_chain import assess
from shapely import union_all


def _window(shape):
    if shape.area <= 0:
        return None
    return {
        "area_mm2": shape.area,
        "bounds_mm": list(shape.bounds),
        "point_mm": list(shape.representative_point().coords[0]),
    }


def _sections(item, audit):
    if (
        audit["schema"] != "quantor.section.audit.v2"
        or audit["accepted"] is not False
        or audit["revision"] != item["revision"]
        or audit["source_sha256"] != item["sha"]
        or audit["masks_sha256"] != item["masks"]
    ):
        raise ValueError("different_revision")
    record = audit["items"][item["gid"]]
    if (
        record["accepted"] is not False
        or record["kind"]
        not in ("vertical", "monolith_wall", "monolith_column", "monolith_pylon")
        or record["group"] != item["group"]
        or record["tag"] != item["tag"]
        or record["bottom"] != item["z0"]
        or record["original"] != item["z1"]
        or record["trial"] != item["target"]
    ):
        raise ValueError("different_body")
    proofs = []
    for page in record["pages"]:
        for cut in page.get("cuts", []):
            for mode, hits in cut["proof"].items():
                for hit in hits:
                    if (
                        mode not in ("original", "trial")
                        or hit["code"] != "section_geometry"
                        or hit["accepted"] is not False
                        or hit["base_mm"] != record["bottom"]
                        or hit["top_mm"] != record[mode]
                        or not isfinite(hit["measured_mm"])
                        or abs(hit["measured_mm"] - (record[mode] - record["bottom"]))
                        > 20
                    ):
                        raise ValueError("invalid_proof")
                    proofs.append(
                        dict(page=page["page"], name=cut["name"], mode=mode, **hit)
                    )
    return proofs


def witness(item, layers, neighbors, slab_ids, audit):
    """Передать исходный профиль и все соседние слои одной группы.

    Снять можно только предложение укоротить неизменённое тело, если фактическую
    высоту подтверждает уникальное сечение и цель проходит внутри самого тела.
    Для этого нужны сплошные плиты снизу и сверху и отсутствие иных пересечений.
    """
    layers, neighbors = list(layers), list(neighbors)
    proofs = _sections(item, audit)
    check = assess(item, layers, [], neighbors)
    if check["check"] == "invalid_input":
        raise ValueError(check["detail"])
    p = item["profile"]
    low, high, target = item["z0"], item["z1"], item["target"]
    hits = [
        (gid, a, b, q) for gid, a, b, q in neighbors if p.relate_pattern(q, "2********")
    ]
    bottom = [(gid, q) for gid, a, b, q in hits if a < low <= b]
    top = [(gid, q) for gid, a, b, q in hits if a <= high < b]
    plate = [(gid, q) for gid, a, b, q in hits if a == target and gid in slab_ids]
    base_gap = p.difference(union_all([q for _, q in bottom]))
    top_gap = p.difference(union_all([q for _, q in top]))
    target_gap = p.difference(union_all([q for _, q in plate]))
    # Подсветить именно тот слой, у которого обнаружен неполный контакт.
    contact = bottom if "base_incomplete" in check["failures"] else top
    mate = max(
        contact or plate or top or bottom,
        key=lambda x: x[1].intersection(p).area,
        default=(None, None),
    )[0]
    resolved = (
        item["type"] == "change"
        and target < high
        and len(proofs) == 1
        and proofs[0]["mode"] == "original"
        and len(layers) == 1
        and tuple(layers[0][:2]) == (low, high)
        and layers[0][2].equals(p)
        and not any(a < high and b > low for _, a, b, _ in hits)
        and len(top) == len(bottom) == 1
        and top[0][0] != bottom[0][0]
        and all(gid in slab_ids and q.covers(p) for gid, q in top + bottom)
        and not plate
        and set(check["failures"]) == {"above_target", "target_incomplete"}
    )
    if resolved:
        reason, note = (
            "section_original",
            f"Разрез подтверждает верх {high} мм, обе плиты перекрывают профиль.",
        )
    elif (
        item["type"] == "conflict"
        and len(proofs) == 1
        and proofs[0]["mode"] == "original"
    ):
        proof = proofs[0]
        reason, note = (
            "section_dispute",
            f"Разрез {proof['name']} на стр. {proof['page']} подтверждает верх {high} мм. Сверить основание и отметку {target} мм.",
        )
    elif item["type"] == "conflict" or proofs:
        reason, note = (
            "section_dispute",
            f"Сверить верх {high} и {target} мм по разрезу и границу опоры.",
        )
    elif "base_incomplete" in check["failures"]:
        reason, note = (
            "open_base",
            f"Сверить край основания на {low} мм, без опоры {base_gap.area:.2f} мм².",
        )
    elif not plate:
        if top and all(gid not in slab_ids for gid, _ in top):
            reason, note = (
                "vertical_joint",
                f"Сверить стык вертикалей на {high} мм и край плиты на {target} мм.",
            )
        elif top:
            reason, note = (
                "other_soffit",
                f"Сверить местную подошву на {high} мм, на {target} мм плита не найдена.",
            )
        else:
            reason, note = (
                "free_end",
                f"Сверить свободный верх {high} мм и контур плиты на {target} мм.",
            )
    elif target_gap.area > 0:
        reason, note = (
            "partial_slab",
            f"Сверить край плиты на {target} мм, вне плиты {target_gap.area:.2f} мм².",
        )
    elif top and target > high:
        reason, note = (
            "partial_drop",
            f"Сверить край утолщения между {high} и {target} мм.",
        )
    else:
        reason, note = (
            "check_height",
            f"Сверить по разрезу перепад {target - high:+g} мм до подошвы на {target} мм.",
        )
    return {
        "accepted": False,
        "reason": reason,
        "resolved": resolved,
        "note": note,
        "mate": mate,
        "chain": check,
        "proofs": proofs,
        "pages": [x["page"] for x in audit["items"][item["gid"]]["pages"]],
        "base_gap": _window(base_gap),
        "top_gap": _window(top_gap),
        "target_gap": _window(target_gap),
        "plate_share": 1 - target_gap.area / p.area,
        "profile_mm2": p.area,
        "delta_mm": target - high,
        "target_slabs": sorted({gid for gid, _ in plate}),
        "neighbor_layers": [
            {
                "gid": gid,
                "slab": gid in slab_ids,
                "z0": a,
                "z1": b,
                "profile_share": p.intersection(q).area / p.area,
            }
            for gid, a, b, q in hits
        ],
    }
