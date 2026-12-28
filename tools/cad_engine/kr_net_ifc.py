"""Отдельный аналитический IFC из черновой группы Quantor. Только призмы в мм."""

import uuid
from pathlib import Path

import ifcopenshell as ifc
from ifcopenshell.util.placement import get_local_placement
from kr_net_layers import check_layers, split_group, volume
from kr_paired_step import matched_stems
from kr_review_files import read_group
from kr_thick_recess import recessed_zone, volume_delta
from shapely import Polygon, from_wkb, get_parts, union_all
from shapely.geometry.polygon import orient


def _guid(seed):
    return ifc.guid.compress(uuid.uuid5(uuid.NAMESPACE_URL, seed).hex)


def _extrude(f, poly, dz, depth):
    def curve(ring):
        pts = [f.createIfcCartesianPoint((x, y)) for x, y in list(ring.coords)[:-1]]
        return f.createIfcPolyline([*pts, pts[0]])

    p = orient(poly)
    outer = curve(p.exterior)
    holes = [curve(h) for h in p.interiors]
    profile = (
        f.createIfcArbitraryProfileDefWithVoids("AREA", None, outer, holes)
        if holes
        else f.createIfcArbitraryClosedProfileDef("AREA", None, outer)
    )
    start = f.createIfcAxis2Placement3D(
        f.createIfcCartesianPoint((0.0, 0.0, float(dz)))
    )
    return f.createIfcExtrudedAreaSolid(
        profile, start, f.createIfcDirection((0.0, 0.0, 1.0)), float(depth)
    )


def _read(e):
    m = get_local_placement(e.ObjectPlacement)
    if (
        any(abs(m[i, j] - (i == j)) > 1e-8 for i in range(3) for j in range(3))
        or m[0, 3]
        or m[1, 3]
    ):
        raise ValueError("unexpected_axes")

    def ring(curve):
        return [p.Coordinates for p in curve.Points]

    data = {}
    for item in e.Representation.Representations[0].Items:
        v = item.Position.Location.Coordinates
        if (
            v[0]
            or v[1]
            or item.ExtrudedDirection.DirectionRatios != (0.0, 0.0, 1.0)
            or item.Position.Axis
            or item.Position.RefDirection
        ):
            raise ValueError("unexpected_sweep")
        lo = float(m[2, 3] + v[2])
        hi = lo + item.Depth
        area = item.SweptArea
        p = Polygon(
            ring(area.OuterCurve), [ring(h) for h in getattr(area, "InnerCurves", ())]
        )
        if not p.is_valid or p.is_empty:
            raise ValueError("bad_profile")
        data.setdefault((lo, hi), []).append(p)
    result = []
    for (lo, hi), shapes in sorted(data.items()):
        s = union_all(shapes)
        if abs(s.area - sum(p.area for p in shapes)) > 1e-4:
            raise ValueError("internal_overlap")
        result.append((lo, hi, s))
    return result


def _props(f, e, row, net, remark):
    for rel in e.IsDefinedBy:
        ps = rel.RelatingPropertyDefinition
        if ps.Name == "Quantor_Geometry":
            for item in ps.Quantities:
                if item.Name == "NetVolume":
                    item.VolumeValue = net
        if ps.Name == "Quantor_Source":
            vals = {
                "Низ, мм": str(row["z0"]),
                "Верх, мм": str(row["z1"]),
                "Статус": "Расчётное разделение. Не для ВОР.",
                "Источник объёма": remark,
                "Снизу": "Сверить по листу",
                "Сверху": "Сверить по листу",
            }
            for prop in ps.HasProperties:
                if prop.Name in vals:
                    prop.NominalValue = f.createIfcText(vals[prop.Name])


def _add(f, g, patch, rows, revision):
    key = _guid(revision + "/" + g + "/" + patch["tag"])
    if key in rows or any(r["tag"] == patch["tag"] for r in rows.values()):
        raise ValueError("duplicate_patch")
    lo, hi = patch["z0"], patch["z1"]
    shape = patch["shape"]
    kind = patch.get("kind", "floor_slab")
    trial = patch.get("basis") == "plan_candidate"
    if trial and (patch.get("accepted") is not False or not patch.get("evidence")):
        raise ValueError("unverified_candidate")
    beam = kind == "beam" and trial
    if not beam and kind not in {"vertical", "floor_slab"}:
        raise ValueError("invalid_kind")
    level_z = patch.get("storey", lo if kind == "vertical" else hi)
    if "storey" in patch and patch.get("basis") not in {
        "drop",
        "rise",
        "transition",
        "step",
        "cap",
        "stem",
        "plan_candidate",
    }:
        raise ValueError("invalid_host")
    source = next(
        (
            r
            for r in rows.values()
            if r["view"] == patch["view"]
            and (r["z1"] if r["kind"].endswith("slab") else r["z0"]) == level_z
        ),
        None,
    )
    if trial and patch.get("host_gid"):
        source = rows[patch["host_gid"]]
        if not source["kind"].endswith("slab") or source["z1"] != level_z:
            raise ValueError("wrong_level")
    if not source and patch.get("basis") != "sections":
        raise ValueError("missing_host")
    host = f.by_guid((source or next(iter(rows.values())))["gid"])
    levels = [x for x in f.by_type("IfcBuildingStorey") if x.Elevation == level_z]
    if not levels:
        buildings = f.by_type("IfcBuilding")
        if len(buildings) != 1 or source:
            raise ValueError("invalid_building")
        building = buildings[0]
        place = f.createIfcLocalPlacement(
            building.ObjectPlacement,
            f.createIfcAxis2Placement3D(
                f.createIfcCartesianPoint((0.0, 0.0, float(level_z)))
            ),
        )
        level = f.createIfcBuildingStorey(
            _guid(key + "/level"),
            None,
            f"Отметка {level_z / 1000:+.3f}",
            None,
            None,
            place,
            None,
            None,
            "ELEMENT",
            float(level_z),
        )
        f.createIfcRelAggregates(
            _guid(key + "/aggregate"), None, None, None, building, [level]
        )
        rel = None
    elif len(levels) == 1 and len(levels[0].ContainsElements) == 1:
        level = levels[0]
        rel = level.ContainsElements[0]
    else:
        raise ValueError("ambiguous_storey")
    loc = f.createIfcLocalPlacement(
        level.ObjectPlacement,
        f.createIfcAxis2Placement3D(
            f.createIfcCartesianPoint((0.0, 0.0, float(lo - level.Elevation)))
        ),
    )
    ctx = host.Representation.Representations[0].ContextOfItems
    body = f.createIfcShapeRepresentation(
        ctx,
        "Body",
        "SweptSolid",
        [_extrude(f, p, 0, hi - lo) for p in get_parts(shape)],
    )
    rep = f.createIfcProductDefinitionShape(None, None, [body])
    vertical = kind == "vertical"
    create = (
        f.createIfcBeam if beam else f.createIfcWall if vertical else f.createIfcSlab
    )
    e = create(
        key,
        None,
        ("Гипотеза · " if trial else "")
        + ("Балка " if beam else "Вертикаль " if vertical else "Участок плиты ")
        + patch["tag"],
        None,
        kind,
        loc,
        rep,
        patch["tag"],
        "BEAM" if beam else "NOTDEFINED" if vertical else "FLOOR",
    )
    if rel is None:
        f.createIfcRelContainedInSpatialStructure(
            _guid(key + "/contain"), None, None, None, [e], level
        )
    else:
        rel.RelatedElements = (*rel.RelatedElements, e)
    v = shape.area * (hi - lo) / 1e9
    q = next(
        p.RelatingPropertyDefinition.Quantities[0]
        for p in host.IsDefinedBy
        if p.RelatingPropertyDefinition.Name == "Quantor_Geometry"
    )
    qty = f.createIfcQuantityVolume("NetVolume", None, q.Unit, v)
    ps = f.createIfcElementQuantity(
        _guid(key + "/vol"), None, "Quantor_Geometry", None, None, [qty]
    )
    f.createIfcRelDefinesByProperties(_guid(key + "/vr"), None, None, None, [e], ps)
    props = {
        "Статус": {
            "plan_candidate": "Гипотеза из плана. Проверить сечение и отметки.",
            "seat": "Нижний участок по двум планам до подошвы плиты.",
            "stem": "Участок опоры между местной и основной отметками.",
            "cap": "Часть опоры за кромкой плиты.",
            "step": "Участок плиты по местной отметке и толщине.",
            "repeated_offset_row": "Вариант по ряду со смещением. Частичный контакт, проверить разрез.",
            "sections": "Плита по двум разрезам.",
            "continuous": "Непрерывная вертикаль до следующего плана. Стык с плитой не разделён.",
            "underside": "Вертикаль до низа плиты.",
            "combined": "Контур плана и грань разреза.",
            "drop": "Местное утолщение по отметке зоны.",
            "rise": "Поправка высоты по подиуму в основании.",
            "transition": "Контур без зоны другой толщины по двум разрезам.",
        }.get(patch.get("basis"), "Участок по замкнутой выноске.")
        + " Не для ВОР.",
        "Вид": patch["view"],
        "Ревизия": revision,
        "Низ, мм": str(lo),
        "Верх, мм": str(hi),
        "Группа осей": g,
    }
    sub = f.createIfcPropertySet(
        _guid(key + "/src"),
        None,
        "Quantor_Source",
        None,
        [
            f.createIfcPropertySingleValue(k, None, f.createIfcText(x), None)
            for k, x in props.items()
        ],
    )
    f.createIfcRelDefinesByProperties(_guid(key + "/sr"), None, None, None, [e], sub)
    rows[key] = {
        "gid": key,
        "view": patch["view"],
        "kind": kind,
        "tag": patch["tag"],
        "volume": v,
        "z0": lo,
        "z1": hi,
        "added": True,
    }
    return key


def export_net(path: Path, dst: Path, patches=(), openings=()):
    meta, rs, s = read_group(path)
    if meta["accepted"] is not False or dst.exists() or path.stem != meta["group"]:
        raise ValueError("draft_required")
    rows = {r["gid"]: dict(r) for r in rs}
    changed, logs = split_group(rs, s)
    from kr_profile_snap import repair_opening

    corrections = {}
    for gid, raw, index in openings:
        r = rows[gid]
        if (
            gid in corrections
            or any(gid in log["gids"] for log in logs)
            or not r["kind"].endswith("slab")
        ):
            raise ValueError("ambiguous_opening")
        candidate = repair_opening(raw, s[gid], index)
        if candidate is None:
            continue
        shape, proof = candidate
        for other, u in rows.items():
            if other == gid or u["z0"] > r["z1"] or u["z1"] < r["z0"]:
                continue
            if shape.relate_pattern(s[other], "2********") != s[gid].relate_pattern(
                s[other], "2********"
            ):
                raise ValueError("changed_neighbors")
        s[gid] = shape
        changed[gid] = [(r["z0"], r["z1"], shape)]
        corrections[gid] = proof
    f = ifc.open(str(path))
    for g, layers in sorted(changed.items()):
        r = rows[g]
        e = f.by_guid(g)
        z = r["z0"]
        if get_local_placement(e.ObjectPlacement)[2, 3] != z:
            raise ValueError("unexpected_placement")
        rep = e.Representation.Representations[0]
        rep.Items = [
            _extrude(f, p, a - z, b - a)
            for a, b, poly in layers
            for p in get_parts(poly)
        ]
        r.update(
            z0=min(a for a, _, _ in layers),
            z1=max(b for _, b, _ in layers),
            volume=volume(layers),
            source_m3=r["volume"],
            normalized=True,
        )
        _props(
            f,
            e,
            r,
            r["volume"],
            "Уточнено отверстие по контуру до округления."
            if g in corrections
            else "По слоям без повторов с контролем связности. Границы работ требуют согласования.",
        )
    add = {}
    raised = {}
    steps = {}
    patches = list(patches)
    allowed_stems = set()
    for patch in patches:
        lo, hi, p = patch["z0"], patch["z1"], patch["shape"]
        if (
            not p.is_valid
            or p.is_empty
            or lo >= hi
            or any(
                a < hi and b > lo and p.relate_pattern(v, "2********")
                for g, v in s.items()
                for a, b in [(rows[g]["z0"], rows[g]["z1"])]
            )
        ):
            raise ValueError("invalid_patch")
        if patch.get("basis") == "step":
            paired = matched_stems(patch, patches, rows, s)
            allowed_stems.update((patch["tag"], key) for key in paired)
            src = patch["source"]
            host = rows[src]
            t = host["z1"]
            d = patch["detail"]
            thick = patch.get("thick") is True
            if thick:
                crossing = patch["crossing"]
                if any(
                    rows[m]["kind"] != "vertical"
                    or rows[m]["z1"] != host["z0"]
                    or rows[m]["z0"] > lo
                    for m in crossing
                ):
                    raise ValueError("unproven_crossing")
                expected = recessed_zone(
                    s[src],
                    from_wkb(patch["zone"]),
                    d,
                    host["z0"],
                    t,
                    [s[patch["mate"]]],
                    [s[m] for m in paired],
                    [s[m] for m in crossing],
                )
                if expected is None or not p.equals(expected):
                    raise ValueError("unproven_thick_recess")
            if (
                (src in changed and src not in steps)
                or host["kind"] != "floor_slab"
                or host["view"] != patch["view"]
                or not s[src].covers(p)
                or not hi < host["z0"]
                or not d.get("label_pt")
                or d.get("closed_share", 0) < 0.98
                or d.get("plate_top_mm") != t
                or d.get("top_mm") != hi
                or hi - lo != d.get("mm")
                or t - host["z0"] != d.get("plate_mm")
                or (not thick and d["mm"] != d["plate_mm"])
                or patch["storey"] != t
                or patch.get("accepted") is not False
                or rows[patch["mate"]]["z1"] != lo
                or not p.covers(s[patch["mate"]])
                or any(
                    k != src
                    and k not in paired
                    and v["z1"] > lo
                    and v["z0"] <= t
                    and p.relate_pattern(s[k], "2********")
                    for k, v in rows.items()
                )
            ):
                raise ValueError("unproven_step")
            rem = s[src].difference(p)
            if (
                rem.is_empty
                or not rem.is_valid
                or not rem.union(p).equals(s[src])
                or rem.intersection(p).area > 1e-5
            ):
                raise ValueError("unsafe_step")
            thickness = t - host["z0"]
            steps[src] = host["volume"]
            obj = f.by_guid(src)
            if get_local_placement(obj.ObjectPlacement)[2, 3] != host["z0"]:
                raise ValueError("wrong_level")
            obj.Representation.Representations[0].Items = [
                _extrude(f, a, 0, thickness) for a in get_parts(rem)
            ]
            s[src] = rem
            host["volume"] = rem.area * thickness / 1e9
            if (
                abs(
                    steps[src]
                    + volume_delta(p, d)
                    - host["volume"]
                    - p.area * (hi - lo) / 1e9
                )
                > 1e-7
            ):
                raise ValueError("step_volume")
            changed[src] = [(host["z0"], t, rem)]
            _props(f, obj, host, host["volume"], "Участок выделен по местной отметке.")
        if patch.get("basis") == "rise":
            key = patch["source"]
            r = rows[key]
            if (
                key in changed
                or r["z1"] != lo
                or r["kind"] not in {"vertical", "monolith_wall", "monolith_column"}
                or not p.equals(s[key])
                or r["view"] != patch["view"]
                or not patch["marks"]
                or patch["storey"] != r["z0"]
            ):
                raise ValueError("unproven_rise")
            e = f.by_guid(key)
            rep = e.Representation.Representations[0]
            if get_local_placement(e.ObjectPlacement)[2, 3] != r["z0"]:
                raise ValueError("shifted_rise")
            rep.Items = [_extrude(f, item, 0, hi - r["z0"]) for item in get_parts(p)]
            r.update(z1=hi, volume=p.area * (hi - r["z0"]) / 1e9)
            _props(
                f,
                e,
                r,
                r["volume"],
                "Контакт по локальной отметке основания. Зона "
                + ", ".join(patch["marks"]),
            )
            raised[key] = patch["marks"]
            changed[key] = [(r["z0"], hi, p)]
            continue
        if patch.get("basis") == "stem":
            allowed_stems.remove((patch["step"], patch["mate"]))
        key = _add(f, path.stem, patch, rows, meta["revision_id"])
        s[key] = p
        add[key] = patch["tag"]
    if allowed_stems:
        raise ValueError("missing_stem")
    dst.parent.mkdir(exist_ok=True, parents=True)
    tmp = dst.with_suffix(".partial.ifc")
    f.write(str(tmp))
    obj = ifc.open(str(tmp))
    if {e.GlobalId for e in obj.by_type("IfcElement")} != set(rows):
        raise ValueError("missing_id")
    old = {r["gid"]: r for r in rs}
    layers = {}
    for item in logs:
        keys = item["gids"]
        before = {g: [(old[g]["z0"], old[g]["z1"], s[g])] for g in keys}
        after = {g: _read(obj.by_guid(g)) for g in keys}
        check_layers(before, after)
        layers.update(after)
    for key in [*add, *corrections, *raised, *steps]:
        r = rows[key]
        layers[key] = _read(obj.by_guid(key))
        check_layers({key: [(r["z0"], r["z1"], s[key])]}, {key: layers[key]})
    for key, data in layers.items():
        e = obj.by_guid(key)
        q = next(
            p.RelatingPropertyDefinition.Quantities[0]
            for p in e.IsDefinedBy
            if p.RelatingPropertyDefinition.Name == "Quantor_Geometry"
        )
        if (
            abs(volume(data) - rows[key]["volume"]) > 1e-7
            or abs(volume(data) - q.VolumeValue) > 1e-7
        ):
            raise ValueError("wrong_volume")
    tmp.replace(dst)
    return [
        {
            "gid": g,
            "tag": r["tag"],
            "view": r["view"],
            "kind": r["kind"],
            "z0": r["z0"],
            "z1": r["z1"],
            "volume": r["volume"],
        }
        for g, r in rows.items()
    ], {
        "group": path.stem,
        "accepted": False,
        "logs": logs,
        "changed": sorted(changed),
        "added": add,
        "holes": corrections,
        "raised": raised,
    }
