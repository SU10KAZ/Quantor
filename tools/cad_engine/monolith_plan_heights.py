"""Высоты вертикалей и повторы листов тома: низ вышележащей плиты минус верх своей.

Листы кладутся в общую сетку осей. Высота есть, только если над вертикалью стоит плита с известной
толщиной и отметкой или та же вертикаль начерчена выше; пропуск листа, этажа или толщины — причина,
а не средняя высота. Виды без общих осей и листы разных корпусов между собой не сравниваются.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import pairwise
from typing import Any, Final

import pymupdf
from cad_monolith.plan_evidence import Line
from monolith_plan_levels import PLATES, plan_views, title_levels
from monolith_sheet_places import (
    DISPUTED,
    Affine,
    centre_line,
    page_views,
    seat,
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

UPRIGHTS: Final = frozenset({"vertical", "wall", "column", "pillar"})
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
UNREAD_PACK: Final = "pack_levels_unread"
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

    def at(self, area: BaseGeometry) -> tuple[int | None, int]:
        """Толщина над вертикалью и сдвиг верха участка от основной отметки, мм."""
        for shape, mm, top in self.zones:
            if covers(shape, area):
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
    plates: list[Plate] = field(default_factory=list)
    # Собственные отметки участков: на листе бывает место с другой отметкой.
    zone_tops: dict[str, int] = field(default_factory=dict)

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
            )
            result += [replace(plate, level=level) for level in levels]
    return result


def _groups(pages: Sequence[Mapping[str, Any]]) -> list[Group]:
    """Виды тома по группам с общими осями; схемы без масок и привязки — к листам своей группы."""
    rest = [
        (page, roi, axes, k, list(elements))
        for page in pages
        for roi, axes, k, elements in page_views(page, framed=True)
    ]
    groups: list[Group] = []
    loose: list[Loose] = []
    while rest:
        grid = volume_grid([(axes, k) for _, _, axes, k, _ in rest])
        placed = [(row, seat(row[2], grid, row[3])) for row in rest]
        nodes: list[Node] = []
        for (page, roi, _, _, elements), place in placed:
            views = (page["diagnostics"].get("plan_views") or {}).get("views", [])
            view = next((v for v in views if v["roi"] == roi), None)
            if place is None or view is None:
                continue
            shapes = {
                str(e["id"]): (str(e["class"]), _shape(e, place))
                for e in elements
                if e["class"] != "review"
            }
            node = Node(int(page["page"]), roi, view, shapes)
            node.plates = _plates(node, elements, place)
            nodes.append(node)
        left = [row for row, place in placed if place is None]
        if len(left) == len(rest):
            # Ни одного листа не посадить: у оставшихся меньше двух осей в направлении.
            loose += [
                Loose(int(row[0]["page"]), view["tops_mm"][0], part(view["title"]))
                for row in rest
                for view in (row[0]["diagnostics"].get("plan_views") or {}).get("views", [])
                if view["roi"] == row[1] and view["tops_mm"]
            ]
            break
        rest = left
        if nodes:
            groups.append(Group(nodes, []))
    for page in pages:
        for title in (page["diagnostics"].get("plan_views") or {}).get("without_masks", []):
            loose += [Loose(int(page["page"]), z, part(title)) for z in title_levels(title)[0]]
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
            or (x.page not in known and (x.part in parts or any(x.part & p for p in parts)))
        ]
        for n in group.nodes:
            if n.view.get("reason") == UNREAD_PACK:
                levels = n.view["title_mm"] or [None]
                group.loose += [Loose(n.page, z, n.part, UNREAD_PACK) for z in levels]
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
) -> list[tuple[BaseGeometry, int | None, Record]]:
    """Части вертикали с листа отметки start: отметка верха каждой и основание."""
    plates = [(p.level, p) for p in group.plates() if p.level is not None]
    drawn = [(z, n) for n in group.nodes if n.uprights() for z in n.tops]
    floor = start + _STOREY_MM
    levels = sorted({z for z, _ in (*plates, *drawn) if z > floor})
    found: list[tuple[BaseGeometry, int | None, Record]] = []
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
            if mm is None:
                guess = {"candidate": top - plate.candidate_mm} if plate.candidate_mm else {}
                proof = {"reason": "above_thickness_unknown", **proof, **guess}
            found.append((piece, None if mm is None else top - mm, proof))
            if piece is rest:
                return found
            rest = rest.difference(piece)
        upper = [n for z, n in drawn if level <= z <= floor]
        if upper and not any(p.confirmed for p in same):
            why = {"reason": "above_plate_missing", "above": upper[0].name}
            return [*found, (rest, None, why)]
        for node in upper:
            # Плиты здесь нет, но вертикаль начерчена и выше: дальше её считает тот лист.
            # Плита того же листа повыше накроет вертикаль сама.
            own = [p.shape for p in node.plates if p.confirmed and (p.level or 0) > floor]
            place = union_all(list(node.uprights().values())).difference(union_all(own))
            piece = _piece(place, rest, area)
            if piece is None:
                continue
            found.append((piece, level, {"above": node.name, "continues": True}))
            if piece is rest:
                return found
            rest = rest.difference(piece)
    return [*found, (rest, None, {"reason": "no_plate_above"})]


def _base(group: Group, node: Node, area: BaseGeometry) -> int | None:
    """Верх плиты под вертикалью; вне плиты — отметка вида, если она одна."""
    titled = node.tops[:1] or list(node.view.get("title_mm") or [])
    if not titled:
        return None
    low, high = min(titled) - _SAME_MM, max(titled) + _SAME_MM
    found = {
        p.sheet == node.name: p.level + p.at(area)[1]
        for p in group.plates()
        if p.confirmed and p.level is not None and low <= p.level <= high and covers(p.shape, area)
    }
    if found:
        return found.get(True, found.get(False))
    return titled[0] if len(titled) == 1 else None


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
    low = _base(group, node, area)
    if low is None:
        return whole({"reason": node.view.get("reason") or "ambiguous_levels"})
    climb = inner = 0
    guessed = False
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
    why = {"reason": "above_thickness_unknown", "above": node.name}
    if last > 0 and last in gone:
        row: Record = {"above": node.name}
        return whole({**why, "candidate_mm": inner} if guessed else {"height_mm": inner, **row})
    # Приямок ниже своей плиты: сама плита следующим перекрытием не считается.
    start = max([low + climb, *(node.tops or node.view.get("title_mm") or [])])
    found: list[tuple[float, Record]] = []
    for piece, top, proof in _above(group, start, area):
        row = _height(group, node, start, low + climb, inner, top, proof)
        if guessed and "height_mm" in row:
            row = {**why, "candidate_mm": row["height_mm"]}
        found.append((piece.area, row))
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
                if any(abs(z - top) <= _SAME_MM for z in n.tops)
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


def add_heights(pages: Sequence[Mapping[str, Any]]) -> None:
    """Дописать видам `uprights` и `repeats`. Маски листов не меняются."""
    for group in _groups(pages):
        order = sorted(group.nodes, key=lambda n: (n.page, n.roi or 0))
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
    read: Callable[[pymupdf.Page], Sequence[Line]],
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
    try:
        add_heights(pages)
    except _FAULTS as error:
        # Без общей сетки не найти повторов: посчитанное дважды хуже непосчитанного.
        for record in pages:
            _fail(record, error)
