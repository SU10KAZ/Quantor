"""Перенос участка плиты и опирающихся на него вертикалей одним решением."""

from dataclasses import replace
from math import isclose

from app.services import cad_sheet_bodies as bodies
from app.services.cad_sheet_volumes import _ZONE_NUMBER
from kr_plate_zones import Addition, _normalized
from kr_recovery import _position
from kr_retry import source
from kr_review_profiles import polygons
from kr_terminal_fit import seat_contact
from kr_zone_contact import levels
from shapely import MultiPolygon, Polygon, set_precision
from shapely.errors import ShapelyError


def split(host, zone):
    if not host.is_valid or not zone.is_valid or not host.covers(zone) or zone.is_empty:
        raise ValueError("outside_host")
    tail = set_precision(host.difference(zone), 0.001)
    if (
        tail.geom_type not in ("Polygon", "MultiPolygon")
        or tail.is_empty
        or not tail.is_valid
        or tail.intersection(zone).area > 0
        or not tail.union(zone).equals(host)
        or any(
            p.area < 1 or any(Polygon(h).area < 1 for h in p.interiors)
            for p in polygons(tail)
        )
    ):
        raise ValueError("partition_loss")
    return tail


def _piece(s, shape, lo, hi, label):
    parts = [
        (list(p.exterior.coords)[:-1], [list(h.coords)[:-1] for h in p.interiors])
        for p in sorted(polygons(shape), key=lambda p: (-p.area, p.bounds))
    ]
    props = {
        **s.props,
        "Низ, мм": str(lo),
        "Верх, мм": str(hi),
        "Уступ": label,
        "Приёмка": False,
    }
    return replace(
        s,
        shell=parts[0][0],
        holes=parts[0][1],
        extra_profiles=tuple(parts[1:]),
        z_bottom=lo,
        z_top=hi,
        props=props,
    )


def _area(view, seat, e):
    if e.outside_grid:
        raise ValueError("outside_grid")
    parts, _, _ = bodies._shape(view, seat, e)

    def ring(coords):
        return [(round(x * 1000), round(y * 1000)) for x, y in coords]

    return _normalized(
        MultiPolygon([Polygon(ring(s[0]), [ring(h) for h in s[1:]]) for s in parts])
    )


def _zones(view, seats):
    expected = {f"uz{n}" for p in view.plan.plates.values() for n in p.unresolved}
    if not expected.issubset(
        {e.id for e in view.elements if e.element_class == "unresolved_zone"}
    ):
        raise ValueError("missing_zone_mask")
    items = []
    for e in view.elements:
        if e.element_class not in ("zone", "unresolved_zone"):
            continue
        d = e.details
        items.append(
            (e.id, _area(view, seats[view.key][0], e), d.get("top_mm"), d.get("mm"))
        )
    return items


def _touch(p, q):
    return p.relate_pattern(q, "2********")


def _link(p, row, view, shift, views, seats, prisms, records):
    key = row["tag"].split(":")[1]
    parts = view.plan.uprights.get(key, [])
    if len(parts) != 1 or row["ambiguous"] or view.plan.repeats.get(key):
        raise ValueError("partial_upright")
    link = parts[0]
    if (
        link.height_mm != p.top - p.bottom
        or link.share != 1
        or link.reason
        or link.above_unconfirmed
        or link.above_same_fill
        or link.above not in views
    ):
        raise ValueError("unconfirmed_height")
    target = p.top + shift
    v = views[link.above]
    if v.plan.note or v.plan.reason or len(v.plan.tops_mm) != 1:
        raise ValueError("unconfirmed_target")
    hits = [
        q
        for q in prisms
        if q.bottom == target
        and records[q.index]["view"] == link.above
        and _touch(p.polygon, q.polygon)
    ]
    if len(hits) != 1 or hits[0].slab == link.continues:
        raise ValueError("no_target")
    q = hits[0]
    result = {
        "gid": row["gid"],
        "from_mm": p.bottom,
        "to_mm": p.bottom + shift,
        "height_mm": link.height_mm,
        "target": records[q.index]["gid"],
    }
    if link.continues:
        if (
            q.bottom != v.plan.tops_mm[0]
            or records[q.index]["ambiguous"]
            or records[q.index]["kind"] != row["kind"]
            or p.polygon.intersection(q.polygon).area
            < 0.98 * max(p.polygon.area, q.polygon.area)
            or p.polygon.boundary.hausdorff_distance(q.polygon.boundary) > 6
        ):
            raise ValueError("continuation_mismatch")
        result["end"] = "continuation"
    else:
        if q.top != v.plan.tops_mm[0] or records[q.index]["ambiguous"]:
            raise ValueError("ambiguous_soffit")
        # При переносе нижней опоры высота задана маской и не укорачивается.
        # Проверяем фактическую площадку примыкания, а не сечение следующей колонны.
        proof = seat_contact(p.polygon, q.polygon)
        contact = p.polygon.intersection(q.polygon)
        if not isinstance(contact, Polygon):
            raise ValueError("ambiguous_contact")
        check = levels(contact, contact, q.top, q.top - q.bottom, _zones(v, seats))
        if not check["ok"] or check["bottom_mm"] != target:
            raise ValueError("target_" + check["code"])
        result.update(end="soffit", support=check, contact=proof)
    return result


def _proposal(view, e, host, area, prisms, records, views, seats):
    top = e.details["top_mm"]
    mm = e.details["mm"]
    lo = top - mm
    shift = top - host.top
    tail = split(host.polygon, area)
    moving = []
    evidence = []
    for p in prisms:
        if (
            p.index == host.index
            or p.bottom > host.top
            or p.top < lo
            or not _touch(area, p.polygon)
        ):
            continue
        if p.top == lo:
            continue
        if p.bottom == host.top and not p.slab:
            common = area.intersection(p.polygon).area / p.polygon.area
            if (
                common < 0.01
                and tail.intersection(p.polygon).area >= 0.99 * p.polygon.area
            ):
                continue
            if not area.covers(p.polygon) or records[p.index]["view"] != view.key:
                raise ValueError("step_boundary")
            proof = _link(
                p, records[p.index], view, shift, views, seats, prisms, records
            )
            evidence.append(proof)
            moving.append(p)
        elif p.top > lo and p.bottom < top:
            raise ValueError("lower_body_clash")
        elif (
            p.top == host.bottom
            and tail.intersection(p.polygon).area < 0.99 * p.polygon.area
        ):
            raise ValueError("lost_lower_contact")
    if not moving:
        raise ValueError("no_movable_support")
    for p in moving:
        for q in prisms:
            if (
                q.index in (host.index, p.index)
                or q.top <= top
                or q.bottom >= p.top + shift
            ):
                continue
            if _touch(q.polygon, p.polygon):
                raise ValueError("moved_body_clash")
        if any(q.bottom == p.top and _touch(q.polygon, p.polygon) for q in prisms):
            raise ValueError("lost_upper_contact")
    return tail, moving, evidence


def relocate(model, doc, prisms, solids, records):
    views, seats = _position(model, doc)
    accepted = []
    rejected = []
    for name, v in views.items():
        plan = v.plan
        if len(plan.tops_mm) != 1 or plan.note or plan.reason or plan.part_note:
            continue
        for e in v.elements:
            d = e.details
            if (
                e.element_class != "zone"
                or type(d.get("top_mm")) is not int
                or d["top_mm"] >= plan.tops_mm[0]
            ):
                continue
            entry = {"zone": e.id, "view": name}
            try:
                match = _ZONE_NUMBER.fullmatch(e.id)
                keys = [
                    key
                    for key, plate in plan.plates.items()
                    if match and int(match[2]) in plate.zones
                ]
                if len(keys) != 1:
                    raise ValueError("ambiguous_owner")
                key = keys[0]
                plate = plan.plates[key]
                owners = [
                    p
                    for p in prisms
                    if p.slab and records[p.index]["tag"] == f"{name}:{key}:1"
                ]
                if len(owners) != 1:
                    raise ValueError("no_host")
                host = owners[0]
                i = host.index
                row = records[i]
                top = d["top_mm"]
                mm = d.get("mm")
                if (
                    not plate.confirmed
                    or plate.reason
                    or plate.source not in ("label", "region")
                    or plan.repeats.get(key)
                    or plan.repeats.get(e.id)
                    or row["ambiguous"]
                    or e.outside_grid
                    or not d.get("label_pt")
                    or d.get("reason")
                    or d.get("closed_share") != 1
                    or type(mm) is not int
                    or mm <= 0
                    or d.get("plate_top_mm") != host.top
                    or host.top != plan.tops_mm[0]
                    or d.get("plate_mm") != host.top - host.bottom
                ):
                    raise ValueError("unconfirmed_step")
                area = source(v, seats[name][0], e)
                if any(
                    k != e.id and _touch(area, g) for k, g, _, _ in _zones(v, seats)
                ):
                    raise ValueError("other_zone")
                delta = area.area * (mm - d["plate_mm"]) / 1e9
                if type(d.get("volume_delta_m3")) not in (float, int) or not isclose(
                    delta, d["volume_delta_m3"], abs_tol=0.0005, rel_tol=0.001
                ):
                    raise ValueError("delta_mismatch")
                tail, moving, proof = _proposal(
                    v, e, host, area, prisms, records, views, seats
                )
                step = _piece(solids[i], area, top - mm, top, e.id)
                step = replace(
                    step,
                    key=f"{name}:{e.id}:1",
                    props={**step.props, "Основная плита": row["gid"]},
                )
                rem = _piece(
                    solids[i], tail, host.bottom, host.top, "Вырез под " + e.id
                )
                # До этого места модель не изменяется. Сдвиг сохраняет высоту и объём каждой вертикали.
                solids[i] = rem
                prisms[i] = replace(host, polygon=tail)
                row.update(
                    original_m3=row.get("original_m3", row["volume"]),
                    changed=True,
                    volume=tail.area * (host.top - host.bottom) / 1e9,
                    delta_mm2=row["delta_mm2"] - area.area,
                    extra=len(rem.extra_profiles),
                )
                for p in moving:
                    j = p.index
                    hi = p.top + top - host.top
                    solids[j] = replace(
                        solids[j],
                        z_bottom=top,
                        z_top=hi,
                        props={
                            **solids[j].props,
                            "Низ, мм": str(top),
                            "Верх, мм": str(hi),
                            "Посадка по участку": e.id,
                            "Приёмка": False,
                        },
                    )
                    prisms[j] = replace(p, bottom=top, top=hi)
                    records[j].update(
                        original_z0=p.bottom,
                        original_z1=p.top,
                        z0=top,
                        z1=hi,
                        step=e.id,
                    )
                accepted.append(
                    Addition(
                        i,
                        step,
                        area,
                        dict(
                            **entry,
                            host=row["gid"],
                            mode="relocated",
                            source_delta_m3=d["volume_delta_m3"],
                            delta_m3=delta,
                            normalized=False,
                            trimmed_mm2=0,
                            contacts=[r["gid"] for r in proof],
                            moves=proof,
                            label_pt=d["label_pt"],
                        ),
                    )
                )
            except (ValueError, ShapelyError) as err:
                rejected.append(dict(**entry, reason=str(err)))
    return accepted, rejected
