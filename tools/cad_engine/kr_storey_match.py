"""Отбор нижних вертикалей под верхние при разном разбиении планов, мм.

Путь считаем снизу: плита -> нижняя вертикаль -> верхняя. Геометрию не меняем,
решение не принимаем. Разбиение плана не влияет на результат: сравниваем
верхний контур с объединением нижних, а не пары по одной.
"""

from shapely import Polygon, STRtree, get_parts, union_all

# Диагональ миллиметровой ячейки: более узкая полоса считается округлением.
GRID = 2**0.5
# Та же доля, что в kr_interstorey.supports.
SHARE = 0.5


def _check(shape):
    if (
        shape.is_empty
        or not shape.is_valid
        or shape.geom_type not in ("Polygon", "MultiPolygon")
        or shape.area <= 0
    ):
        raise ValueError("invalid_profile")


def _thick(shape):
    """Есть участок шире погрешности округления."""
    return not shape.buffer(-GRID / 2, join_style="mitre").is_empty


def _voids(shape):
    """Отверстия без материала, стоящего внутри них."""
    rings = [Polygon(h) for p in get_parts(shape) for h in p.interiors]
    return union_all(rings).difference(shape)


def _overlapping(shapes):
    ids = list(shapes)
    values = [shapes[i] for i in ids]
    bad = set()
    if not values:
        return bad
    tree = STRtree(values)
    for i, p in enumerate(values):
        for j in tree.query(p):
            if j > i and p.relate_pattern(values[j], "2********"):
                bad |= {ids[i], ids[j]}
    return bad


def _weak(shape, material):
    """Каждая отдельная часть должна опираться, а не только сумма."""
    return any(p.intersection(material).area < SHARE * p.area for p in get_parts(shape))


def _seat(shape, footing, voids):
    if _thick(shape.intersection(voids)):
        return "opening"
    return "weak_base" if _weak(shape, footing) else None


def _row(code, ids=(), coverage=0.0, full=False):
    return {
        "ids": sorted(ids),
        "coverage": 1.0 if full else min(1.0, max(0.0, coverage)),
        "code": code,
        "accepted": False,
        "full": full,
    }


def _resolve(shape, lower, near, footing, voids, seats, bad):
    touching = [i for i in near if shape.relate_pattern(lower[i], "2********")]
    hits = [i for i in touching if _thick(shape.intersection(lower[i]))]
    if not hits:
        return _row("weak_contact" if touching else "no_contact")
    if any(i in bad for i in hits):
        return _row("overlap")

    good = [i for i in hits if seats[i] is None]
    material = union_all([lower[i] for i in good])
    path = shape.intersection(material).intersection(footing)
    coverage = path.area / shape.area
    if (
        any(seats[i] == "opening" for i in hits)
        or _thick(shape.intersection(voids))
        or _thick(shape.intersection(_voids(material)))
    ):
        return _row("opening", coverage=coverage)
    if _weak(shape, path):
        code = "weak_contact" if len(good) == len(hits) else "weak_base"
        return _row(code, coverage=coverage)

    # Полнота проверяется по исходным контурам, без построенных пересечений.
    if (
        material.covers(shape)
        and footing.covers(shape)
        and all(footing.covers(lower[i]) for i in good)
    ):
        return _row("full", good, full=True)
    if not _thick(shape.difference(path)):
        hanging = any(_thick(lower[i].difference(footing)) for i in good)
        return _row("base_partial" if hanging else "rounding", good, coverage)

    # Верхний контур задел края разных опор, ни одна не является основной.
    contacts = [(shape.intersection(lower[i]).area, lower[i].area) for i in good]
    if not any(a >= SHARE * min(shape.area, own) for a, own in contacts):
        return _row("ambiguous", coverage=coverage)
    return _row("partial", good, coverage)


def match(lower, upper, footing):
    """Подобрать нижние вертикали для каждой верхней.

    Все контуры в одной системе осей, мм. `coverage` — доля площади верхней
    вертикали, под которой есть и годная нижняя, и плита. `full` — то же без
    допуска, причём сами нижние целиком стоят на плите.

    С непустым `ids`: full, rounding (зазор не шире диагонали ячейки 1 мм),
    partial, base_partial (нижняя частично вне плиты).
    С пустым `ids`: no_contact, weak_contact, weak_base, opening, overlap,
    ambiguous. `coverage` при отказе носит справочный характер.
    """
    for shape in [*lower.values(), *upper.values(), footing]:
        _check(shape)
    voids = _voids(footing)
    seats = {i: _seat(p, footing, voids) for i, p in lower.items()}
    bad = _overlapping(lower)
    clash = _overlapping(upper)
    ids = list(lower)
    tree = STRtree([lower[i] for i in ids])
    result = {}
    for key, shape in upper.items():
        if key in clash:
            result[key] = _row("overlap")
            continue
        near = sorted(ids[j] for j in tree.query(shape))
        result[key] = _resolve(shape, lower, near, footing, voids, seats, bad)
    return result
