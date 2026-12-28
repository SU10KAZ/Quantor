"""Подтверждённое утолщение вниз в черновой группе. Ведомость остаётся без изменений."""

from dataclasses import dataclass, replace
from math import isclose, isfinite

from app.services import cad_sheet_bodies as bodies
from app.services import cad_sheet_volumes as volumes
from app.services.model_ifc import ModelSolid
from kr_recovery import _position
from kr_review_profiles import polygons
from shapely import MultiPolygon, Polygon, STRtree, make_valid, set_precision, union_all
from shapely.errors import ShapelyError


@dataclass(frozen=True)
class Addition:
    owner: int
    solid: ModelSolid
    shape: Polygon | MultiPolygon
    evidence: dict


def _normalized(raw):
    if raw.is_valid:
        return raw
    # Как в kr_review_profiles.prepare: нулевые перемычки после посадки убираем,
    # изменение площади более 100 мм² требует проверки исходного контура.
    fixed = union_all(list(polygons(make_valid(raw))))
    if fixed.is_empty or not fixed.is_valid or abs(fixed.area - raw.area) > 100:
        raise ValueError("invalid_topology")
    return fixed


def _profile(zone, host, bottom: int, top: int, delta: float):
    if not zone.is_valid or zone.is_empty or not host.buffer(1).covers(zone):
        raise ValueError("outside_host")
    # Посадка масок округляет координаты до мм. Не дополняем края и отверстия.
    shape = set_precision(host.intersection(zone), 0.001)
    if (
        shape.is_empty
        or shape.area < 0.999 * zone.area
        or shape.geom_type not in ("Polygon", "MultiPolygon")
    ):
        raise ValueError("host_incomplete")
    if (
        top <= bottom
        or not isfinite(delta)
        or delta <= 0
        or not isclose(
            shape.area * (top - bottom) / 1e9, delta, rel_tol=0.001, abs_tol=0.0005
        )
    ):
        raise ValueError("volume_mismatch")
    if any(
        p.area < 1 or any(Polygon(h).area < 1 for h in p.interiors)
        for p in polygons(shape)
    ):
        raise ValueError("profile_precision")
    return shape


def _contact(shape, lo, hi, others):
    hits = []
    for p in others:
        if p.top < lo or p.bottom >= hi:
            continue
        if not p.polygon.relate_pattern(shape, "2********"):
            continue
        if p.top > lo:
            raise ValueError("clash")
        if not p.slab and p.usable:
            hits.append(p.index)
    if not hits:
        raise ValueError("no_vertical_contact")
    return sorted(hits)


def _make(view, seat, e, host_id, prisms, solids, records, tree):
    d = e.details
    mm, top, base, delta = (
        d.get(k) for k in ("mm", "top_mm", "plate_mm", "volume_delta_m3")
    )
    plan = view.plan
    plate = plan.plates[host_id]
    if (
        any(type(x) is not int for x in (mm, top, base, d.get("plate_top_mm")))
        or top != d["plate_top_mm"]
        or not 0 < base < mm
        or type(delta) not in (float, int)
        or not d.get("label_pt")
        or d.get("reason")
        or e.outside_grid
    ):
        raise ValueError("zone_unproved")
    if (
        plan.tops_mm != [top]
        or plan.reason
        or plan.note
        or plan.part_note
        or not plate.confirmed
        or plate.reason
        or plate.unresolved
        or plate.mm != base
        or plate.top_mm not in (None, top)
        or plate.source not in ("label", "region")
        or plan.repeats.get(host_id)
        or plan.repeats.get(e.id)
    ):
        raise ValueError("host_unproved")
    lo, hi = top - mm, top - base
    owners = [
        p
        for p in prisms
        if p.slab
        and p.bottom == hi
        and p.top == top
        and records[p.index]["tag"].rsplit(":", 1)[0] == f"{view.key}:{host_id}"
    ]
    if len(owners) != 1:
        raise ValueError("ambiguous_host")
    host = owners[0]
    parts, _, _ = bodies._shape(view, seat, e)

    def ring(points):
        return [(round(x * 1000), round(y * 1000)) for x, y in points]

    zone = MultiPolygon([Polygon(ring(s[0]), [ring(h) for h in s[1:]]) for s in parts])
    normalized = not zone.is_valid
    zone = _normalized(zone)
    shape = _profile(zone, host.polygon, lo, hi, delta)
    hits = _contact(shape, lo, hi, (prisms[int(j)] for j in tree.query(shape)))
    profiles = [
        (list(p.exterior.coords)[:-1], [list(h.coords)[:-1] for h in p.interiors])
        for p in sorted(polygons(shape), key=lambda p: (-p.area, p.bounds))
    ]
    props = {
        **solids[host.index].props,
        "Низ, мм": str(lo),
        "Верх, мм": str(hi),
        "Участок плиты": e.id,
        "Основная плита": records[host.index]["gid"],
        "Добавлено снизу, мм": str(hi - lo),
        "Полная толщина, мм": str(mm),
    }
    for k in ("Контур", "Изменение площади, мм²"):
        props.pop(k, None)
    if normalized:
        props["Контур"] = "Топология участка нормализована после привязки"
    solid = replace(
        solids[host.index],
        key=f"{view.key}:{e.id}:1",
        shell=profiles[0][0],
        holes=profiles[0][1],
        extra_profiles=tuple(profiles[1:]),
        props=props,
        z_bottom=lo,
        z_top=hi,
    )
    return Addition(
        host.index,
        solid,
        shape,
        {
            "view": view.key,
            "zone": e.id,
            "host": records[host.index]["gid"],
            "base_mm": base,
            "total_mm": mm,
            "source_delta_m3": delta,
            "label_pt": d["label_pt"],
            "closed_share": d.get("closed_share"),
            "normalized": normalized,
            "trimmed_mm2": zone.area - shape.area,
            "contacts": [records[i]["gid"] for i in hits],
        },
    )


def additions(model, doc, prisms, solids, records):
    views, seats = _position(model, doc)
    tree = STRtree([p.polygon for p in prisms])
    pending = []
    skipped = []
    for v in model.views:
        view = views[v.view]
        for e in view.elements:
            if e.element_class != "zone":
                continue
            number = volumes._ZONE_NUMBER.fullmatch(e.id)
            keys = [
                key
                for key, plate in view.plan.plates.items()
                if number and int(number[2]) in plate.zones
            ]
            try:
                if len(keys) != 1:
                    raise ValueError("no_unique_host")
                pending.append(
                    _make(
                        view,
                        seats[v.view][0],
                        e,
                        keys[0],
                        prisms,
                        solids,
                        records,
                        tree,
                    )
                )
            except (ValueError, ShapelyError) as exc:
                skipped.append({"view": v.view, "zone": e.id, "reason": str(exc)})
    # Отказ для обеих пересекающихся зон. Порядок обхода не определяет победителя.
    accepted = []
    for a in pending:
        if any(
            a is not b
            and max(a.solid.z_bottom, b.solid.z_bottom)
            < min(a.solid.z_top, b.solid.z_top)
            and a.shape.relate_pattern(b.shape, "2********")
            for b in pending
        ):
            skipped.append(
                {
                    "view": a.evidence["view"],
                    "zone": a.evidence["zone"],
                    "reason": "zone_overlap",
                }
            )
        else:
            accepted.append(a)
    return accepted, skipped
