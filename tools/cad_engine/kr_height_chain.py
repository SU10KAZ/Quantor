"""Аудит спорной высоты по всем слоям тела. Размеры в мм, решений инженера нет.

Предложение снимается, только если столб бетона под исходным профилем непрерывен до
отметки разреза, все торцы тела опёрты полностью и подошва плиты стоит на этой отметке.
"""

from itertools import pairwise
from math import isfinite

from shapely import Polygon, get_parts, union_all

# Запись профиля IFC — 0,001 мм (kr_level_detail.separate_boundary). Остаток шире
# удвоенного допуска считается настоящим зазором или пересечением.
TOL = 0.002
# Невязка контуров с разных листов, предел из kr_level_detail.common_profile.
SOFFIT = 8
CODES = {
    "change": {"ok"},
    "blocked": {"base_incomplete", "lost_contact"},
    "conflict": {"ok", "base_incomplete", "lost_contact"},
}


def _level(value):
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not isfinite(value)
    ):
        raise ValueError("invalid_level")
    return round(float(value), 3)


def _prism(lo, hi, shape):
    lo, hi = _level(lo), _level(hi)
    if lo >= hi:
        raise ValueError("invalid_height")
    if (
        getattr(shape, "geom_type", None) not in ("Polygon", "MultiPolygon")
        or not shape.is_valid
        or not isfinite(shape.area)
        or shape.area <= 0
    ):
        raise ValueError("invalid_profile")
    return lo, hi, shape


def _flat(shapes):
    """Только площади: линии и точки касания в расчёт не идут."""
    parts = [p for s in shapes for p in get_parts(s) if p.geom_type == "Polygon"]
    return union_all(parts) if parts else Polygon()


def _solid(shape, tol=TOL):
    return not shape.is_empty and not shape.buffer(-tol).is_empty


def _minus(shape, *others):
    for other in others:
        if not other.is_empty:
            shape = _flat([shape.difference(other)])
    return shape


def _inputs(item, layers, below, above):
    kind, code, gid = item.get("type"), item.get("code"), item.get("gid")
    if code not in CODES.get(kind, ()):
        raise ValueError("unsupported_item")
    if not isinstance(gid, str) or not gid:
        raise ValueError("invalid_gid")
    z0, z1, target = (_level(item.get(k)) for k in ("z0", "z1", "target"))
    if (
        z0 >= z1
        or target <= z0
        or target == z1
        or (code == "lost_contact" and target > z1)
    ):
        raise ValueError("invalid_target")
    own = [_prism(*layer) for layer in layers]
    if not own:
        raise ValueError("missing_layers")
    others = []
    for key, lo, hi, shape in [*below, *above]:
        if not isinstance(key, str) or not key or key == gid:
            raise ValueError("invalid_neighbor")
        others.append((key, *_prism(lo, hi, shape)))
    source = item.get("profile")
    if source is not None:
        _prism(z0, z1, source)
    return z0, z1, target, own, others, source


def assess(item, layers, below, above):
    """Проверить, осталось ли что менять в высоте. reason=None — замечание остаётся.

    reason: applied — тело уже доходит до отметки разреза; occupied — до неё стоит
    бетон соседних тел, удлинение его повторит; replaced — срезанный верх занят
    соседним бетоном. item["profile"] — необязательный исходный профиль тела: без него
    подрезка на всю высоту по слоям не видна. Списки below и above должны содержать все
    тела под профилем от основания до большей из отметок z1 и target.
    """
    result = {"reason": None, "accepted": False, "geometry": None}
    try:
        z0, z1, target, own, others, source = _inputs(item, layers, below, above)
    except ValueError as exc:
        return {
            **result,
            "check": "invalid_input",
            "failures": ["invalid_input"],
            "detail": str(exc),
        }

    profile = _flat([source] if source is not None else [s for _, _, s in own])
    near = []
    for key, lo, hi, shape in others:
        clip = _flat([shape.intersection(profile)])
        if _solid(clip):
            near.append((key, lo, hi, clip))
    bottom, top = min(lo for lo, _, _ in own), max(hi for _, hi, _ in own)
    end, change = max(z1, target), sorted((z1, target))

    failures = []
    missing, overlaps = [], []
    faces = {"base": [0.0, 0.0], "top": [0.0, 0.0]}
    support = {"base": set(), "top": set()}
    occupied = kept = 0.0
    duplicate = False

    def fail(code):
        if code not in failures:
            failures.append(code)

    def face(side, z, shape, cover):
        """Торец тела на отметке z и бетон соседей с другой стороны."""
        if not _solid(shape):
            return
        bare = _minus(shape, cover)
        faces[side][0] += shape.area
        faces[side][1] += bare.area
        if _solid(bare):
            fail(side + "_incomplete")
        for key, lo, hi, clip in near:
            beyond = lo < z <= hi if side == "base" else lo <= z < hi
            if beyond and _solid(clip.intersection(shape)):
                support[side].add(key)

    if bottom < z0:
        fail("base_changed")
    if top > target:
        fail("above_target")
    if source is not None and any(_solid(_minus(s, profile)) for _, _, s in own):
        fail("outside_profile")

    levels = {z0, z1, target}
    levels |= {z for lo, hi, _ in own for z in (lo, hi)}
    levels |= {z for _, lo, hi, _ in near for z in (lo, hi)}
    last_own = last_other = Polygon()
    for a, b in pairwise(sorted(levels)):
        active = [s for lo, hi, s in own if lo <= a and hi >= b]
        mine = _flat(active)
        beside = [(k, s) for k, lo, hi, s in near if lo <= a and hi >= b]
        other = _flat([s for _, s in beside])
        if _solid_repeat(active):
            fail("internal_overlap")
        for key, shape in beside:
            common = _flat([shape.intersection(mine)])
            if _solid(common):
                fail("overlap")
                overlaps.append({"gid": key, "z0": a, "z1": b, "area": common.area})
        face("base", a, _minus(mine, last_own), last_other)
        face("top", a, _minus(last_own, mine), other)
        if z0 <= a and b <= end:
            hole = _minus(profile, mine, other)
            if _solid(hole):
                # Ниже прежнего верха бетон был и пропал, выше — его ещё не было.
                code = "lost_material" if b <= z1 else "gap_to_target"
                fail(code)
                missing.append({"code": code, "z0": a, "z1": b, "area": hole.area})
        if change[0] <= a and b <= change[1]:
            occupied += other.area * (b - a) / 1e9
            kept += mine.area * (b - a) / 1e9
            duplicate |= _solid(other)
        last_own, last_other = mine, other
    face("top", max(levels), last_own, Polygon())

    # Граница расчётных слоёв внутри одной толщи плиты разрез не подтверждает: нужна
    # видимая подошва на его отметке. Бетон, проходящий эту отметку насквозь, — спор.
    plate = _flat([s for _, lo, _, s in others if lo == target])
    plate_open = _minus(profile, plate)
    if _solid(plate_open):
        fail("target_incomplete")
    under = _flat(
        [s for lo, hi, s in own if lo < target <= hi]
        + [s for _, lo, hi, s in others if lo < target <= hi]
    )
    touching = [p for p in get_parts(plate) if _solid(p.intersection(profile))]
    if any(lo < target < hi for _, lo, hi, _ in near) or not all(
        _solid(_minus(p, under), SOFFIT) for p in touching
    ):
        fail("section_conflict")

    extends = target > z1
    if not failures:
        result["geometry"] = (
            "replaced" if not extends else "occupied" if duplicate else "applied"
        )
    if item["type"] == "conflict":
        # Второе показание разреза в карточку не входит, геометрией спор не закрыть.
        fail("section_dispute")
    if not failures:
        result["reason"] = result["geometry"]

    def share(total, bare):
        return round(1 - bare / total, 6) if total else None

    return {
        **result,
        "check": failures[0] if failures else "ok",
        "failures": failures,
        "profile": "layers" if source is None else "source",
        "z0": bottom,
        "z1": top,
        "target": target,
        "base_share": share(*faces["base"]),
        "top_share": share(*faces["top"]),
        "target_share": share(profile.area, plate_open.area),
        "base": sorted(support["base"]),
        "top": sorted(support["top"]),
        "missing": missing,
        "overlaps": overlaps,
        # Между прежним верхом и отметкой разреза: бетон соседей и самого тела.
        "occupied_m3": occupied,
        "own_m3": kept,
        # Удлинение повторит чужой бетон. Само по себе замечание не снимает.
        "impossible": extends and duplicate,
    }


def _solid_repeat(shapes):
    return any(
        _solid(a.intersection(b)) for i, a in enumerate(shapes) for b in shapes[:i]
    )
