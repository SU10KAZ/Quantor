"""Сравнение контуров тел и взаимное положение двух призм. Только измерение, мм.

`ok` означает одно: вход годен и результат посчитан. Различие контуров и пересечение тел
тоже дают ok=True, решение по ним принимает человек, поэтому accepted всегда False.
При ok=False причина в `reason`, а числа равны None, а не нулю.

compare: equal, different, invalid.

contact:
  overlap   общий объём больше нуля
  contact   общая площадь граней: touch=face (верх к низу) или side (бок к боку)
  gap       общий след в плане есть, по высоте тела разнесены
  disjoint  остальное; touch=line или point, если тела сходятся только ребром или углом
  invalid   негодный вход

Контакт не подтверждает опирание: площадь касания здесь не оценивается.
"""

from collections.abc import Sequence

import shapely
from shapely import MultiPolygon, Polygon
from shapely.affinity import translate
from shapely.errors import ShapelyError

# Погрешность чисел с плавающей точкой после сдвига, поворота и чтения IFC.
# Это не строительный допуск: расхождение в 0,001 мм уже считается различием.
_ROUND_MM = 1e-5
# До этого предела шаг double (1,2e-7 мм) заметно мельче _ROUND_MM.
_LIMIT_MM = 1e9
# Общий отрезок короче этого — угол, попавший в полосу погрешности, а не грань.
_SIDE_MM = 0.01
# Хаусдорф по одним вершинам не видит разницу посередине ребра.
_DENSIFY = 0.1

Shape = Polygon | MultiPolygon


def _number(x: object) -> bool:
    """NaN, бесконечность и слишком большие числа не проходят сравнение с пределом."""
    return (
        isinstance(x, (int, float)) and not isinstance(x, bool) and abs(x) <= _LIMIT_MM
    )


def _polygons(g) -> list[Polygon]:
    if g.geom_type == "Polygon":
        return [] if g.is_empty else [g]
    return [p for member in getattr(g, "geoms", ()) for p in _polygons(member)]


def _solid(p: Polygon) -> bool:
    """Средняя ширина больше погрешности, иначе это след округления."""
    return 2 * p.area > _ROUND_MM * p.length


def _valid(g: object) -> bool:
    return (
        isinstance(g, (Polygon, MultiPolygon))
        and not g.is_empty
        and g.is_valid
        and all(_number(x) for x in g.bounds)
        and all(_solid(p) for p in _polygons(g))
    )


def _holes(g: Shape) -> int:
    return sum(len(p.interiors) for p in _polygons(g))


def _comparison(reason: str | None = None, **values) -> dict:
    result = {
        "ok": reason is None,
        "code": "invalid",
        "equal": False,
        "symmetric_mm2": None,
        "hausdorff_mm": None,
        "holes_before": None,
        "holes_after": None,
        "accepted": False,
        "reason": reason,
    }
    return result | values


def compare(before: Shape, after: Shape, shift_mm: Sequence[float]) -> dict:
    """Различие контуров, shift_mm=[dx, dy] прибавляется к after.

    hausdorff_mm меряется между границами, включая вырезы, по вершинам и десятым долям
    рёбер. Это оценка снизу, поэтому равенство требует ещё и малой площади различия.
    """
    if not _valid(before):
        return _comparison("before")
    if not _valid(after):
        return _comparison("after")
    if (
        not isinstance(shift_mm, (list, tuple))
        or len(shift_mm) != 2
        or not all(_number(x) for x in shift_mm)
    ):
        return _comparison("shift")
    moved = translate(after, *shift_mm)
    if not _valid(moved):
        return _comparison("shift")

    try:
        if before.equals(moved):
            area = distance = 0.0
        else:
            area = float(before.symmetric_difference(moved).area)
            distance = float(
                shapely.hausdorff_distance(
                    before.boundary, moved.boundary, densify=_DENSIFY
                )
            )
    except ShapelyError:
        return _comparison("geometry")
    equal = distance <= _ROUND_MM and area <= _ROUND_MM * before.length
    return _comparison(
        code="equal" if equal else "different",
        equal=equal,
        symmetric_mm2=area,
        hausdorff_mm=distance,
        holes_before=_holes(before),
        holes_after=_holes(moved),
    )


def _relation(
    code: str,
    *,
    volume: float | None = 0.0,
    gap: float | None = None,
    touch: str | None = None,
    reason: str | None = None,
) -> dict:
    return {
        "ok": reason is None,
        "code": code,
        "volume_m3": volume,
        "gap_mm": gap,
        "touch": touch,
        "accepted": False,
        "reason": reason,
    }


def _body_error(body: object) -> str | None:
    if not isinstance(body, dict):
        return "body"
    for key in ("gid", "kind"):
        value = body.get(key)
        if not isinstance(value, str) or not value.strip():
            return key
    if not _valid(body.get("shape")):
        return "shape"
    z0, z1 = body.get("z0"), body.get("z1")
    if not _number(z0) or not _number(z1) or z1 - z0 <= _ROUND_MM:
        return "z"
    return None


def _touch(a: Shape, b: Shape, height: float) -> str | None:
    """Касание тел без общего следа в плане."""
    if height < 0 or a.distance(b) > _ROUND_MM:
        return None
    # После поворота вершина примыкания не лежит точно на чужом ребре, поэтому полоса.
    shared = a.boundary.intersection(b.boundary.buffer(_ROUND_MM)).length
    if shared > _SIDE_MM:
        return "side" if height > 0 else "line"
    return "line" if height > 0 else "point"


def contact(a: dict, b: dict) -> dict:
    """Взаимное положение двух призм {"shape", "z0", "z1", "kind", "gid"}, мм.

    gap_mm есть только при общем следе в плане: 0 у контакта и пересечения, зазор
    у разнесённых тел. Без общего следа None. Порядок тел на результат не влияет.
    """
    for name, body in (("a", a), ("b", b)):
        error = _body_error(body)
        if error:
            return _relation("invalid", volume=None, reason=f"{name}_{error}")
    if a["gid"] == b["gid"]:
        return _relation("invalid", volume=None, reason="same_gid")

    p, q = a["shape"], b["shape"]
    height = min(a["z1"], b["z1"]) - max(a["z0"], b["z0"])
    if abs(height) <= _ROUND_MM:
        height = 0.0
    try:
        area = sum(x.area for x in _polygons(p.intersection(q)) if _solid(x))
        if area > 0:
            if height > 0:
                return _relation("overlap", volume=area * height / 1e9, gap=0.0)
            if height < 0:
                return _relation("gap", gap=float(-height))
            return _relation("contact", gap=0.0, touch="face")
        touch = _touch(p, q, height)
    except ShapelyError:
        return _relation("invalid", volume=None, reason="geometry")
    return _relation("contact" if touch == "side" else "disjoint", touch=touch)
