"""Узел вертикали рядом с плитой другого уровня. Только измерение, контуры не меняются.

`clear` означает одно: внутренности фигур в плане не пересекаются. Опирание, высоту и
точность посадки листа модуль не подтверждает.

Без пересечения (`clear=True`):
  apart        зазор не меньше допуска посадки
  in_hole      в вырезе, зазор не меньше допуска
  near         зазор меньше допуска, посадка может его скрыть
  edge_touch   общее ребро снаружи
  hole_touch   общее ребро в вырезе
  point_touch  общая только точка

С пересечением (`clear=False`):
  micro_overlap  весь заход не глубже допуска, есть малый сдвиг без пересечения
  micro_tight    весь заход не глубже допуска, но сдвиг не помогает (тесный вырез)
  inside         профиль целиком в препятствии
  contains       препятствие целиком в профиле
  overlap        заход глубже допуска хотя бы в одном месте
  ambiguous      причина в evidence["reason"]
"""

from math import inf

from shapely import MultiPolygon, Polygon
from shapely.affinity import translate

# Вырезанный план посажен по своей сетке: kr_inset.fit допускает расхождение осей 5 мм.
# Участок плиты сажается вместе с листом, остаётся округление вершин обеих фигур до мм:
# 2 * 0.5 * sqrt(2) = 1.41 мм. Невязку посадки самих листов этот допуск не покрывает.
TOLERANCE_MM = {"inset": 5.0, "zone": 2.0}
_SLACK_MM = 0.001
_STEP_MM = 0.5
_DEPTH_STEP_MM = 0.01

Shape = Polygon | MultiPolygon


def _areas(g) -> list[Polygon]:
    if g.geom_type == "Polygon":
        return [] if g.is_empty else [g]
    return [p for member in getattr(g, "geoms", ()) for p in _areas(member)]


def _checked(g, code: str) -> Shape:
    if (
        not isinstance(g, (Polygon, MultiPolygon))
        or g.is_empty
        or not g.is_valid
        or not 0 < g.area < inf
    ):
        raise ValueError(code)
    return g


def _overlaps(a, b) -> bool:
    return a.relate_pattern(b, "2********")


def _in_holes(inner, outer) -> list[bool]:
    holes = [Polygon(r) for p in _areas(outer) for r in p.interiors]
    return [any(h.covers(p) for h in holes) for p in _areas(inner)]


def _side(profile, obstacle) -> str:
    """Где профиль, если внутренности не пересекаются."""
    held = _in_holes(profile, obstacle)
    if all(held):
        return "hole"
    if any(held):
        return "mixed"
    return "around" if any(_in_holes(obstacle, profile)) else "outside"


def _deep(profile, obstacle, limit: float) -> bool:
    """Есть общая точка дальше limit от границы хотя бы одной из фигур.

    Обе проверки обязательны: узкий язык плиты в глубине стены близок к своей
    границе, но далёк от границы стены.
    """
    r = limit + _SLACK_MM
    return _overlaps(profile.buffer(-r), obstacle) or _overlaps(
        profile, obstacle.buffer(-r)
    )


def _thin(shape, other, limit: float) -> bool:
    """Участвующая часть тоньше двух допусков: глубину захода по ней не оценить."""
    return any(
        _overlaps(p, other) and p.buffer(-limit - _SLACK_MM).is_empty
        for p in _areas(shape)
    )


def _cuts(shape, other) -> bool:
    return len(_areas(shape.difference(other))) > len(_areas(shape))


def _shift(profile, obstacle, limit: float) -> list[float] | None:
    """Кратчайший сдвиг по сетке 0,5 мм, снимающий пересечение. Только свидетельство.

    Запас 1 мм сверх допуска нужен косым граням: иначе шаг сетки скрывает решение.
    """
    n = round((limit + 1) / _STEP_MM)
    steps = range(-n, n + 1)
    grid = sorted((x * x + y * y, x, y) for x in steps for y in steps)
    for square, x, y in grid[1:]:  # Первый элемент — нулевой сдвиг.
        if square > n * n:
            break
        dx, dy = x * _STEP_MM, y * _STEP_MM
        if not _overlaps(translate(profile, dx, dy), obstacle):
            return [dx, dy]
    return None


def _depth(shape, common) -> float:
    """Наибольшее удаление общей части от границы фигуры, оценка сверху до 0,01 мм.

    По вершинам считать нельзя: концы полосы лежат на границе и дают ноль.
    """
    x0, y0, x1, y1 = shape.bounds
    low, high = 0.0, min(x1 - x0, y1 - y0) / 2 + 1
    while high - low > _DEPTH_STEP_MM:
        middle = (low + high) / 2
        if _overlaps(shape.buffer(-middle), common):
            low = middle
        else:
            high = middle
    return high


def _clear(profile, obstacle, matrix: str, limit: float, evidence: dict) -> dict:
    side = evidence["side"] = _side(profile, obstacle)
    contact = matrix[4]  # Размерность общей части границ.
    distance = 0.0
    if contact == "1":
        code = "hole_touch" if side == "hole" else "edge_touch"
        shared = profile.boundary.intersection(obstacle.boundary)
        evidence["contact_mm"] = shared.length
    elif contact == "0":
        code = "point_touch"
    else:
        distance = profile.distance(obstacle)
        if distance < limit:
            code = "near"
        else:
            code = "in_hole" if side == "hole" else "apart"
    return {
        "code": code,
        "clear": True,
        "overlap_mm2": 0.0,
        "distance_mm": distance,
        "evidence": evidence,
    }


def _conflict(profile, obstacle, limit: float, evidence: dict) -> str:
    if obstacle.covers(profile):
        return "inside"
    if profile.covers(obstacle):
        return "contains"
    if _deep(profile, obstacle, limit):
        # Наружу выступает только полоса в пределах допуска: край или включение.
        if obstacle.buffer(limit + _SLACK_MM).covers(profile):
            evidence["reason"] = "almost_inside"
            return "ambiguous"
        return "overlap"
    if _thin(profile, obstacle, limit) or _thin(obstacle, profile, limit):
        evidence["reason"] = "thin_part"
        return "ambiguous"
    if evidence["cuts_profile"] or evidence["cuts_obstacle"]:
        evidence["reason"] = "cut"
        return "ambiguous"
    shift = evidence["shift_mm"] = _shift(profile, obstacle, limit)
    return "micro_tight" if shift is None else "micro_overlap"


def joint(profile: Shape, obstacle: Shape, *, role: str) -> dict:
    """Отношение профиля вертикали к препятствию в плане, координаты в мм.

    role: `inset` для промежуточной плиты с вырезами, `zone` для участка верхней
    плиты. От роли зависит допуск. Доля площади только записывается в evidence.
    """
    if role not in TOLERANCE_MM:
        raise ValueError("invalid_role")
    _checked(profile, "invalid_profile")
    _checked(obstacle, "invalid_obstacle")
    limit = TOLERANCE_MM[role]
    evidence: dict = {"role": role, "tolerance_mm": limit}
    matrix = profile.relate(obstacle)
    if matrix[0] != "2":
        return _clear(profile, obstacle, matrix, limit, evidence)

    common = profile.intersection(obstacle)
    # Касание в другом месте добавляет в результат линии, для замеров они не нужны.
    parts = sorted(_areas(common), key=lambda p: (-p.area, p.bounds))
    solid = MultiPolygon(parts)
    holes = [Polygon(r) for p in _areas(obstacle) for r in p.interiors]
    evidence.update(
        profile_share=common.area / profile.area,
        profile_depth_mm=_depth(profile, solid),
        obstacle_depth_mm=_depth(obstacle, solid),
        parts=[{"area_mm2": p.area, "bounds_mm": list(p.bounds)} for p in parts],
        cuts_profile=_cuts(profile, obstacle),
        cuts_obstacle=_cuts(obstacle, profile),
        holes_met=sum(_overlaps(profile, h) for h in holes),
        islands_inside=sum(profile.covers(p) for p in _areas(obstacle)),
    )
    return {
        "code": _conflict(profile, obstacle, limit, evidence),
        "clear": False,
        "overlap_mm2": common.area,
        "distance_mm": 0.0,
        "evidence": evidence,
    }
