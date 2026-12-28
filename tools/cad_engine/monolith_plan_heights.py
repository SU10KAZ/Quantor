"""Высоты вертикалей и повторы листов тома: низ вышележащей плиты минус верх своей.

Листы кладутся в общую сетку осей. Высота есть, только если над вертикалью стоит плита с известной
толщиной и отметкой или та же вертикаль начерчена выше; пропуск листа, этажа или толщины — причина,
а не средняя высота. Виды без общих осей и листы разных корпусов между собой не сравниваются.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache, cached_property, partial
from itertools import pairwise
from typing import Any, Final

import pymupdf
from cad_monolith.opening_marks import Stroke
from cad_monolith.plan_evidence import Line
from monolith_passed_plans import Drawing, Plan, unproved
from monolith_plan_levels import PLATES, plan_views, title_levels
from monolith_sheet_places import (
    DISPUTED,
    Affine,
    _norm,
    centre_line,
    doubtful_tilts,
    page_views,
    seat,
    second_axes,
    tilt_of,
    volume_grid,
)
from shapely import union_all
from shapely.affinity import affine_transform
from shapely.errors import ShapelyError
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

type Record = dict[str, Any]
type Zone = tuple[BaseGeometry, int | None, int | None]
# Части здания из заголовка: («корпус», 2). Пусто — заголовок их не называет.
type Parts = frozenset[tuple[str, int]]
type Read[T] = Callable[[pymupdf.Page], Sequence[T]]
# Чертёж листа по его номеру; None — листа под рукой нет.
type Draw = Callable[[int], Drawing | None]

# Стены у проёмов движок относит к отдельному классу, это те же вертикали.
UPRIGHTS: Final = frozenset({"vertical", "wall", "column", "pillar", "core_candidate"})
_ZONES: Final = frozenset({"zone", "unresolved_zone"})
# Отметки одного уровня сходятся до 50 мм; ближе полуметра следующего перекрытия не бывает.
_SAME_MM: Final = 50
_STOREY_MM: Final = 500
_COVER: Final = 0.5
# Плита накрывает стену не по всей длине: часть меньше 5 % и кромка уже 150 мм — неточность обводки.
_SLIVER: Final = 0.05
_EDGE_MM: Final = 75
# Остаток места после вычета повтора мельче этого — погрешность наложения.
_ROUNDING: Final = 1e-4
_MIN_REPEAT_MM2: Final = 1e6
_PART: Final = re.compile(
    r"\b(пристро|корпус|секци)[а-я]*\s*(?:№\s*)?"
    r"((?:[кk]\s*)?\d+(?:\s*(?:,|и|[−–-])\s*(?:[кk]\s*)?\d+(?![\d.,]*\d))*)",
    re.IGNORECASE,
)
_BUILDINGS: Final = ("корпус", "пристро")
# Заголовок плана самой плиты: до слова «плита» — только её определения.
_PLATE: Final = re.compile(
    r"\b(?:план|схема\s+расположения)\s+"
    r"(?:(?:[а-я]+(?:ой|ых|их)|(?:верх|ниж)ней|конструкций)\s+)*пл[иа]т",
    re.IGNORECASE,
)
# Арматура, закладные, узел или разрез той же плиты новой плиты не показывают.
_DETAIL: Final = re.compile(
    r"\bарм(?:ир|ат)|\bзакладн|^\W*(?:узел|узлы|разрез|сечени)", re.IGNORECASE
)
# План только плит о вертикалях молчит: на всех 30 таких планах КР2 346 и 352 движок не принял ни
# одной, а проходящие мимо плиты начерчены то сечением, то тонким контуром — тем же, что и
# кончившиеся ниже. Общая схема несущих конструкций, в том числе покрытия, вертикали показывает.
_SLABS: Final = re.compile(r"горизонтальн|\bпл[иа]т|\bфундамент|\b(?:по|пере)крыти", re.IGNORECASE)
_NAMED: Final = re.compile(
    r"вертикальн|\bстен|\bколонн|\bпилон"
    r"|\b(?:расположения|план)\s+несущих\s+конструкц",
    re.IGNORECASE,
)
UNREAD_PACK: Final = "pack_levels_unread"
DISPUTED_LEVEL: Final = "ambiguous_levels"
TILT_UNPROVED: Final = "tilt_unproved"
UNSEATED: Final = "sheet_unseated"
NOT_DRAWN: Final = "upright_not_drawn"
# Чтение листа и геометрия масок отказывают по-разному; маски от этого не зависят.
_FAULTS: Final = (
    ArithmeticError,
    AttributeError,
    LookupError,
    RuntimeError,
    TypeError,
    ValueError,
    ShapelyError,
    pymupdf.mupdf.FzErrorBase,
)


@dataclass(frozen=True)
class Plate:
    key: str
    sheet: str
    shape: BaseGeometry
    mm: int | None
    # Отметка у подписи плиты: от неё отсчитываются отметки участков.
    label_mm: int | None
    level: int | None
    zones: tuple[Zone, ...]
    confirmed: bool
    candidate_mm: int | None
    # Отметка спорна: толщина известна, а под какой высотой плита стоит — нет.
    disputed: bool = False
    # Своей подписи нет, толщина принята по соседней заливке того же пути.
    same_fill: bool = False
    # Подписаны только участки: толщина есть лишь у них, у остальной плиты — нет.
    zones_only: bool = False

    def assumed(self, area: BaseGeometry) -> bool:
        """Толщина над вертикалью — предположение: участок со своей толщиной от него свободен."""
        return self.same_fill and not any(covers(shape, area) for shape, _, _ in self.zones)

    def unlevelled(self, area: BaseGeometry) -> bool:
        """Вертикаль стоит на участке без доказанной отметки, а толщины своей у плиты нет."""
        return self.zones_only and any(top is None and covers(z, area) for z, _, top in self.zones)

    def at(self, area: BaseGeometry) -> tuple[int | None, int]:
        """Толщина над вертикалью и сдвиг верха участка от основной отметки, мм."""
        for shape, mm, top in self.zones:
            if self.zones_only:
                # Толщина остатка не названа: участок отвечает лишь за то, что целиком под ним.
                if top is not None and self.level is not None and _shared(area, shape) is area:
                    return mm, top - self.level
            elif covers(shape, area):
                return (
                    mm,
                    0 if top is None or self.label_mm is None else top - self.label_mm,
                )
        return self.mm, 0


@dataclass
class Node:
    page: int
    roi: int | None
    view: Record
    shapes: dict[str, tuple[str, BaseGeometry]]
    plan: Plan
    plates: list[Plate] = field(default_factory=list)
    # Собственные отметки участков: на листе бывает место с другой отметкой.
    zone_tops: dict[str, int] = field(default_factory=dict)
    # Показывает ли план вертикали вообще: от плана плит их не ждут.
    shows: bool = True
    disputed: bool = False

    @property
    def tops(self) -> list[int]:
        return list(self.view["tops_mm"])

    @property
    def name(self) -> str:
        return str(self.page) if self.roi is None else f"{self.page}.{self.roi}"

    @cached_property
    def part(self) -> Parts:
        return part(self.view["title"])

    def floors(self) -> list[tuple[int, int]]:
        """Этаж и отметка его плиты; у пачки с лишними отметками — только края."""
        named, tops = self.view["floors"], self.tops
        if not named or not tops:
            return []
        if len(named) == len(tops) == 1:
            # Плиты листа повыше основной — тот же этаж.
            own = [p.level for p in self.plates if p.confirmed and p.level is not None]
            return [(named[0], z) for z in sorted({tops[0], max([*own, tops[0]])})]
        pairs = list(zip(named, tops, strict=False))
        return pairs if len(named) == len(tops) else [pairs[0], (named[-1], tops[-1])]

    def uprights(self) -> dict[str, BaseGeometry]:
        return {key: g for key, (cls, g) in self.shapes.items() if cls in UPRIGHTS}

    @property
    def built(self) -> bool:
        return any(p.confirmed for p in self.plates)


# Планы, которые показывают вертикали, между низом и верхом, по отметкам снизу вверх.
type Passed = tuple[tuple[int, tuple[Node, ...]], ...]


@dataclass(frozen=True)
class Loose:
    """Схема без масок, без места в сетке или непрочитанная: её плита могла быть ближе.

    Отметка неизвестна — место схемы в здании даёт только порядок листов тома.
    """

    page: int
    level: int | None
    part: Parts
    reason: str = "sheet_without_masks"

    def between(self, low: int, high: int, pages: tuple[int, int]) -> bool:
        if self.level is None:
            return min(pages) < self.page < max(pages)
        return low + _STOREY_MM < self.level < high - _SAME_MM


@dataclass
class Group:
    nodes: list[Node]
    loose: list[Loose]

    def plates(self) -> list[Plate]:
        return [p for n in self.nodes for p in n.plates]

    def seen_by(self, node: Node) -> Group:
        """Листы, с которыми сравним этот: чужой корпус с такими же осями в их число не входит."""
        return Group(
            [n for n in self.nodes if not apart(node.part, n.part)],
            [x for x in self.loose if not apart(node.part, x.part)],
        )


def part(title: str | None) -> Parts:
    """«Пристрой 7. Схема …», «Корпуса 1, 2. …»: части здания, к которым относится заголовок."""
    found: set[tuple[str, int]] = set()
    for match in _PART.finditer(title or ""):
        numbers = [int(n) for n in re.findall(r"\d+", match[2])]
        if len(numbers) == 2 and re.search(r"\d\s*[−–-]", match[2]) and numbers[0] < numbers[1]:
            numbers = list(range(numbers[0], numbers[1] + 1))
        found |= {(match[1].lower(), n) for n in numbers}
    return frozenset(found)


def apart(one: Parts, two: Parts) -> bool:
    """Заголовки называют разные корпуса или разные секции. Без названия — не ответ."""
    for kinds in (_BUILDINGS, ("секци",)):
        a, b = ({p for p in parts if p[0] in kinds} for parts in (one, two))
        if a and b and not a & b:
            return True
    return False


def covers(shape: BaseGeometry, area: BaseGeometry) -> bool:
    return bool(shape.intersection(area).area >= _COVER * area.area)


def _shape(element: Mapping[str, Any], place: Affine) -> BaseGeometry:
    return union_all(
        [affine_transform(Polygon(r[0], r[1:]), place).buffer(0) for r in element["polygons_pt"]]
    )


def _outlines(element: Mapping[str, Any], place: Affine) -> list[Polygon]:
    """Внешние контуры: шахта и проём лежат внутри плиты, стены у них плита накрывает."""
    if element["class"] == "review":
        bands = [centre_line(band) for band in element["polygons_pt"]]
        rings = [line for line in bands if line is not None]
    else:
        rings = [Polygon(r[0]) for r in element["polygons_pt"]]
    shapes = [affine_transform(g, place).buffer(0) for g in rings]
    return [Polygon(g.exterior) for g in shapes if isinstance(g, Polygon) and not g.is_empty]


def _storey_zones(zones: Sequence[Zone], tops: Sequence[int], level: int) -> tuple[Zone, ...]:
    """Отметка участка плиты без своей толщины — от этажа вида; дальше от этажа отметки нет.

    У пачки подпись называет один этаж, на остальных участок стоит так же: уступ не отличить от
    чужого этажа. У одного этажа уступ виден, но ближе полуметра: дальше — другое перекрытие.
    То же условие — в счёте объёма: `cad_sheet_volumes._on_storey`.
    """
    limit = _SAME_MM if len(tops) > 1 else _STOREY_MM - 1
    found: list[Zone] = []
    for shape, mm, top in zones:
        near = [top - z for z in tops if top is not None and abs(top - z) <= limit]
        found.append((shape, mm, level + near[0] if near else None))
    return tuple(found)


def _plates(node: Node, elements: Sequence[Mapping[str, Any]], place: Affine) -> list[Plate]:
    zones: list[Zone] = []
    for e in elements:
        if e["class"] in ("zone", "unresolved_zone"):
            # Неясный участок толщины не имеет: предположение движка — не измерение.
            known = e["details"] if e["class"] == "zone" else {}
            zones.append((node.shapes[e["id"]][1], known.get("mm"), known.get("top_mm")))
            if known.get("top_mm") is not None and len(node.tops) == 1:
                node.zone_tops[e["id"]] = known["top_mm"]
    islands = [g for e in elements if e["class"] in PLATES for g in _outlines(e, place)]
    result: list[Plate] = []
    for e in elements:
        confirmed = e["class"] in PLATES
        if not confirmed and (e["class"] != "review" or e["details"].get("reason") != DISPUTED):
            continue
        row = node.view["plates"].get(e["id"]) or {}
        top = row.get("top_mm")
        # У пачки этажей подпись называет одну из отметок; плиты вида с одной отметкой — свою.
        levels = node.tops if len(node.tops) > 1 or (top is None and node.tops) else [top]
        if node.view.get("reason") == UNREAD_PACK and top not in node.view["title_mm"][:1]:
            levels = [None]
        for outline in _outlines(e, place):
            # Плита в отверстии другой плиты — своя: вертикаль под ней к внешней не относится.
            inner = [g for g in islands if g.area < outline.area and outline.contains(g)]
            shape = outline.difference(union_all(inner)) if inner else outline
            own = tuple(z for z in zones if shape.contains(z[0].representative_point()))
            plate = Plate(
                e["id"],
                node.name,
                shape,
                row.get("mm"),
                top,
                None,
                own,
                confirmed,
                row.get("candidate_mm"),
                same_fill=row.get("source") == "same_fill",
                zones_only=row.get("reason") == "zone_labels",
            )
            for level in levels:
                if plate.zones_only and level is not None:
                    plate = replace(plate, zones=_storey_zones(own, node.tops, level))
                result.append(replace(plate, level=level))
    return result


def _withhold(view: Record, reason: str, plates: Iterable[Record]) -> None:
    """Место или отметка вида не доказаны: толщины плит — только справка.

    Балки и капители своей толщины плиты не имеют: их держит причина вида при прочитанных
    отметках. Прежняя причина вида или плиты точнее новой и остаётся.
    """
    view["reason"] = view.get("reason") or reason
    for row in plates:
        if row.get("mm") is not None:
            row |= {"mm": None, "candidate_mm": row["mm"], "reason": reason}


def _views_of(page: Mapping[str, Any]) -> list[Record]:
    return list((page["diagnostics"].get("plan_views") or {}).get("views", []))


def _levels(view: Record) -> set[int]:
    """Отметки посчитанных плит вида; без отметок вида его плиты в объём не идут."""
    own = {row.get("top_mm") for row in view["plates"].values()} - {None}
    return {*view["tops_mm"], *own} if view["tops_mm"] else set()


def _may_repeat(view: Record, others: Iterable[Record]) -> bool:
    """Есть ли в томе вид того же корпуса, где может стоять та же плита.

    Отметка из заголовка расходится с подписью и на сотни миллиметров, но не на этаж.
    """
    return any(
        abs(a - b) < _STOREY_MM
        for other in others
        if other is not view and not apart(part(view["title"]), part(other["title"]))
        for a in _levels(view)
        for b in _levels(other)
    )


def _unplaced(
    page: Mapping[str, Any],
    roi: int | None,
    elements: Sequence[Mapping[str, Any]],
    reason: str,
    others: Sequence[Record] | None = None,
) -> list[Loose]:
    """Вид без места в сетке: высот у его вертикалей нет, а повторов его плит не найти.

    С видами тома `others` плиты остаются в счёте, если ближе этажа к ним других плит нет.
    """
    found: list[Loose] = []
    for view in _views_of(page):
        if view["roi"] == roi:
            view["uprights"] = {
                str(e["id"]): [{"reason": reason}] for e in elements if e["class"] in UPRIGHTS
            }
            if others is None or _may_repeat(view, others):
                _withhold(view, reason, view["plates"].values())
            levels = view["tops_mm"] or view.get("title_mm") or [None]
            place = int(page["page"]), part(view["title"])
            found += [Loose(place[0], z, place[1], reason) for z in levels]
    return found


def _is_section(element: Mapping[str, Any]) -> bool:
    """Спорное сечение вертикали: начерчено на плане, но с сеткой осей или маркой не связано."""
    details = element["details"]
    origin = details.get("origin")
    unlinked = origin is None and details.get("reason") == "outside_grid"
    return element["class"] == "review" and (origin == "vertical" or unlinked)


def _shows_uprights(title: str | None, elements: Iterable[Mapping[str, Any]]) -> bool:
    """Ждут ли от плана вертикалей: на нём есть их сечения или заголовок не только о плитах."""
    return (
        any(e["class"] in UPRIGHTS or _is_section(e) for e in elements)
        or not _SLABS.search(title or "")
        or bool(_NAMED.search(title or ""))
    )


def _labels(axes: Mapping[str, Any]) -> frozenset[str]:
    return frozenset(_norm(str(a)) for row in ("x_pt", "y_pt") for a in axes.get(row) or {})


def _groups(pages: Sequence[Mapping[str, Any]], draw: Draw) -> list[Group]:
    """Виды тома по группам с общими осями; схемы без масок и привязки — к листам своей группы."""
    rest = [
        (page, roi, axes, k, list(elements))
        for page in pages
        for roi, axes, k, elements in page_views(page, framed=True)
    ]
    groups: list[Group] = []
    loose: list[Loose] = []
    for page, roi, axes, _, elements in rest:
        if tilt_of(axes) is None:
            loose += _unplaced(page, roi, elements, TILT_UNPROVED)
    rest = [row for row in rest if tilt_of(row[2]) is not None]
    while rest:
        grid = volume_grid([(axes, k) for _, _, axes, k, _ in rest])
        placed = [(row, seat(row[2], grid, row[3])) for row in rest]
        seated = [(row, place) for row, place in placed if place is not None]
        doubts = doubtful_tilts([(r[2], second_axes(r[0], r[1]), place) for r, place in seated])
        nodes: list[Node] = []
        for number, ((page, roi, axes, _, elements), place) in enumerate(seated):
            if number in doubts:
                loose += _unplaced(page, roi, elements, TILT_UNPROVED)
                continue
            view = next((v for v in _views_of(page) if v["roi"] == roi), None)
            if view is None:
                continue
            shapes = {
                str(e["id"]): (str(e["class"]), _shape(e, place))
                for e in elements
                if e["class"] != "review"
            }
            plan = Plan(
                place,
                grid,
                _labels(axes),
                frozenset().union(*(_labels(v[1]) for v in page_views(page, framed=True))),
                tuple(_shape(e, place) for e in elements),
                tuple(g for cls, g in shapes.values() if cls in UPRIGHTS),
                tuple(_shape(e, place) for e in elements if _is_section(e)),
                partial(draw, int(page["page"])),
            )
            node = Node(int(page["page"]), roi, view, shapes, plan)
            node.plates = _plates(node, elements, place)
            node.shows = _shows_uprights(view["title"], elements)
            nodes.append(node)
        left = [row for row, place in placed if place is None]
        if len(left) == len(rest):
            # Ни одного листа не посадить: у оставшихся меньше двух осей в направлении.
            views = [view for page in pages for view in _views_of(page)]
            for page, roi, _, _, elements in rest:
                loose += _unplaced(page, roi, elements, UNSEATED, views)
            break
        rest = left
        if nodes:
            groups.append(Group(nodes, []))
    for page in pages:
        seen = page["diagnostics"].get("plan_views") or {}
        rows = [(title, "sheet_without_masks") for title in seen.get("without_masks", [])]
        rows += [(title, "sheet_unscaled") for title in seen.get("unscaled", {}).values()]
        for title, reason in rows:
            # Плита без отметки в заголовке: её место даёт порядок листов.
            plate = _PLATE.search(title) and not _DETAIL.search(title)
            levels = title_levels(title)[0] or ([None] if plate or not title else [])
            loose += [Loose(int(page["page"]), z, part(title), reason) for z in levels]
    known = {n.page for g in groups for n in g.nodes}
    for page in pages:
        if (page["diagnostics"].get("plan_views") or {}).get("failed"):
            title = str(page["sheet"].get("title") or "")
            levels = title_levels(title)[0] or [None]
            loose += [Loose(int(page["page"]), z, part(title), "sheet_unread") for z in levels]
    for group in groups:
        own = {n.page for n in group.nodes}
        parts = {n.part for n in group.nodes}
        group.loose = [
            x
            for x in loose
            if x.page in own
            or (
                x.page not in known
                and (
                    x.part in parts
                    or any(x.part & p for p in parts)
                    # Ни корпуса, ни отметки: чья это плита, по заголовку не видно.
                    or (x.level is None and not x.part)
                )
            )
        ]
        for n in group.nodes:
            if n.view.get("reason") == UNREAD_PACK:
                levels = n.view["title_mm"] or [None]
                group.loose += [Loose(n.page, z, n.part, UNREAD_PACK) for z in levels]
            elif not n.tops:
                # Отметка плана не прочитана: высоту мимо него не берём, есть на нём плита или нет.
                levels = n.view.get("title_mm") or [None]
                group.loose += [Loose(n.page, z, n.part, "sheet_unread") for z in levels]
    return groups


def _missing_floor(group: Group, low: int, high: int) -> bool:
    """Между листами с номерами этажей пропущен этаж."""
    named = [pair for n in group.nodes for pair in n.floors()]
    below = [floor for floor, top in named if top <= low + _SAME_MM]
    above = [floor for floor, top in named if top >= high - _SAME_MM]
    if not below or not above:
        return False
    a, b = max(below), min(above)
    return bool(b - a > (2 if a < 0 < b else 1))


def _piece(shape: BaseGeometry, rest: BaseGeometry, whole: BaseGeometry) -> BaseGeometry | None:
    """Часть вертикали под контуром: вся, если вне его только кромка; None — кромка под ним."""
    inside, outside = rest.intersection(shape), rest.difference(shape)
    least = _SLIVER * whole.buffer(-_EDGE_MM).area
    under, beyond = (g.buffer(-_EDGE_MM).area > least for g in (inside, outside))
    if under and beyond:
        return inside
    if under == beyond:
        # Край идёт вдоль стены: длина одна, решает большая часть сечения.
        return rest if covers(shape, rest) else None
    return rest if under else None


def _above(
    group: Group, start: int, area: BaseGeometry
) -> list[tuple[BaseGeometry, int | None, Record, Passed]]:
    """Части вертикали с листа отметки start: отметка верха каждой, основание и пройденные планы."""
    plates = [(p.level, p) for p in group.plates() if p.level is not None]
    # План плит о вертикали молчит, пока его плита построена: иначе она могла быть над ней.
    drawn = [(z, n) for n in group.nodes if n.shows or not n.built for z in n.tops]
    floor = start + _STOREY_MM
    levels = sorted({z for z, _ in (*plates, *drawn) if z > floor})
    found: list[tuple[BaseGeometry, int | None, Record, Passed]] = []
    passed: Passed = ()
    rest = area
    for level in levels:
        if level <= floor:
            continue
        floor = level + _SAME_MM
        same = [p for z, p in plates if level <= z <= floor]
        for plate in sorted(same, key=lambda p: (not p.confirmed, p.level)):
            piece = _piece(plate.shape, rest, area)
            if piece is None:
                continue
            mm, shift = plate.at(piece)
            proof: Record = {"above": plate.sheet}
            if not plate.confirmed:
                proof["above_unconfirmed"] = True
            top = (plate.level or 0) + shift
            if plate.disputed:
                mm = None
            if mm is not None and plate.assumed(piece):
                proof["above_same_fill"] = True
            if mm is None:
                guess = {"candidate": top - plate.candidate_mm} if plate.candidate_mm else {}
                why = DISPUTED_LEVEL if plate.disputed else "above_thickness_unknown"
                proof = {"reason": why, **proof, **guess}
            found.append((piece, None if mm is None else top - mm, proof, passed))
            if piece is rest:
                return found
            rest = rest.difference(piece)
        upper = [n for z, n in drawn if level <= z <= floor]
        if upper and not any(p.confirmed for p in same):
            proof = {"reason": "above_plate_missing", "above": upper[0].name}
            return [*found, (rest, None, proof, passed)]
        for node in upper:
            # Плиты здесь нет, но вертикаль начерчена и выше: дальше её считает тот лист.
            # Плита того же листа повыше накроет вертикаль сама.
            own = [p.shape for p in node.plates if p.confirmed and (p.level or 0) > floor]
            place = union_all(list(node.uprights().values())).difference(union_all(own))
            piece = _piece(place, rest, area)
            if piece is None:
                continue
            found.append((piece, level, {"above": node.name, "continues": True}, passed))
            if piece is rest:
                return found
            rest = rest.difference(piece)
        if shown := tuple(n for n in upper if n.shows):
            passed = (*passed, (level, shown))
    return [*found, (rest, None, {"reason": "no_plate_above"}, passed)]


def _base(group: Group, node: Node, area: BaseGeometry) -> int | None:
    """Верх плиты под вертикалью; вне плиты — отметка вида, если она одна.

    Участок без доказанной отметки отметкой вида не подменяется: низ вертикали неизвестен.
    """
    titled = node.tops[:1] or list(node.view.get("title_mm") or [])
    if not titled:
        return None
    low, high = min(titled) - _SAME_MM, max(titled) + _SAME_MM
    under = {
        p.sheet == node.name: p
        for p in group.plates()
        if p.confirmed and p.level is not None and low <= p.level <= high and covers(p.shape, area)
    }
    plate = under.get(True, under.get(False))
    if plate is not None and plate.level is not None:
        return None if plate.unlevelled(area) else plate.level + plate.at(area)[1]
    return titled[0] if len(titled) == 1 else None


def _doubted(group: Group, node: Node) -> bool:
    """Отметку дал только заголовок, а рядом с ней здесь же стоит подписанная плита другого листа.

    Двух перекрытий ближе этажа друг к другу не бывает: чьи это вертикали и откуда их считать,
    по листу не видно, а этажом ниже они уже посчитаны, как и плита. Спорен весь вид, а не
    вертикали под подписанной плитой: рядом с ней бывают места без подписи.
    """
    key = node.view.get("main")
    main = node.view["plates"].get(key) or {}
    if node.view.get("source") != "title" or len(node.tops) != 1 or main.get("top_mm") is not None:
        return False
    # На листе без плиты место вида — его вертикали.
    place = node.shapes[key][1] if key in node.shapes else union_all([*node.uprights().values()])
    near = union_all(
        [
            p.shape
            for p in group.plates()
            if p.sheet != node.name
            and p.label_mm is not None
            and p.level is not None
            and _SAME_MM < abs(p.level - node.tops[0]) < _STOREY_MM
        ]
    )
    return bool(near.intersection(place).area >= _COVER * min(near.area, place.area) > 0)


def _dispute(node: Node) -> None:
    """Вид со спорной отметкой: плиты без своей подписи отметки — справка, как и вертикали."""
    node.disputed = True
    rows = node.view["plates"].values()
    _withhold(node.view, DISPUTED_LEVEL, [r for r in rows if r.get("top_mm") is None])
    node.plates = [
        p
        if p.label_mm is not None
        else replace(p, mm=None, candidate_mm=p.mm or p.candidate_mm, disputed=True)
        for p in node.plates
    ]


def _upright(
    group: Group, node: Node, area: BaseGeometry, counted: Mapping[int, BaseGeometry]
) -> list[Record]:
    """Высоты вертикали по частям. counted — место этажа, посчитанное на листе раньше."""
    atoms: list[tuple[BaseGeometry, frozenset[int]]] = [(area, frozenset())]
    for storey, place in counted.items():
        cut = [(g, g.intersection(place), gone) for g, gone in atoms]
        atoms = [(g.difference(place), gone) for g, _, gone in cut]
        atoms += [(common, gone | {storey}) for _, common, gone in cut]
    found: list[tuple[float, Record]] = []
    for atom, gone in atoms:
        if atom.area <= _ROUNDING * area.area or len(gone) == len(node.tops) > 0:
            continue
        for part_area, row in _climb(group, node, atom, gone):
            same = next((i for i, (_, r) in enumerate(found) if r == row), None)
            if same is None:
                found.append((part_area, row))
            else:
                found[same] = (found[same][0] + part_area, row)
    if len(found) == 1 and found[0][0] >= (1 - _ROUNDING) * area.area:
        return [found[0][1]]
    return [{"share": round(size / area.area, 4), **row} for size, row in found]


def _climb(
    group: Group, node: Node, area: BaseGeometry, gone: frozenset[int]
) -> list[tuple[float, Record]]:
    """Высота за этажи вида, кроме посчитанных раньше: по одной на часть с плитой своего уровня."""

    def whole(row: Record) -> list[tuple[float, Record]]:
        return [(area.area, row)]

    if node.view.get("reason") == UNREAD_PACK:
        # Сколько этажей и плит в пачке, неизвестно: до следующего листа стена идёт не одна.
        return whole({"reason": UNREAD_PACK})
    low = None if node.disputed else _base(group, node, area)
    if low is None:
        return whole({"reason": node.view.get("reason") or DISPUTED_LEVEL})
    climb = inner = 0
    guessed = False
    assumed: Record = {}
    last = len(node.tops) - 1
    if last > 0:
        # Внутри пачки над вертикалью каждый раз та же плита этого листа.
        own = next((p for p in node.plates if covers(p.shape, area)), None)
        if own is None and not any(p.confirmed for p in node.plates):
            return whole({"reason": "own_plate_missing"})
        mm = own.at(area)[0] if own else 0
        if mm is None and own:
            mm, guessed = own.candidate_mm, True
        if mm is None:
            return whole({"reason": "above_thickness_unknown", "above": node.name})
        climb = node.tops[-1] - node.tops[0]
        steps = enumerate(pairwise(node.tops))
        inner = sum(b - a - mm for i, (a, b) in steps if i not in gone)
        if own and inner and own.assumed(area):
            assumed = {"above_same_fill": True}
    why = {"reason": "above_thickness_unknown", "above": node.name}
    if node.view.get("tops_disputed"):
        # Подписи плиты спорят: отметка заголовка — справка, у пачки не хватит и её.
        why, guessed = {"reason": "ambiguous_levels"}, True
        if len(node.view["floors"]) > 1:
            return whole(why)
    if last > 0 and last in gone:
        row: Record = {"above": node.name, **assumed}
        return whole({**why, "candidate_mm": inner} if guessed else {"height_mm": inner, **row})
    # Приямок ниже своей плиты: сама плита следующим перекрытием не считается.
    start = max([low + climb, *(node.tops or node.view.get("title_mm") or [])])
    found: list[tuple[float, Record]] = []
    for piece, top, proof, passed in _above(group, start, area):
        row = _height(group, node, start, low + climb, inner, top, proof)
        if guessed and "height_mm" in row:
            row = {**why, "candidate_mm": row["height_mm"]}
        elif "height_mm" in row:
            row |= assumed
        gap = None
        if "height_mm" in row and top is not None and passed:
            closing = next(n for n in group.nodes if n.name == row["above"])
            storeys = [(z, {n.name: n.plan for n in nodes}) for z, nodes in passed]
            above = closing.name, closing.plan, top
            empty, name = unproved(piece, area, storeys, node.plan, above)
            gap = None if empty.is_empty else _piece(empty, piece, area)
        if gap is None:
            found.append((piece.area, row))
            continue
        if gap is not piece:
            found.append((piece.difference(gap).area, row))
        refusal = {"reason": NOT_DRAWN, "above": name, "candidate_mm": row["height_mm"]}
        found.append((gap.area, refusal))
    return found


def _height(
    group: Group, node: Node, start: int, low: int, inner: int, top: int | None, proof: Record
) -> Record:
    guess = proof.pop("candidate", None)
    if top is None:
        if guess is not None and guess > low:
            proof["candidate_mm"] = inner + guess - low
        return proof
    height = inner + top - low
    if top <= low:
        return {"reason": "ambiguous_levels", "above": proof["above"]}
    if _missing_floor(group, start, top):
        return {"reason": "missing_floor", "above": proof["above"]}
    for other in group.loose:
        # Чужая схема без масок между уровнями: стоит ли её плита над вертикалью, не видно.
        if other.between(start, top, (node.page, int(proof["above"].partition(".")[0]))):
            reason = {"reason": other.reason, "above": str(other.page)}
            return {**reason, "candidate_mm": height}
    return {"height_mm": height, **proof}


def _layers(node: Node, key: str) -> list[list[tuple[int, BaseGeometry]]]:
    """Плита по этажам вида: место участка со своей отметкой — на ней, остальное — на своей."""
    shape = node.shapes[key][1]
    if len(node.tops) > 1:
        return [[(top, shape)] for top in node.tops]
    level = next((p.level for p in node.plates if p.key == key), None)
    if level is None:
        return []
    rest = shape
    rows: list[tuple[int, BaseGeometry]] = []
    for name, top in node.zone_tops.items():
        if abs(top - level) > _SAME_MM:
            rows.append((top, rest.intersection(node.shapes[name][1])))
            rest = rest.difference(node.shapes[name][1])
    return [[*rows, (level, rest)]]


def _entry(top: int, common: Sequence[tuple[str, BaseGeometry]], area: float) -> Record:
    """Повтор на одной отметке: сколько вычесть и на каком листе это место посчитано."""
    near = max(common, key=lambda row: row[1].area)[0]
    return {"top_mm": top, "sheet": near, "area_m2": round(area / 1e6, 3)}


def _repeated_plates(
    node: Node, before: Sequence[Node]
) -> tuple[dict[str, list[Record]], dict[int, list[tuple[str, BaseGeometry]]]]:
    """Части плит, посчитанные на листах раньше, и их место на каждом этаже вида."""
    old = [
        (n.name, level, shape)
        for n in before
        if n.tops
        for key in dict.fromkeys(p.key for p in n.plates if p.confirmed and p.mm is not None)
        for layer in _layers(n, key)
        for level, shape in layer
    ]
    # Участок плиты без своей толщины посчитан сам — если доказаны место и отметка вида.
    old += [
        (n.name, top, shape)
        for n in before
        if n.tops and not n.view.get("reason")
        for p in n.plates
        if p.zones_only and p.confirmed
        for shape, mm, top in p.zones
        if mm and top is not None
    ]
    found: dict[str, list[Record]] = {}
    places: dict[int, list[tuple[str, BaseGeometry]]] = {}
    for key, (cls, _) in node.shapes.items():
        if cls not in PLATES:
            continue
        for storey, layer in enumerate(_layers(node, key)):
            common = [
                (name, shape.intersection(other))
                for level, shape in layer
                for name, top, other in old
                if abs(level - top) <= _SAME_MM
            ]
            whole = union_all([g for _, g in common])
            if whole.area > _MIN_REPEAT_MM2:
                row = _entry(layer[-1][0], common, whole.area)
                found.setdefault(key, []).append(row)
                places.setdefault(storey, []).append((row["sheet"], whole))
    return found, places


def _shared(shape: BaseGeometry, place: BaseGeometry) -> BaseGeometry | None:
    """Посчитанная раньше часть: вся, если вне её осталась только неточность обводки."""
    edge = min(_EDGE_MM, shape.area / shape.length / 2)
    rest = shape.difference(place).buffer(-edge)
    if covers(place, shape) and rest.area <= _SLIVER * shape.buffer(-edge).area:
        return shape
    common = shape.intersection(place)
    return common if common.area > _SLIVER * shape.area else None


def _repeats(node: Node, before: Sequence[Node]) -> dict[str, dict[int, BaseGeometry]]:
    """Одно место на одной отметке считается один раз: повтор — у листа позже.

    У пачки этажей повторяется отдельный этаж, остальные остаются за этим листом. Возвращает
    место вертикалей, посчитанное раньше, по этажам вида.
    """
    found, places = _repeated_plates(node, before)
    counted: dict[str, dict[int, BaseGeometry]] = {}
    for key, (cls, shape) in node.shapes.items():
        if cls in _ZONES:
            # Участок — поправка к плите: он повторён там же, где из неё вычтено место.
            for storey, hosts in places.items():
                common = [(name, g.intersection(shape)) for name, g in hosts]
                whole = _shared(shape, union_all([g for _, g in hosts]))
                if whole is not None:
                    top = node.tops[storey] if node.tops else node.zone_tops.get(key, 0)
                    found.setdefault(key, []).append(_entry(top, common, whole.area))
            continue
        kin = UPRIGHTS if cls in UPRIGHTS else {cls} & {"beam", "capital"}
        for storey, top in enumerate(node.tops if kin else ()):
            same = [
                (n.name, g.intersection(shape))
                for n in before
                # Лист со спорной отметкой своих вертикалей и балок не считает.
                if not n.disputed and any(abs(z - top) <= _SAME_MM for z in n.tops)
                for c, g in n.shapes.values()
                if c in kin and g.intersects(shape)
            ]
            whole = _shared(shape, union_all([g for _, g in same]))
            if whole is not None:
                found.setdefault(key, []).append(_entry(top, same, whole.area))
                if cls in UPRIGHTS:
                    counted.setdefault(key, {})[storey] = whole
    if found:
        node.view["repeats"] = found
    return counted


def _part_note(node: Node, group: Group) -> str | None:
    """Лист без корпуса или общий для нескольких сопоставлен с листами разных корпусов."""
    others = [n.part for n in group.nodes if n.part and n.part != node.part]
    if not others:
        return None
    if not node.part:
        return "part_unknown"
    return "parts_shared" if any(p < node.part for p in others) else None


def add_heights(pages: Sequence[Mapping[str, Any]], draw: Draw = lambda _: None) -> None:
    """Дописать видам `uprights` и `repeats`. Маски листов не меняются.

    Без чертежа `draw` остаются два довода за высоту через этаж: плита того же этажа и спорное
    сечение. Контур и фрагмент не доказать, поэтому готовые маски пересчитывают вместе с PDF.
    """
    for group in _groups(pages, draw):
        order = sorted(group.nodes, key=lambda n: (n.page, n.roi or 0))
        for node in [n for n in order if _doubted(group.seen_by(n), n)]:
            _dispute(node)
        for i, node in enumerate(order):
            seen = group.seen_by(node)
            if note := _part_note(node, seen):
                node.view["part_note"] = note
            before = [n for n in order[:i] if not apart(node.part, n.part)]
            counted = _repeats(node, before)
            node.view["uprights"] = {
                key: _upright(seen, node, area, counted.get(key, {}))
                for key, area in node.uprights().items()
            }


def _fail(record: Record, error: Exception) -> None:
    record["diagnostics"]["plan_views"] = {"views": [], "failed": type(error).__name__}


def add_plan_views(
    pdf: pymupdf.Document,
    pages: Sequence[Record],
    read: Read[Line],
    strokes: Read[Stroke],
) -> None:
    """Сведения для счёта объёма — отдельно от масок; их отказ масок тома не отменяет.

    Отказ чтения остаётся за своим листом, остальные листы тома считаются.
    """
    for record in pages:
        try:
            page = pdf[record["page"] - 1]
            record["diagnostics"]["plan_views"] = plan_views(page, read(page), record)
        except _FAULTS as error:
            _fail(record, error)

    @cache
    def draw(number: int) -> Drawing | None:
        try:
            page = pdf[number - 1]
            return Drawing(strokes(page), [line.text for line in read(page)])
        except _FAULTS:
            return None

    try:
        add_heights(pages, draw)
    except _FAULTS as error:
        # Без общей сетки не найти повторов: посчитанное дважды хуже непосчитанного.
        for record in pages:
            _fail(record, error)
