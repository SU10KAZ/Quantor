"""Локальный низ верхней плиты над профилем вертикали. Только анализ, контуры не меняются.

Участок (zone) внутри основного контура заменяет отметку и толщину плиты своими.
Низ подтверждён, только если он один под всей площадью профиля. Допуска нет: заход
любой положительной площади учитывается, касание ребром или точкой — нет.

Код `level` — низ подтверждён. Отказы, в `code` попадает первый по порядку списка:
  invalid_profile, invalid_slab, invalid_zone  негодная геометрия, анализ не выполнен
  hole           часть профиля над отверстием плиты
  uncovered      часть профиля за контуром плиты
  unknown_level  у участвующей части нет верха или положительной толщины
  zone_conflict  участки с разным верхом или толщиной накладываются в пределах профиля
  step           под профилем разные отметки низа

Участок не закрывает отверстие и не продолжает плиту за контур: такое расхождение
исходных фигур решает человек. Негодный участок запрещает результат, где бы он ни был.
"""

from collections.abc import Iterable
from itertools import combinations
from math import inf, isfinite
from typing import TypeGuard

from kr_joint_check import _areas, _overlaps
from shapely import MultiPolygon, Polygon, unary_union

Shape = Polygon | MultiPolygon
Level = int | float | None


def _valid(g, types=(Polygon, MultiPolygon)) -> bool:
    return isinstance(g, types) and not g.is_empty and g.is_valid and 0 < g.area < inf


def _number(x) -> TypeGuard[int | float]:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x)


def _bottom(top: Level, thickness: Level) -> Level:
    if not _number(top) or not _number(thickness) or thickness <= 0:
        return None
    return top - thickness


def _result(parts: list[dict], details: list[dict], bottom: Level = None) -> dict:
    return {
        "code": details[0]["code"] if details else "level",
        "ok": not details,
        "bottom_mm": None if details else bottom,
        "parts": parts,
        "details": details,
    }


def _missing(profile: Polygon, slab: Shape) -> dict:
    gap = profile.difference(slab)
    holes = [Polygon(r) for p in _areas(slab) for r in p.interiors]
    return {
        "code": "hole" if any(_overlaps(gap, h) for h in holes) else "uncovered",
        "area_mm2": gap.area,
    }


def _conflicts(profile: Polygon, zones: list[tuple]) -> list[dict]:
    found = []
    for (a, p, *level_a), (b, q, *level_b) in combinations(zones, 2):
        if level_a == level_b or not _overlaps(p, q):
            continue
        common = MultiPolygon(_areas(p.intersection(q)))
        # Наложение есть, а общая часть выродилась при округлении: считаем конфликтом.
        if common.is_empty or _overlaps(profile, common):
            area = profile.intersection(common).area
            found.append({"code": "zone_conflict", "ids": [a, b], "area_mm2": area})
    return found


def levels(
    profile: Polygon,
    slab: Shape,
    deck: Level,
    thickness: Level,
    zones: Iterable[tuple[str, Shape, Level, Level]],
) -> dict:
    """Низ плиты над профилем, координаты и отметки в мм.

    deck и thickness — верх и толщина основного контура, нужны только там, где профиль
    не закрыт участками. zones — (id, контур, верх, толщина).

    В `parts` основной контур имеет id None. Участки одного уровня могут накладываться,
    поэтому сумма площадей частей бывает больше площади профиля.
    """
    zones = list(zones)
    invalid = []
    if not _valid(profile, Polygon):
        invalid.append({"code": "invalid_profile"})
    if not _valid(slab):
        invalid.append({"code": "invalid_slab"})
    invalid += [{"code": "invalid_zone", "id": z[0]} for z in zones if not _valid(z[1])]
    if invalid:
        return _result([], invalid)

    details = [] if slab.covers(profile) else [_missing(profile, slab)]
    met = [z for z in zones if _overlaps(profile, z[1])]
    parts = [
        {
            "id": key,
            "area_mm2": profile.intersection(p).area,
            "bottom_mm": _bottom(top, mm),
        }
        for key, p, top, mm in met
    ]
    # Остаток вне участков лежит на основном контуре.
    covered = unary_union([z[1] for z in met]) if met else None
    if covered is None or not covered.covers(profile):
        rest = profile if covered is None else profile.difference(covered)
        if rest.is_empty or _overlaps(rest, slab):
            parts.append(
                {
                    "id": None,
                    "area_mm2": rest.intersection(slab).area,
                    "bottom_mm": _bottom(deck, thickness),
                }
            )

    details += [
        {"code": "unknown_level", "id": p["id"], "area_mm2": p["area_mm2"]}
        for p in parts
        if p["bottom_mm"] is None
    ]
    known = [z for z in met if _bottom(z[2], z[3]) is not None]
    details += _conflicts(profile, known)
    bottoms = sorted({p["bottom_mm"] for p in parts if p["bottom_mm"] is not None})
    if len(bottoms) > 1:
        details.append({"code": "step", "bottoms_mm": bottoms})
    return _result(parts, details, bottoms[0] if bottoms else None)
