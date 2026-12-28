"""Аналитическое восстановление пропущенных вертикалей по соседним планам, мм.

При отсутствии определённого низа плиты считаем непрерывный бетон в
габарите нижней вертикали до отметки следующего плана. Не разделяем объём
между стеной и плитой без её контура. Неполное опирание отмечается отдельно.
"""

from math import isfinite

from kr_section_windows import measure
from shapely import STRtree, union_all


def section_depth(polygons, top, gauges, cuts):
    """Два независимых направления и листа, одна номинальная толщина."""
    results = []
    for depth in sorted(set(gauges)):
        if not isfinite(depth) or depth <= 0:
            raise ValueError("invalid_depth")
        records = []
        for page, plan, line, hit, scale, tips, edges in cuts:
            proof = measure(
                polygons, plan, line, hit, scale, top - depth, top, tips, edges, True
            )
            if proof:
                records.append({"page": page, "grid": hit["grid"], "proof": proof})
        if any(
            a["page"] != b["page"] and a["grid"] != b["grid"]
            for a in records
            for b in records
        ):
            results.append(
                {"mm": depth, "top": top, "proof": records, "accepted": False}
            )
    return results[0] if len(results) == 1 else None


def _validate(shapes):
    values = list(shapes.values())
    if not values or any(
        p.is_empty
        or not p.is_valid
        or p.geom_type not in ("Polygon", "MultiPolygon")
        or p.area <= 0
        for p in values
    ):
        raise ValueError("invalid_profile")
    tree = STRtree(values)
    if any(
        p.relate_pattern(values[j], "2********")
        for i, p in enumerate(values)
        for j in tree.query(p)
        if j > i
    ):
        raise ValueError("overlapping_profiles")


def supports(view, levels, lower, footing, upper, *, underside=False):
    """Один интервал соседних уровней. Профили уже приведены к осям модели.

    Разрешаем диагональ ячейки сетки 1 мм только для взаимно однозначных
    совпадений. При обрезке по подтверждённому низу не меняем профиль.
    """
    if (
        len(levels) != 2
        or not all(isfinite(x) for x in levels)
        or levels[0] >= levels[1]
    ):
        raise ValueError("invalid_interval")
    _validate(lower)
    _validate(upper)
    _validate({"base": footing})
    candidates = {}
    hits = {}
    for i, p in sorted(lower.items()):
        hits[i] = [j for j, q in upper.items() if p.relate_pattern(q, "2********")]
    for i, p in sorted(lower.items()):
        neighbors = hits[i]
        if not neighbors or p.intersection(footing).area < p.area * 0.5:
            continue
        matched = union_all([upper[j] for j in neighbors])
        if not underside and p.intersection(matched).area < 0.5 * p.area:
            continue
        shift = 0.0
        if (
            not underside
            and len(neighbors) == 1
            and sum(neighbors[0] in ids for ids in hits.values()) == 1
        ):
            q = upper[neighbors[0]]
            distance = p.hausdorff_distance(q)
            if (
                0 < distance <= 2**0.5
                and p.symmetric_difference(q).area <= 0.005 * p.area
                and p.buffer(2**0.5).covers(q)
                and q.buffer(2**0.5).covers(p)
                and p.geom_type == q.geom_type == "Polygon"
                and not p.interiors
                and not q.interiors
                and q.intersection(footing).area >= q.area * 0.5
            ):
                p = q
                shift = distance
        # Стена может разделиться на несколько ветвей этажом выше.
        # Берём лишь микровыступы, принадлежащие одной и той же проекции.
        if not underside and len(neighbors) > 1 and p.geom_type == "Polygon":
            for j in sorted(neighbors):
                q = upper[j]
                if (
                    p.covers(q)
                    or not p.buffer(2**0.5).covers(q)
                    or sum(j in ids for ids in hits.values()) != 1
                    or q.difference(p).area > 0.005 * q.area
                ):
                    continue
                merged = p.union(q)
                if (
                    merged.geom_type == "Polygon"
                    and merged.is_valid
                    and _same_holes(p, merged)
                    and merged.minimum_clearance >= 0.25
                    and not any(
                        merged.relate_pattern(other, "2********")
                        for k, other in lower.items()
                        if k != i
                    )
                ):
                    shift = max(shift, p.hausdorff_distance(merged))
                    p = merged
        candidates[i] = {
            "view": view,
            "tag": f"{view}:{i}:span",
            "shape": p,
            "kind": "vertical",
            "z0": levels[0],
            "z1": levels[1],
            "neighbors": sorted(neighbors),
            "snap_mm": shift,
            "accepted": False,
            "basis": "underside" if underside else "continuous",
        }
    if candidates:
        _validate({i: r["shape"] for i, r in candidates.items()})
    return list(candidates.values())


def _same_holes(a, b):
    from shapely import Polygon, get_parts

    def holes(p):
        return union_all([Polygon(h) for v in get_parts(p) for h in v.interiors])

    return holes(a).equals(holes(b))


def seat_plate(shape, depth, top, walls, upper):
    """Вычитаем только сквозные участки. Шов до 1 мм разрешён между
    двумя опорами на той же прямой при наличии третьего контура сверху."""
    from shapely import box, get_parts

    if not isfinite(depth) or depth <= 0 or not shape.is_valid or shape.is_empty:
        raise ValueError("invalid_slab")
    result = []
    through = []
    for src in walls:
        r = src.copy()
        if r["z1"] != top or r["z0"] >= top - depth:
            raise ValueError("wrong_level")
        if shape.covers(r["shape"]):
            r["z1"] = top - depth
            r["basis"] = "underside"
        else:
            through.append(r["shape"])
        result.append(r)
    cut = union_all(through)
    net = shape.difference(cut)
    if not net.is_valid or net.is_empty:
        raise ValueError("empty_plate")
    residue = union_all(list(upper.values())).difference(net.union(cut))
    for part in get_parts(residue):
        x, y, X, Y = part.bounds
        if (
            not part.equals(box(x, y, X, Y))
            or min(X - x, Y - y) > 1
            or max(X - x, Y - y) < 10
        ):
            continue
        from shapely import LineString

        ends = (
            ([(x, y), (X, y)], [(x, Y), (X, Y)])
            if X - x < Y - y
            else ([(x, y), (x, Y)], [(X, y), (X, Y)])
        )
        if not all(cut.covers(LineString(pair)) for pair in ends):
            continue
        if net.boundary.intersection(part.boundary).length != max(X - x, Y - y):
            continue
        new = net.union(part)
        if (
            new.is_valid
            and _same_holes(net, new)
            and len(get_parts(new)) == len(get_parts(net))
        ):
            net = new
    return result, net
