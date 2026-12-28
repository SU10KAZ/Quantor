"""Контрольный экспорт КР. Проверка топологии в CAD, исходный контур остаётся в масках."""

from dataclasses import replace

from app.services.model_ifc import ModelSolid
from shapely import Polygon, make_valid, set_precision, union_all


def polygons(g):
    if g.geom_type == "Polygon":
        if not g.is_empty:
            yield g
    elif hasattr(g, "geoms"):
        for member in g.geoms:
            yield from polygons(member)


def prepare(s: ModelSolid, group: str):
    if s.extra_profiles:
        raise ValueError("Повторная обработка")
    source = Polygon(s.shell, s.holes)
    if not source.is_valid:
        shell = Polygon(s.shell)
        hull = shell if shell.is_valid else union_all(list(polygons(make_valid(shell))))
        if any(make_valid(Polygon(h)).difference(hull).area > 0.0001 for h in s.holes):
            raise ValueError(f"{group} {s.key} отверстие за пределами контура")
    minimum = 0.001 if s.precise_voids else 1.0
    if s.precise_voids and (
        not source.is_valid or any(Polygon(h).area < minimum for h in s.holes)
    ):
        raise ValueError("Повреждение уточнённого профиля")
    if any(0.0001 < Polygon(h).area < minimum for h in s.holes):
        raise ValueError(f"{group} {s.key} отверстие меньше точности экспорта")
    fixed = source if source.is_valid else union_all(list(polygons(make_valid(source))))
    fixed = set_precision(fixed, 0.001)
    if fixed.is_empty or not fixed.is_valid or abs(fixed.area - source.area) > 100:
        raise ValueError(
            f"{group} {s.key} изменение площади больше 100 мм² или ошибка контура"
        )
    parts = []
    for p in polygons(fixed):
        if p.area < 1:
            continue
        coords = list(p.exterior.coords)[:-1]
        holes = [list(r.coords)[:-1] for r in p.interiors if Polygon(r).area >= minimum]
        parts.append((coords, holes))
    parts.sort(key=lambda pair: -Polygon(*pair).area)
    if not parts:
        raise ValueError("Нет профиля")
    final = union_all([Polygon(*pair) for pair in parts])
    if (
        not final.is_valid
        or final.symmetric_difference(fixed).area > 3
        or abs(final.area - source.area) > 100
    ):
        raise ValueError(f"{group} {s.key} не удалось сохранить контуры")
    if s.precise_voids and (len(parts) != 1 or len(parts[0][1]) != len(s.holes)):
        raise ValueError("Изменилось число отверстий")
    props = dict(s.props)
    props["Группа осей"] = group
    props["Геометрия"] = (
        "Местные отметки, координаты группы. Соседние файлы не совмещены."
    )
    props["Низ, мм"] = str(s.z_bottom)
    props["Верх, мм"] = str(s.z_top)
    props["Источник объёма"] = (
        "Профиль КР за вычетом отверстий × высота. Для проверки геометрии, не ВОР."
    )
    if not source.is_valid or abs(source.area - final.area) > 0.001:
        props["Контур"] = "Топология нормализована для IFC. Проверить по маске."
        props["Изменение площади, мм²"] = f"{final.area - source.area:+.4f}"
    return replace(
        s,
        shell=parts[0][0],
        holes=parts[0][1],
        props=props,
        extra_profiles=tuple(parts[1:]),
        report_shape_volume=True,
    ), final


def remove_repeat(s, shape, owner, area_m2, source_view):
    """Только подтверждённый повтор. Отклонить неоднозначные участки и полное поглощение."""
    actual = shape.intersection(owner).area
    if (
        actual <= 0
        or area_m2 <= 0
        or abs(actual - area_m2 * 1e6) > min(0.001 * actual, 200000)
    ):
        raise ValueError(f"{s.key}: площадь повтора расходится с маской")
    remaining = set_precision(shape.difference(owner), 0.001)
    if not remaining.is_valid or remaining.is_empty or remaining.area < 1:
        raise ValueError(f"{s.key}: вырожденный остаток")
    if (
        remaining.intersection(owner).area > 1
        or remaining.union(owner).symmetric_difference(shape.union(owner)).area > 100
    ):
        raise ValueError(f"{s.key}: изменилось покрытие")
    parts = []
    for p in polygons(remaining):
        if p.area < 1 or any(Polygon(r).area < 1 for r in p.interiors):
            raise ValueError(f"{s.key}: недопустимая часть после вычета")
        parts.append(
            (list(p.exterior.coords)[:-1], [list(h.coords)[:-1] for h in p.interiors])
        )
    parts.sort(key=lambda pair: -Polygon(*pair).area)
    props = dict(s.props)
    props["Повтор снят в IFC"] = (
        f"Оставлен на виде {source_view}. Исключено {actual / 1e6:.6f} м² пересечения."
    )
    return replace(
        s,
        shell=parts[0][0],
        holes=parts[0][1],
        extra_profiles=tuple(parts[1:]),
        props=props,
    ), remaining


def apply_repeats(solids, prisms, records, repeats):
    """Сверить связь с первичной маской и найти единственного владельца повтора."""
    for p in prisms:
        if not p.slab:
            continue
        row = records[p.index]
        key = (row["view"], row["tag"].rsplit(":", 1)[0].split(":", 1)[1], p.top)
        links = repeats.get(key, [])
        if (
            len(links) != 1
            or "Площадь посчитана на другом листе, м²" not in solids[p.index].props
        ):
            continue
        link = links[0]
        if link.sheet == row["view"]:
            continue
        owners = [
            q
            for q in prisms
            if q.slab
            and records[q.index]["view"] == link.sheet
            and q.top == p.top
            and q.bottom == p.bottom
            and records[q.index]["kind"] == row["kind"]
            and q.polygon.intersection(p.polygon).area > 0
            and not records[q.index]["ambiguous"]
        ]
        if len(owners) != 1:
            continue
        owner = owners[0]
        try:
            s, shape = remove_repeat(
                solids[p.index], p.polygon, owner.polygon, link.area_m2, link.sheet
            )
        except ValueError as exc:
            row["unresolved_repeat"] = str(exc)
            continue
        solids[p.index] = s
        prisms[p.index] = replace(p, polygon=shape)
        row["owner"] = records[owner.index]["gid"]
        row["repeat_m3"] = (p.polygon.area - shape.area) * (p.top - p.bottom) / 1e9
        row["volume"] = shape.area * (p.top - p.bottom) / 1e9
        row["extra"] = len(s.extra_profiles)
