"""Листы томов в общей сетке осей, мм: где на каждом листе плита, спорный край и вертикали.

Посадка — по маркам осей и масштабу, которые нашёл движок; зеркало и невязка больше допуска —
отказ. Без внешней сетки листы сопоставимы только внутри своего тома.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import fmean, median
from typing import Final

from shapely import union_all
from shapely.affinity import affine_transform
from shapely.geometry import Polygon

type Affine = tuple[float, float, float, float, float, float]
# Марка оси → единичная нормаль и смещение вдоль неё, мм.
type Grid = dict[str, tuple[float, float, float]]

# Спорный край хранится полосой ±1 pt вокруг линии.
_BAND_PT: Final = 1.0
# Около 2 мм в натуре при масштабе 1:100.
_SMOOTH_PT: Final = 0.05
_PLATES: Final = frozenset({"slab", "foundation"})
_WALLS: Final = frozenset({"vertical", "wall", "column", "pillar"})
DISPUTED: Final = "slab_unconfirmed"
# Край, принятый по опоре: сам он опорой не служит, иначе спорный подтвердил бы спорный.
SUPPORTED: Final = "supported_edge"
# Невязка осей листа к общей сетке; больше — марка отбрасывается, вместе с ней и доверие к ней.
_AXIS_TOL_MM: Final = 100.0
_LATIN: Final = str.maketrans("AБBCEHKMOPTX", "АБВСЕНКМОРТХ")


@dataclass(frozen=True)
class Sheet:
    """Лист или вид листа в общей сетке, мм."""

    volume: str
    page: int
    view: int | None
    order: int
    # Отметки верха плит листа; у типового этажа их несколько.
    levels_mm: tuple[float, ...]
    plates: tuple[Polygon, ...]
    disputed: tuple[tuple[str, Polygon], ...]
    walls: tuple[Polygon, ...]
    place: Affine


def _norm(label: str) -> str:
    return label.replace(" ", "").translate(_LATIN)


def _family(axes: Mapping[str, float], grid: Grid, k: float) -> tuple[float, ...] | None:
    """Нормаль, знак и сдвиг одного направления осей листа: смещение = знак·k·x + сдвиг."""
    known = [(x, *grid[_norm(name)]) for name, x in axes.items() if _norm(name) in grid]
    if len(known) < 2:
        return None
    nx, ny = known[0][1], known[0][2]
    same = [p for p in known if abs(p[1] - nx) < 0.02 and abs(p[2] - ny) < 0.02]
    while len(same) >= 2:
        low, high = min(same), max(same)
        sign = 1.0 if high[3] > low[3] else -1.0
        shift = median(c - sign * k * x for x, _, _, c in same)
        worst = max(same, key=lambda p: abs(p[3] - sign * k * p[0] - shift))
        if abs(worst[3] - sign * k * worst[0] - shift) <= _AXIS_TOL_MM:
            mx, my = fmean(p[1] for p in same), fmean(p[2] for p in same)
            size = math.hypot(mx, my)
            return mx / size, my / size, sign, shift
        if len(same) == 2:
            return None
        same.remove(worst)
    return None


def _axis(axes: Mapping[str, object], name: str) -> dict[str, float]:
    row = axes.get(name)
    return {str(a): float(b) for a, b in row.items()} if isinstance(row, dict) else {}


def seat(axes: Mapping[str, object], grid: Grid, k: float) -> Affine | None:
    """Перевод pt листа в мм сетки. Масштаб — движка; сетка его только проверяет."""
    first = _family(_axis(axes, "x_pt"), grid, k)
    second = _family(_axis(axes, "y_pt"), grid, k)
    if first is None or second is None:
        return None
    a, b, s1, c1 = first
    c, d, s2, c2 = second
    det = a * d - b * c
    if abs(abs(det) - 1) > 0.01:
        return None
    swap = axes.get("rotation_deg") == 90
    # Ось y листа идёт вниз, у сетки вверх: посадка без зеркала меняет знак площади.
    if s1 * s2 * det * (-1 if swap else 1) > 0:
        return None
    # n1·P = s1·k·u + c1; n2·P = s2·k·v + c2, где (u, v) — место вдоль рядов x_pt и y_pt.
    u, v = (s1 * k * d / det, -s1 * k * c / det), (-s2 * k * b / det, s2 * k * a / det)
    if swap:
        u, v = v, u
    return (u[0], v[0], u[1], v[1], (c1 * d - c2 * b) / det, (a * c2 - c * c1) / det)


def volume_grid(sheets: Iterable[tuple[Mapping[str, object], float]]) -> Grid:
    """Сетка тома по его собственным листам: первый — лист с наибольшим числом осей."""
    rest = sorted(sheets, key=lambda s: -len(_axis(s[0], "x_pt")) - len(_axis(s[0], "y_pt")))
    grid: Grid = {}
    if not rest:
        return grid
    axes, k = rest.pop(0)
    # Ряд y_pt смотрит вниз по листу; у повёрнутой записи поворот уже учтён перестановкой рядов.
    down = 1.0 if axes.get("rotation_deg") == 90 else -1.0
    grid.update({_norm(a): (1.0, 0.0, k * x) for a, x in _axis(axes, "x_pt").items()})
    grid.update({_norm(a): (0.0, 1.0, down * k * y) for a, y in _axis(axes, "y_pt").items()})
    changed = True
    while changed:
        changed = False
        for item in list(rest):
            place = seat(item[0], grid, item[1])
            if place is None:
                continue
            rest.remove(item)
            changed = True
            swap = item[0].get("rotation_deg") == 90
            for name, along in (("x_pt", not swap), ("y_pt", swap)):
                for label, value in _axis(item[0], name).items():
                    if _norm(label) in grid:
                        continue
                    x, y = (value, 0.0) if along else (0.0, value)
                    px = place[0] * x + place[1] * y + place[4]
                    py = place[2] * x + place[3] * y + place[5]
                    normal = (1.0, 0.0) if name == "x_pt" else (0.0, 1.0)
                    grid[_norm(label)] = (*normal, normal[0] * px + normal[1] * py)
    return grid


def centre_line(band: Sequence[Sequence[Sequence[float]]]) -> Polygon | None:
    """Область внутри спорного края: полоса сужается обратно до своей средней линии."""
    outer = Polygon(band[0]).buffer(0).buffer(-_BAND_PT, join_style="mitre")
    return outer if isinstance(outer, Polygon) and not outer.is_empty else None


def to_page(shape: Polygon, place: Affine) -> Polygon:
    """Контур из сетки обратно в пункты листа; дуги обводки полосы спрямляются."""
    a, b, c, d, e, f = place
    det = a * d - b * c
    inverse = (d / det, -b / det, -c / det, a / det, (b * f - d * e) / det, (c * e - a * f) / det)
    return Polygon(affine_transform(shape, inverse).exterior.simplify(_SMOOTH_PT)).buffer(0)


def _shapes(
    elements: Iterable[Mapping[str, object]], classes: frozenset[str], place: Affine
) -> list[Polygon]:
    found: list[Polygon] = []
    for element in elements:
        rings, details = element.get("polygons_pt"), element.get("details")
        if isinstance(details, dict) and details.get("perimeter") == SUPPORTED:
            continue
        if element.get("class") in classes and isinstance(rings, list):
            found += [affine_transform(Polygon(r[0], r[1:]), place).buffer(0) for r in rings]
    return found


def outline(shapes: Iterable[Polygon]) -> tuple[Polygon, ...]:
    """Внешние контуры без отверстий; касающиеся плиты одного листа — общий контур."""
    whole = union_all([Polygon(g.exterior).buffer(0) for g in shapes if not g.is_empty])
    parts = getattr(whole, "geoms", [whole])
    return tuple(Polygon(g.exterior) for g in parts if isinstance(g, Polygon) and not g.is_empty)


def _disputed(elements: Iterable[Mapping[str, object]]) -> list[tuple[str, Polygon]]:
    found: list[tuple[str, Polygon]] = []
    for element in elements:
        details, rings = element.get("details"), element.get("polygons_pt")
        if (
            element.get("class") != "review"
            or not isinstance(details, dict)
            or details.get("reason") != DISPUTED
            or not isinstance(rings, list)
        ):
            continue
        lines = [line for band in rings if (line := centre_line(band)) is not None]
        found += [(str(element["id"]), line) for line in lines]
    return found


def page_views(
    page: Mapping[str, object], *, framed: bool = False
) -> list[tuple[int | None, Mapping[str, object], float, list[Mapping[str, object]]]]:
    """Лист с одной сеткой или его виды: номер вида, оси, масштаб, элементы.

    Вид элемента ставит портал (`view`); до него, при `framed`, — номер рамки движка (`roi`).
    """
    rows = page.get("elements")
    elements: list[Mapping[str, object]] = []
    elements += [e for e in rows if isinstance(e, dict)] if isinstance(rows, list) else []
    scale, axes = page.get("scale"), page.get("axes")
    if isinstance(scale, dict) and isinstance(axes, dict) and scale.get("mm_per_pt"):
        return [(None, axes, float(scale["mm_per_pt"]), elements)]
    diagnostics = page.get("diagnostics")
    if not isinstance(diagnostics, dict):
        return []
    scales = diagnostics.get("view_scales") or {}
    found: list[tuple[int | None, Mapping[str, object], float, list[Mapping[str, object]]]] = []
    for region in diagnostics.get("region_candidates") or []:
        roi, axes = region["roi"], region.get("axes")
        # У листа с несколькими линейными планами ключ масштаба — «вид.корпус».
        named = [v for key, v in scales.items() if str(key).partition(".")[0] == str(roi)]
        value = named[0].get("mm_per_pt") if len(named) == 1 else None
        if not isinstance(axes, dict) or not value:
            continue
        own: list[Mapping[str, object]] = []
        for element in elements:
            details = element.get("details")
            name = "roi" if framed else "view"
            view = str(details.get(name, "")) if isinstance(details, dict) else ""
            if view.rpartition(".")[2] == str(roi):
                own.append(element)
        found.append((int(roi), axes, float(value), own))
    return found


def load_volume(
    volume: str,
    pages: Iterable[Mapping[str, object]],
    grid: Grid | None = None,
    levels_mm: Mapping[str, Sequence[float]] | None = None,
) -> list[Sheet]:
    """Листы тома в мм. Без внешней сетки том виден только самому себе."""
    rows = [(p, *view) for p in pages for view in page_views(p)]
    own = grid if grid is not None else volume_grid([(axes, k) for _, _, axes, k, _ in rows])
    sheets: list[Sheet] = []
    for order, (page, view, axes, k, elements) in enumerate(rows):
        place = seat(axes, own, k)
        if place is None:
            continue
        number = int(str(page["page"]))
        disputed = [(name, affine_transform(g, place)) for name, g in _disputed(elements)]
        sheets.append(
            Sheet(
                volume=volume,
                page=number,
                view=view,
                order=order,
                levels_mm=tuple((levels_mm or {}).get(str(number), ())),
                plates=outline(_shapes(elements, _PLATES, place)),
                disputed=tuple(disputed),
                walls=tuple(_shapes(elements, _WALLS, place)),
                place=place,
            )
        )
    return sheets
