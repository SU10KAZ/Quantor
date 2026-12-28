"""Детали стыка плиты и вертикали, аналитическая модель в миллиметрах."""

from math import isfinite

from shapely import get_parts, union_all


def raised_base(profile, lo, hi, ceiling, base, zones):
    """Высота от локального верха, отложенная от общего. Не выравнивать свободные концы."""
    if not lo < hi < ceiling or not base.covers(profile):
        return None
    marks = []
    for e in zones:
        if not e["shape"].relate_pattern(profile, "2********"):
            continue
        d = e["details"]
        if (
            d.get("plate_top_mm") != lo
            or d.get("top_mm") != lo + ceiling - hi
            or not d.get("label_pt")
            or d.get("closed_share", 0) < 0.98
            or not d.get("mm")
            or not d.get("plate_mm")
            or d["mm"] - d["plate_mm"] != ceiling - hi
        ):
            return None
        marks.append(e)
    if not marks or not union_all([e["shape"] for e in marks]).covers(profile):
        return None
    return sorted(e["key"] for e in marks)


def drop(profile, details, z, underside, top, plate):
    """Добавляем только слой ниже основной плиты при общей толще бетона."""
    d = details
    if not (
        d.get("label_pt")
        and d.get("closed_share", 0) >= 0.98
        and d.get("mm")
        and d.get("plate_top_mm") == top
        and d.get("plate_mm") == top - underside
        and d.get("top_mm") is not None
        and d["top_mm"] - d["mm"] == z
        and z < underside < d["top_mm"]
    ):
        return None
    return profile.intersection(plate)


def common_profile(lower, upper, seat_error):
    """Согласование одной опоры на независимых чертежах в пределах невязки посадки."""
    if not isfinite(seat_error) or seat_error < 0:
        raise ValueError("bad_residual")
    limit = min(8, seat_error + 2**0.5)
    if (
        lower.geom_type == upper.geom_type == "Polygon"
        and not lower.interiors
        and not upper.interiors
        and lower.is_valid
        and upper.is_valid
        and not lower.is_empty
        and not upper.is_empty
        and lower.hausdorff_distance(upper) <= limit
        and abs(upper.area - lower.area) < 0.015 * lower.area
        and lower.symmetric_difference(upper).area <= 0.03 * lower.area
        and lower.buffer(limit).covers(upper)
        and upper.buffer(limit).covers(lower)
    ):
        return upper
    return lower


def main_plate(host, exclusions, proof, mark):
    """Из всего контура исключаем спорные области. Нужны своя марка и два направления."""
    if (
        not host.is_valid
        or mark.get("mm") != proof.get("mm")
        or mark.get("top") != proof.get("top")
    ):
        return None
    if not mark.get("proof") or not mark.get("evidence", {}).get("label_pt"):
        return None
    pages = proof.get("proof", {})
    if {proof.get("grids", {}).get(k) for k in pages} != {"x", "y"}:
        return None
    if len(pages) < 2 or any(
        not v
        or any(
            abs(f["measured_mm"] - proof["mm"]) > 15 or f["coverage"] < 0.25 for f in v
        )
        for v in pages.values()
    ):
        return None
    if not exclusions or any(not p.is_valid for p in exclusions):
        return None
    net = host.difference(union_all(exclusions))
    return union_all(
        [
            p
            for p in get_parts(net)
            if p.geom_type == "Polygon"
            and p.intersection(proof["shape"]).area > 0.90 * p.area
        ]
    )


def separate_boundary(plate, through):
    """Исключаем только численные остатки после вычитания наклонных стен.
    Точность записи профиля IFC — 0,001 мм. При большем остатке нужен разбор.
    """
    for p in through:
        if plate.relate_pattern(p, "2********"):
            if plate.intersection(p).area > 1e-6:
                raise ValueError("real_overlap")
            cut = plate.difference(p.buffer(0.001, join_style="mitre"))
            if (
                not cut.is_valid
                or cut.is_empty
                or plate.area - cut.area > p.length * 0.0011
                or cut.relate_pattern(p, "2********")
            ):
                raise ValueError("unstable_boundary")
            plate = cut
    return plate


def resolve_face(item, status, patches):
    """Только аудит расчётного варианта после чтения IFC. Решений инженера нет."""
    if status["now"] != 2 or status["opposite"] == 0 or not status["parts"]:
        return None
    if item["type"] == "clearance":
        if status["old"] == 2:
            return None
        return "contact"
    if item["type"] != "change" or item.get("code") != "ok" or status["opposite"] != 2:
        return None
    if status["z0"] != item["z0"]:
        return None
    if status["z1"] == item.get("target"):
        return "height" if status["old"] != 2 else "partition"
    if (
        status["z1"] == item["z1"]
        and item["target"] > item["z1"]
        and all(
            tag in patches
            and patches[tag]["basis"] == "drop"
            and patches[tag]["z0"] == item["z1"]
            and patches[tag]["z1"] == item["target"]
            for tag in status["tags"]
        )
        and status["tags"]
    ):
        return "drop"
    return None
