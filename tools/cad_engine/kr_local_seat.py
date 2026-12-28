"""Местные отметки смежных планов КР. Длины в мм. Только расчётный вариант."""

from math import isfinite

from kr_level_detail import common_profile
from shapely import union_all


def _area(p):
    return (
        p.geom_type in ("Polygon", "MultiPolygon")
        and p.is_valid
        and not p.is_empty
        and isfinite(p.area)
        and p.area > 0
    )


def _label(d):
    return (
        bool(d.get("label_pt"))
        and 0.98 <= d.get("closed_share", 0) <= 1
        and all(
            type(d.get(k)) is int for k in ("top_mm", "mm", "plate_top_mm", "plate_mm")
        )
        and min(d["mm"], d["plate_mm"]) > 0
    )


def offset_marks(profile, base, ceiling, z0, z1, target, lower, upper):
    """Сверка с отдельным видом плиты того же уровня и пятном стены.
    Не достраиваем до основной отметки при другой подошве на верхнем плане.
    """
    if (
        not z0 < z1 < target
        or not _area(profile)
        or not base.covers(profile)
        or not ceiling.covers(profile)
    ):
        return []
    marks = []
    for e in lower:
        p = e["shape"]
        if not p.relate_pattern(profile, "2********"):
            continue
        d = e["details"]
        if (
            e["kind"] != "zone"
            or not _label(d)
            or d["plate_top_mm"] != z0
            or d["top_mm"] - z0 != target - z1
            or d["top_mm"] - d["mm"] not in (z0, z0 - d["plate_mm"])
        ):
            return []
        marks.append(e)
    if not marks or not union_all([e["shape"] for e in marks]).covers(profile):
        return []
    for e in upper:
        p = e["shape"]
        if not p.relate_pattern(profile, "2********"):
            continue
        d = e["details"]
        if (
            e["kind"] == "zone"
            and _label(d)
            and d["plate_top_mm"] - d["plate_mm"] == d["top_mm"] - d["mm"] == target
        ):
            continue
        # Шов оцифровки по внешней кромке. Реальное пересечение тел
        # запрещено отдельно при экспорте независимо от площади.
        if (
            e["kind"] == "beam"
            and p.intersection(profile).area <= profile.area * 0.005
            and p.disjoint(profile.buffer(-(2**0.5)))
        ):
            continue
        return []
    return sorted(e["view"] + ":" + e["key"] for e in marks)


def step_area(host, zone, details, start, end, lo, hi, protected, feet):
    """Перенести участок равной толщины, исключая сквозные тела и опоры.
    Площадь должна сохраниться. Применяется только при полном опирании
    хотя бы одной исходной вертикали на границе участка.
    """
    if (
        not _label(details)
        or not _area(host)
        or not _area(zone)
        or not start < end < lo < hi
        or details["plate_top_mm"] != hi
        or details["top_mm"] != end
        or not hi - lo == end - start == details["mm"] == details["plate_mm"]
    ):
        return None
    clipped = host.intersection(zone)
    net = clipped.difference(union_all(protected))
    if (
        not _area(net)
        or net.area < 0.98 * clipped.area
        or not any(net.covers(p) for p in feet)
        or any(net.relate_pattern(p, "2********") for p in protected)
    ):
        return None
    rest = host.difference(net)
    if (
        not _area(rest)
        or min(net.minimum_clearance, rest.minimum_clearance) < 0.01
        or abs(net.area + rest.area - host.area) > 0.001
    ):
        return None
    return net


def split_foot(lower, upper, seat_error, base, plates):
    """План этажа совпал с верхним, край плиты закрывает только часть торца.
    Разделяем объём на уровне низа плиты без вычитания соседних стен.
    """
    if not all(_area(p) for p in (lower, upper, base, plates)):
        return None
    if not common_profile(lower, upper, seat_error).equals(upper) or not base.covers(
        upper
    ):
        return None
    cap = upper.difference(plates)
    if (
        not _area(cap)
        or cap.geom_type != "Polygon"
        or cap.interiors
        or cap.minimum_clearance < 0.01
        or cap.relate_pattern(plates, "2********")
        or not 0.98 * upper.area <= cap.area < upper.area
        or not cap.union(plates).covers(upper)
    ):
        return None
    return cap


def resolution(item, face, audit, step=None):
    """Решение расчётной очереди после чтения IFC. Проектный статус не меняется."""
    if face["now"] != 2 or not face["parts"] or not face["opposite"]:
        return None
    if item["type"] == "clearance":
        return "contact" if face["old"] != 2 else None
    if (
        face["opposite"] != 2
        or item["type"] not in ("change", "blocked")
        or not audit
        or audit.get("accepted") is not False
    ):
        return None
    if (
        audit.get("profile") != "source"
        or audit.get("z0") != item["z0"]
        or audit.get("z1") != face["z1"]
        or audit.get("target") != item["target"]
    ):
        return None
    if audit["plate"] and not audit["failures"] and face["z1"] == item["target"]:
        return {"applied": "height", "replaced": "partition"}.get(audit["reason"])
    # Цель на основной подошве потеряла основание: под всем сечением
    # подошва заменена локальной по выноске, на старой отметке плиты нет.
    if (
        not step
        or item["type"] != "change"
        or item.get("code") != "ok"
        or face["tags"] != [step["tag"]]
    ):
        return None
    d = step["detail"]
    if (
        set(audit["failures"]) == {"gap_to_target", "target_incomplete"}
        and not audit["plate"]
        and audit["target_share"] == 0
        and audit["base_share"] == audit["top_share"] == 1
        and audit["impossible"]
        and _label(d)
        and step["basis"] == "step"
        and step["accepted"] is False
        and step["z0"] == face["z1"] == item["z1"] == d["top_mm"] - d["mm"]
        and step["z1"]
        == d["top_mm"]
        < item["target"]
        == d["plate_top_mm"] - d["plate_mm"]
    ):
        return "step"
    return None
