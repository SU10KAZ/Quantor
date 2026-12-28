"""Локальный повтор в неподтверждённой группе. Не изменяет исходные маски и ВОР."""

import hashlib
from dataclasses import replace

import kr_continuity as continuity
import pymupdf
from app.services import cad_sheet_bodies as bodies
from app.services.cad_mask_ifc import _VERTICAL_KINDS
from app.services.model_ifc import ModelSolid, ModelStorey
from kr_inset import find_inset, roof_details
from kr_joint_check import joint
from kr_recovery import _position
from kr_review_profiles import prepare
from kr_zone_contact import levels
from shapely import Polygon
from shapely.errors import ShapelyError


def source(view, seat, e):
    parts, _, _ = bodies._shape(view, seat, e)
    if len(parts) != 1 or e.outside_grid:
        raise ValueError("ambiguous_profile")
    rings = [[(round(x * 1000), round(y * 1000)) for x, y in ring] for ring in parts[0]]
    p = Polygon(rings[0], rings[1:])
    if not p.is_valid or p.area < 1:
        raise ValueError("invalid_profile")
    return p


def solid(base, key, kind, p, lo, hi, why):
    return ModelSolid(
        key,
        kind,
        list(p.exterior.coords)[:-1],
        lo,
        hi,
        [list(h.coords)[:-1] for h in p.interiors],
        props={
            **base.props,
            "Основание": why,
            "Приёмка": False,
            "Верх, мм": str(hi),
            "Низ, мм": str(lo),
        },
        report_shape_volume=True,
    )


def supported(shape, lo, hi, items):
    lower = upper = False
    for s, p in items:
        if s.z_top < lo or s.z_bottom > hi or not p.intersects(shape):
            continue
        overlap = shape.intersection(p).area
        if not overlap:
            continue
        if s.z_top > lo and s.z_bottom < hi:
            raise ValueError("body_clash")
        if overlap >= shape.area * 0.999:
            lower |= s.z_top == lo
            upper |= s.z_bottom == hi
    if not lower:
        raise ValueError("base_incomplete")
    if not upper:
        raise ValueError("target_incomplete")


def retry(b, model, doc, path):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != model.source_sha256:
        raise ValueError("Несовпадение PDF и модели")
    views, seats = _position(model, doc)
    storeys = list(b.storeys)
    items = [(s, prepare(s, b.key)[1]) for st in storeys for s in st.solids]
    pages = {p.page: p for p in doc.pages}
    rows = []
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        for name, v in views.items():
            plan = v.plan
            pending = {
                k: parts[0]
                for k, parts in plan.uprights.items()
                if len(parts) == 1
                and parts[0].height_mm is None
                and parts[0].reason
                in ("sheet_without_masks", "no_plate_above", "above_plate_missing")
            }
            if not pending or len(plan.tops_mm) != 1:
                continue
            z = plan.tops_mm[0]
            idx = [
                i
                for i, st in enumerate(storeys)
                if any(
                    s.props["Вид"] == name and s.kind.endswith("slab") and s.z_top == z
                    for s in st.solids
                )
            ]
            if len(idx) != 1:
                continue
            i = idx[0]
            host = next(
                s
                for s in storeys[i].solids
                if s.props["Вид"] == name and s.kind.endswith("slab") and s.z_top == z
            )
            n = int(name.split(".")[0])
            page = pdf[n - 1]
            seat = seats[name][0]
            inset = None
            technical = {}
            if any(
                u.reason == "sheet_without_masks" and u.above == name
                for u in pending.values()
            ):
                row = {"view": name, "element": "inset"}
                rows.append(row)
                try:
                    p, proof = find_inset(page, pages[n], v, seat)
                    top = proof["top"]
                    lo = top - proof["thickness"]
                    next_top = min(
                        (
                            s.z_top
                            for s, _ in items
                            if s.kind.endswith("slab") and s.z_top > z
                        ),
                        default=z,
                    )
                    if not z < lo < top < next_top or any(
                        st.elevation_mm == top for st in storeys
                    ):
                        raise ValueError("inset_level_conflict")
                    if any(
                        s.z_top > lo and s.z_bottom < top and p.intersection(q).area > 0
                        for s, q in items
                    ):
                        raise ValueError("inset_clash")
                    label = f"{name}:inset:{top}"
                    plate = solid(
                        host,
                        label,
                        "floor_slab",
                        p,
                        lo,
                        top,
                        "Отдельный план, область заливки, размеры и оси",
                    )
                    plate = replace(
                        plate,
                        props={
                            **plate.props,
                            "Схема": "Техническое пространство",
                            "Масштаб, мм/pt": str(proof["scale"]),
                            "SHA-256 PDF": model.source_sha256,
                        },
                    )
                    storeys.append(
                        ModelStorey(label, "Техническое пространство", top, (plate,))
                    )
                    items.append((plate, p))
                    inset = p
                    row.update(proof, decision="preview", tag=label)
                except (ValueError, ShapelyError) as exc:
                    row.update(decision=str(exc))
            for e in v.elements:
                if e.id not in pending:
                    continue
                u = pending[e.id]
                row = {"view": name, "element": e.id, "source": u.reason}
                rows.append(row)
                try:
                    shape = source(v, seat, e)
                    if (
                        u.share != 1
                        or u.continues
                        or u.above_unconfirmed
                        or u.above_same_fill
                        or plan.repeats.get(e.id)
                    ):
                        raise ValueError("ambiguous_span")
                    kind = _VERTICAL_KINDS.get(bodies._kind(v, e), "vertical")
                    if u.reason == "above_plate_missing":
                        if u.above not in technical:
                            try:
                                technical[u.above] = continuity.context(
                                    pdf, v, u.above, views, seats, items, z
                                )
                            except (ValueError, ShapelyError) as err:
                                technical[u.above] = str(err)
                        ctx = technical[u.above]
                        if isinstance(ctx, str):
                            raise ValueError(ctx)
                        high, blocked, above, proof = ctx
                        row.update(proof)
                        base = next(q for s, q in items if s is host)
                        row.update(
                            continuity.match(
                                shape, z, high, kind, base, blocked, above, items
                            )
                        )
                        why = (
                            "Нижний профиль и продолжение "
                            + row["next"]
                            + ". Заливка техэтажа исключена. Сверить заголовок и отметку"
                        )
                    elif u.reason == "no_plate_above":
                        if (
                            "покрыти" not in (plan.title or "").lower()
                            or len(shape.interiors) != 1
                            or len(pending) != 1
                            or any(s.z_top > z for s, _ in items)
                        ):
                            raise ValueError("not_unique_roof_ring")
                        roof = next(p for s, p in items if s is host)
                        if (
                            roof.geom_type != "Polygon"
                            or shape.intersection(roof).area < 0.99 * shape.area
                            or shape.exterior.hausdorff_distance(roof.exterior) > 10
                        ):
                            raise ValueError("roof_perimeter_unverified")
                        high, refs = roof_details(page, z)
                        row["sections"] = refs
                        why = (
                            "Парапет, габарит по сечениям "
                            + ", ".join(refs)
                            + ". Термовкладыши не вычтены"
                        )
                        kind = "monolith_wall"
                    else:
                        if inset is None or u.above != name:
                            raise ValueError("unresolved_inset")
                        row["inset_distance_mm"] = round(shape.distance(inset), 2)
                        row["inset_overlap_mm2"] = round(
                            shape.intersection(inset).area, 2
                        )
                        check = joint(shape, inset, role="inset")
                        row["inset_check"] = check
                        if not check["clear"] or check["code"] in (
                            "near",
                            "point_touch",
                        ):
                            raise ValueError("inset_joint")
                        tops = [
                            (s, p)
                            for s, p in items
                            if s.kind.endswith("slab")
                            and s.z_bottom > z
                            and p.relate_pattern(shape, "2********")
                        ]
                        if not tops:
                            raise ValueError("no_target")
                        high = min(s.z_bottom for s, p in tops)
                        if high - z != u.candidate_mm:
                            raise ValueError("level_mismatch")
                        # Участок иной толщины может опустить низ перекрытия. Проверяем
                        # исходные маски даже у зон, пока не допущенных в 3D.
                        for plate, poly in tops:
                            if plate.z_bottom != high:
                                continue
                            upper = views[plate.props["Вид"]]
                            local_zones = [
                                (
                                    e.id,
                                    source(upper, seats[upper.key][0], e),
                                    e.details.get("top_mm"),
                                    e.details.get("mm"),
                                )
                                for e in upper.elements
                                if e.element_class in ("zone", "unresolved_zone")
                            ]
                            row.setdefault("local_levels", {})[upper.key] = levels(
                                shape,
                                poly,
                                plate.z_top,
                                plate.z_top - plate.z_bottom,
                                local_zones,
                            )
                            for zone_id, area, _, _ in local_zones:
                                if shape.distance(area) > 5:
                                    continue
                                contact = joint(shape, area, role="zone")
                                row.setdefault("zone_checks", {})[
                                    upper.key + ":" + zone_id
                                ] = contact
                                if not contact["clear"]:
                                    row["zone"] = f"{upper.key}:{zone_id}"
                                    raise ValueError("target_zone_joint")
                        supported(shape, z, high, items)
                        why = (
                            "Вне промежуточного плана. Высота по двум плитам и отметкам"
                        )
                    a = solid(host, f"{name}:{e.id}:1", kind, shape, z, high, why)
                    storeys[i] = replace(storeys[i], solids=(*storeys[i].solids, a))
                    items.append((a, shape))
                    row.update(decision="preview", tag=a.key, height=high - z)
                except (ValueError, ShapelyError) as exc:
                    row.update(decision=str(exc))
    return replace(
        b, storeys=tuple(sorted(storeys, key=lambda s: s.elevation_mm))
    ), rows
