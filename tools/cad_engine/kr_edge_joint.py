"""Микросвес колонны за внешнюю кромку плиты. Координаты в мм, только расчётный вариант.

Колонны снизу и сверху совпали, а кромка плиты не доходит до их грани на величину
погрешности чертежа. Модуль возвращает недостающую часть бетона в толще плиты и не
меняет исходные контуры. Буферы ниже служат только для измерений.

Причины отказа:
  invalid_residual, invalid_profile, invalid_slab  непригодный вход
  residual_too_large  невязка посадки больше той, при которой совпадение доказуемо
  columns_differ      сечения не совпали по kr_level_detail.common_profile
  no_slab, split_slab под сечением нет плиты или сходятся несколько её частей
  near_hole           отверстие ближе CLEAR_MM к одной из колонн
  lower_open, upper_open  торец колонны выходит и за плиту, и за общую проекцию
  already_covered     плита закрывает общую проекцию, добавлять нечего
  wide_gap            кромка дальше допуска, возможен настоящий уступ
  large_gap           доля недостающей части больше SHARE
  not_outer_edge      паз, ниша, входящий угол или соседняя плита перед гранью
  short_contact       нет примыкания длинной гранью и к плите, и к грани колонны
  unstable_boundary   численно неустойчивый контур или пересечение с плитой
"""

from math import isfinite, sqrt

from kr_level_detail import common_profile
from shapely import MultiPolygon, Polygon, box, get_parts

Shape = Polygon | MultiPolygon

# Предел и округление вершин те же, что в kr_level_detail.common_profile.
LIMIT_MM = 8.0
ROUNDING_MM = sqrt(2.0)
# Доля та же, что для симметричной разности сечений в common_profile.
SHARE = 0.03
# Технические пороги отбора, не нормы проектирования.
CLEAR_MM = 100.0
CONTACT_SHARE = 0.9
# Точность записи профиля IFC и наименьший просвет контура, как в kr_local_seat.
TOL_MM = 0.001
MIN_CLEARANCE_MM = 0.01
# Численный остаток наложения, как в kr_level_detail.separate_boundary.
NOISE_MM2 = 1e-6


def _valid(shape: object) -> bool:
    return (
        isinstance(shape, (Polygon, MultiPolygon))
        and not shape.is_empty
        and not shape.has_z
        and shape.is_valid
        and isfinite(shape.area)
        and shape.area > 0
    )


def _column(shape: object) -> bool:
    return _valid(shape) and isinstance(shape, Polygon) and not shape.interiors


def _faces(shape) -> list[Polygon]:
    """Только площади, без линий касания и численных остатков."""
    return [
        p for p in get_parts(shape) if isinstance(p, Polygon) and p.area > NOISE_MM2
    ]


def _overlaps(a, b) -> bool:
    return a.relate_pattern(b, "2********")


def _long_contact(part: Polygon, line) -> bool:
    """По линии идёт почти половина периметра: длинная грань узкой полосы."""
    edge = part.exterior
    shared = edge.intersection(line.buffer(TOL_MM)).length
    return shared >= CONTACT_SHARE * edge.length / 2


def _find(
    lower: Polygon, upper: Polygon, slab: Shape, residual_mm: float
) -> tuple[str | None, Shape | None]:
    if (
        not isinstance(residual_mm, (int, float))
        or isinstance(residual_mm, bool)
        or not isfinite(residual_mm)
        or residual_mm < 0
    ):
        return "invalid_residual", None
    if not _column(lower) or not _column(upper):
        return "invalid_profile", None
    if not _valid(slab):
        return "invalid_slab", None
    # common_profile ограничивает допуск, но при большой невязке близость контуров
    # может быть случайной.
    limit = residual_mm + ROUNDING_MM
    if limit > LIMIT_MM:
        return "residual_too_large", None
    if not common_profile(lower, upper, residual_mm).equals(upper):
        return "columns_differ", None
    shared = _faces(lower.intersection(upper))
    if len(shared) != 1:
        return "columns_differ", None
    common = shared[0]

    plates = [slab] if isinstance(slab, Polygon) else list(slab.geoms)
    hosts = [p for p in plates if _overlaps(p, common)]
    if len(hosts) != 1:
        return "split_slab" if hosts else "no_slab", None
    columns = lower.union(upper)
    if any(
        Polygon(ring).distance(columns) < CLEAR_MM
        for p in plates
        for ring in p.interiors
    ):
        return "near_hole", None

    # Общая проекция закрывает торец полностью, только если расхождение сечений
    # лежит на плите. Полосу за кромкой не достраиваем.
    for code, column in (("lower_open", lower), ("upper_open", upper)):
        if column.difference(slab).difference(common).area > NOISE_MM2:
            return code, None
    parts = _faces(common.difference(slab))
    if not parts:
        return "already_covered", None
    gap = parts[0] if len(parts) == 1 else MultiPolygon(parts)

    x0, y0, x1, y1 = columns.bounds
    window = box(x0 - CLEAR_MM, y0 - CLEAR_MM, x1 + CLEAR_MM, y1 + CLEAR_MM)
    rim = hosts[0].exterior.intersection(window)
    if not rim.buffer(limit + TOL_MM, quad_segs=32).covers(gap):
        return "wide_gap", None
    if gap.area > SHARE * min(lower.area, upper.area):
        return "large_gap", None

    # У внешней кромки или выступающего угла плита рядом с колонной выпуклая.
    # Паз, ниша и плита за швом уводят кромку внутрь выпуклой оболочки.
    hull = slab.intersection(window).convex_hull
    inner = gap.boundary.intersection(rim.buffer(TOL_MM))
    if not hull.boundary.buffer(limit + TOL_MM).covers(inner):
        return "not_outer_edge", None
    if any(
        p.interiors
        or not _long_contact(p, rim)
        or not _long_contact(p, common.exterior)
        for p in parts
    ):
        return "short_contact", None
    if (
        not gap.is_valid
        or gap.minimum_clearance < MIN_CLEARANCE_MM
        or _overlaps(gap, slab)
    ):
        return "unstable_boundary", None
    return None, gap


def edge_joint(
    lower: Polygon, upper: Polygon, slab: Shape, *, residual_mm: float
) -> dict:
    """Недостающая часть между колоннами в толще плиты у внешней кромки.

    `lower`, `upper` — сечения под плитой и над ней, `slab` — плита со всеми
    отверстиями, `residual_mm` — суммарная невязка посадки листов. `infill` есть
    только при `reason=None`. Это кандидат: `accepted` всегда False. Отметки, толщину
    плиты и пересечения с другими телами проверяет вызывающий код.
    """
    reason, infill = _find(lower, upper, slab, residual_mm)
    return {"accepted": False, "reason": reason, "infill": infill}
