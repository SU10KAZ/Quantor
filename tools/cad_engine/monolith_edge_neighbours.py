"""Спорный край плиты против принятых плит соседних томов (решение владельца от 25.12).

Лист соседнего тома садится на сетку спорного вида по общим маркам осей: поворот и сдвиг, масштаб
каждого листа остаётся его собственным. Место внутри чужой плиты той же отметки отрезается, край
доказывают свои линии листа и граница чужой плиты. Спорная плита и плита, сама принятая по опоре,
ничего не подтверждают: иначе два спорных края подтвердили бы друг друга.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from cad_monolith import line_plans
from shapely import union_all
from shapely.affinity import affine_transform
from shapely.errors import ShapelyError
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

from monolith_edge_review import accept, hatch_pen, read_ink
from monolith_edge_support import _TOL_MM, Ink, _edge, check
from monolith_edge_views import accept_view, min_plate_mm2, remainder, titled, twin_walls, view_ink
from monolith_plan_heights import _SAME_MM
from monolith_sheet_places import (
    DISPUTED,
    SUPPORTED,
    Affine,
    Grid,
    Sheet,
    axes_seat,
    common_marks,
    from_page,
    linked_grid,
    outline,
    page_views,
    sheet_of,
    to_page,
    volume_grid,
)

if TYPE_CHECKING:
    import pymupdf
    from cad_monolith.params import Params

SCHEMA: Final = "quantor.monolith_edge_neighbours.v1"
_PLATES: Final = frozenset({"slab", "foundation"})
# Маски соседа построены другим запуском, возможно, прежней версией: полей может не быть.
_BROKEN: Final = (
    ArithmeticError,
    AttributeError,
    LookupError,
    RuntimeError,
    TypeError,
    ValueError,
    ShapelyError,
)

type Record = dict[str, Any]
# Номер вида, оси, масштаб и элементы — как у `page_views`.
type View = tuple[int | None, Mapping[str, object], float, list[Mapping[str, Any]]]


@dataclass(frozen=True)
class Neighbour:
    """Маски соседнего тома."""

    sha256: str
    pdf_sha256: str | None
    pages: tuple[Record, ...]


@dataclass(frozen=True)
class _Source:
    """Плиты одной отметки с одного вида соседнего тома в сетке спорного вида."""

    neighbour: str
    page: int
    view: int | None
    marks: tuple[int, int]
    residual_mm: float
    # Общих марок с листами своего тома, через которые лист посажен; None — посажен сам.
    linked: tuple[int, int] | None
    # Принятые по начерченному краю: только они и подтверждают.
    plates: tuple[Polygon, ...]
    # Все принятые, в том числе по опоре: их место занято, второй раз в объём не входит.
    taken: tuple[Polygon, ...]
    # Здесь край чужой плиты проведён по обрезу листа, а не по линии чертежа.
    cuts: tuple[Polygon, ...]
    # Отметка не прочитана, но вид её не исключает: место, возможно, уже посчитано.
    unread: tuple[Polygon, ...]


@dataclass(frozen=True)
class _Search:
    """Что нашлось в соседних томах: источники либо причина отказа и лучшее число общих марок."""

    sources: tuple[_Source, ...]
    reason: str | None
    marks: tuple[int, int]


def read_neighbours(paths: Sequence[Path]) -> list[Neighbour]:
    found: list[Neighbour] = []
    for path in paths:
        raw = path.read_bytes()
        data = json.loads(raw)
        digest = hashlib.sha256(raw).hexdigest()
        found.append(
            Neighbour(digest, data.get("source", {}).get("pdf_sha256"), tuple(data["pages"]))
        )
    return found


def _views(record: Mapping[str, Any]) -> list[View]:
    """Виды с подтверждённым масштабом. Имя вида `view` ставит портал позже, здесь — рамка `roi`."""
    scales = record["diagnostics"].get("view_scales") or {}

    def confirmed(view: int | None) -> bool:
        rows = [v for name, v in scales.items() if str(name).partition(".")[0] == str(view)]
        (scale,) = [record["scale"]] if view is None else rows
        return bool(scale.get("confirmed", scale.get("status") == "confirmed"))

    return [row for row in page_views(record, framed=True) if confirmed(row[0])]


def _place(axes: Mapping[str, object], grid: Grid, k: float) -> tuple[Affine, Affine] | None:
    """Посадка осей — для марок и посадка листа — для масок."""
    flat = axes_seat(axes, grid, k)
    return None if flat is None else (flat, from_page(axes, flat))


def _top(record: Mapping[str, Any], view: int | None, element: str) -> float | None:
    """Отметка верха плиты из сведений вида; не прочитана — None, и ничему не равна."""
    for row in (record["diagnostics"].get("plan_views") or {}).get("views", []):
        if view is None or row.get("roi") == view:
            plate = row.get("plates", {}).get(element)
            if plate:
                top = plate.get("top_mm")
                return None if top is None else float(top)
    return None


def _same_level(
    record: Mapping[str, Any], view: int | None, element: str, level: float
) -> bool | None:
    """Та же ли отметка верха у чужой плиты; None — не прочитана, а вид её не исключает."""
    top = _top(record, view, element)
    rows = (record["diagnostics"].get("plan_views") or {}).get("views", [])
    own = [r for r in rows if element in r.get("plates", {}) and view in (None, r.get("roi"))]
    tops = [float(z) for r in own for z in r.get("tops_mm") or []] if top is None else [top]
    near = any(abs(z - level) <= _SAME_MM for z in tops)
    return near if top is not None or (tops and not near) else None


def _shapes(elements: Sequence[Mapping[str, Any]], place: Affine) -> tuple[Polygon, ...]:
    return tuple(
        affine_transform(Polygon(r[0], r[1:]), place).buffer(0)
        for e in elements
        for r in e["polygons_pt"]
    )


def _search(neighbours: Sequence[Neighbour], grid: Grid, level: float | None) -> _Search:
    best = (0, 0)
    seated = plated = False
    found: list[_Source] = []
    for neighbour in neighbours:
        views = [(record, *view) for record in neighbour.pages for view in _views(record)]
        # Лист, которому своих общих марок мало, держат соседние листы его тома.
        wide = linked_grid(grid, [(axes, k) for _, _, axes, k, _ in views])
        for record, view, axes, k, elements in views:
            nx, ny, _ = common_marks(axes, grid)
            best = max(best, (nx, ny), key=lambda m: (min(m), sum(m)))
            placed, linked = _place(axes, grid, k), None
            if placed is None:
                placed = _place(axes, wide, k)
                # Марка, общая со спорным видом, посадке через соседние листы не противоречит.
                if placed is None or common_marks(axes, grid, placed[0])[:2] != (nx, ny):
                    continue
                linked = common_marks(axes, wide, placed[0])
            seated = True
            flat, full = placed
            plates = [e for e in elements if e["class"] in _PLATES]
            own = [e for e in plates if e["details"].get("perimeter") != SUPPORTED]
            plated = plated or bool(own)
            if level is None:
                continue
            same = {e["id"]: _same_level(record, view, str(e["id"]), level) for e in plates}
            if not any(answer is not False for answer in same.values()):
                continue
            nx, ny, residual = common_marks(axes, grid, flat)
            if linked is not None:
                residual = max(residual, linked[2])
            found.append(
                _Source(
                    neighbour.sha256,
                    int(record["page"]),
                    view,
                    (nx, ny),
                    residual,
                    None if linked is None else linked[:2],
                    _shapes([e for e in own if same[e["id"]]], full),
                    _shapes([e for e in plates if same[e["id"]]], full),
                    _shapes(
                        [e for e in elements if e["details"].get("reason") == "sheet_cut"], full
                    ),
                    _shapes([e for e in plates if same[e["id"]] is None], full),
                )
            )
    if any(s.plates for s in found):
        return _Search(tuple(found), None, best)
    reason = "few_marks"
    if seated:
        reason = "no_accepted_plate"
    if plated:
        unread = level is None or any(s.unread for s in found)
        reason = "level_unread" if unread else "level_mismatch"
    return _Search((), reason, best)


def _pieces(shape: BaseGeometry, others: BaseGeometry) -> list[Polygon]:
    """Что остаётся от спорной плиты вне чужих. Полоса уже допуска — та же линия, не плита."""
    rest = shape.difference(others)
    return [
        g
        for g in getattr(rest, "geoms", [rest])
        if isinstance(g, Polygon) and not g.buffer(-_TOL_MM).is_empty
    ]


def _page_ring(shape: Polygon, place: Affine) -> Polygon:
    """Кусок плиты в пунктах листа вместе с отверстиями."""
    holes = [to_page(Polygon(r), place).exterior for r in shape.interiors]
    return Polygon(to_page(Polygon(shape.exterior), place).exterior, holes)


def _refusal(element: Mapping[str, Any], view: int | None, reason: str) -> Record:
    return {
        "schema": SCHEMA,
        "element": str(element["id"]),
        "view": view,
        "confirmed": False,
        "accepted": False,
        "reason": reason,
    }


def _own_sheet(record: Record, element: Record, own: Sheet, grid: Grid) -> Sheet:
    """У вида плиты вертикалей нет: их показывает план вертикалей того же листа."""
    if own.walls or element["details"].get("roi") is None:
        return own
    twin = twin_walls(record, element["details"]["roi"])
    if twin is None:
        return own
    for view, axes, k, _ in _views(record):
        if view == twin[0] and (placed := _place(axes, grid, k)):
            return replace(own, walls=_shapes(twin[1], placed[1]))
    return own


def _inspect(
    pdf: pymupdf.Document,
    params: Params,
    pages: Mapping[int, Record],
    record: Record,
    element: Record,
    view: int | None,
    own: Sheet,
    sheets: Sequence[Sheet],
    grid: Grid,
    neighbours: Sequence[Neighbour],
) -> tuple[Record, list[Polygon], list[Polygon]]:
    """Ответ по одному спорному краю и его куски в пунктах листа: подтверждённые и остальные.

    Куски разделены принятой чужой плитой, поэтому каждый решается отдельно.
    """
    name = str(element["id"])
    shapes = [shape for found, shape in own.disputed if found == name]
    level = _top(record, view, name)
    entry = _refusal(element, view, "neighbour_missing") | {
        "level_mm": level,
        "area_m2": round(sum(s.area for s in shapes) / 1e6, 1),
    }
    if not neighbours:
        return entry, [], []
    # Спорный край хранится полосой вокруг линии; сплошное пятно — незамкнутый проём, не плита.
    if not shapes or any(len(rings) < 2 for rings in element["polygons_pt"]):
        return entry | {"reason": "not_an_edge"}, [], []
    search = _search(neighbours, grid, level)
    entry |= {"reason": search.reason, "marks": list(search.marks)}
    if not search.sources:
        return entry, [], []
    unread = union_all([g for s in search.sources for g in s.unread])
    if any(_pieces(shape.intersection(unread), Polygon()) for shape in shapes):
        return entry | {"reason": "level_unread"}, [], []

    own = _own_sheet(record, element, own, grid)
    page, roi = pdf[int(record["page"]) - 1], element["details"].get("roi")
    ink: Ink | None = None
    if line_plans.is_line_plan(page):
        pen = hatch_pen(record, pages) if record.get("scale") else None
        ink = read_ink(page, params, record, own, pen) if pen else None
    elif roi is not None and titled(record, roi):
        ink = view_ink(page, record, roi, own.place)
    if all(check(shape, own, sheets, ink).confirmed for shape in shapes):
        # Край начерчен целиком, движок спорит о другом: сосед здесь ничего не решает.
        return entry | {"reason": "edge_drawn"}, [], []

    others = union_all([g for s in search.sources for g in s.taken])
    cuts = union_all([g for s in search.sources for g in s.cuts])
    # Плита соседа бывает на двух листах: граница — у общего контура, а не у стыка листов.
    border = [
        line
        for g in outline([g for s in search.sources for g in s.plates])
        if not (line := g.exterior.difference(cuts)).is_empty
    ]
    if ink:
        # Линии в глубине чужой плиты — её конструкции: наружным контур они не опровергают.
        core = others.buffer(-2 * _TOL_MM)
        ink = Ink(
            tuple(g for g in ink.thick if not core.contains(g)),
            tuple(g for g in ink.medium if not core.contains(g)),
        )
    pieces = [g for shape in shapes for g in _pieces(shape, others)]
    results = []
    for piece in pieces:
        # Вертикали чужой части считает тот том, соседнего куска — он сам: они не «выпали».
        elsewhere = union_all([others, *(g for g in pieces if g is not piece)])
        rests = [(w, w.difference(elsewhere)) for w in own.walls]
        # Меньше доли, с которой и `_outer_faces` считает стену стоящей на плите, — остаток счёта.
        walls = tuple(rest for w, rest in rests if rest.area > 0.02 * w.area)
        outer = Polygon(piece.exterior)
        sheet = replace(own, walls=walls)
        results.append(check(outer, sheet, sheets, ink, foreign=border, taken=elsewhere))
    edges = [_edge(g) for g in pieces]
    total = sum(len(e.points) for e in edges)
    sources: list[Record] = []
    for source in search.sources:
        lines = [g.exterior for g in outline(source.plates)]
        near = sum(sum(e.near(lines)) for e in edges)
        cut = sum(s.intersection(union_all(source.taken)).area for s in shapes)
        if near or cut >= 1:
            sources.append(
                {
                    "masks_sha256": source.neighbour,
                    "page": source.page,
                    "view": source.view,
                    "marks": list(source.marks),
                    "residual_mm": round(source.residual_mm, 1),
                    **({"linked_marks": list(source.linked)} if source.linked else {}),
                    "share": round(near / total, 3) if total else 0.0,
                    "cut_m2": round(cut / 1e6, 1),
                }
            )
    small = min_plate_mm2(params)
    rows = list(zip(pieces, results, strict=True))
    ready = [bool(sources) and r.confirmed and g.area >= small for g, r in rows]
    reason = None if pieces else "inside_neighbour"
    if not all(ready):
        # Обрезок меньше наименьшей плиты движка плитой не станет, даже если край его доказан.
        loose = any(not r.confirmed for r in results) or not sources
        reason = "edge_mismatch" if loose else "too_small"
    entry |= {
        "confirmed": any(ready),
        "reason": reason,
        "cut_m2": round(sum(s.intersection(others).area for s in shapes) / 1e6, 1),
        "sources": sources,
        "pieces": [
            {
                "area_m2": round(g.area / 1e6, 1),
                "drawn": round(r.drawn, 3),
                "proven": round(r.proven, 3),
                "proven_gap_m": round(r.proven_gap_mm / 1000, 1),
                "walls_inside": None if r.walls_inside is None else round(r.walls_inside, 3),
                "failed": list(r.failed),
                "confirmed": good,
            }
            for g, r, good in zip(pieces, results, ready, strict=True)
        ],
    }
    rings = [(_page_ring(g, own.place), good) for g, good in zip(pieces, ready, strict=True)]
    return entry, [g for g, good in rings if good], [g for g, good in rings if not good]


def _review_view(
    pdf: pymupdf.Document,
    params: Params,
    pages: Mapping[int, Record],
    record: Record,
    target: View,
    disputed: Sequence[Record],
    neighbours: Sequence[Neighbour],
    accepted: bool,
) -> list[Record]:
    """Спорные края одного вида. При приёме меняется лист, поэтому ответы пишутся по одному."""
    view, axes, k, _ = target
    grid = volume_grid([(axes, k)])
    own: Sheet | None = None
    sheets: list[Sheet] = []
    seats = [(other, row) for other in pages.values() for row in _views(other)]
    for order, (other, (roi, marks, scale, elements)) in enumerate(seats):
        if placed := _place(marks, grid, scale):
            sheet = sheet_of("", int(other["page"]), roi, order, elements, placed[1])
            sheets.append(sheet)
            if other is record and roi == view:
                own = sheet
    found: list[Record] = []
    for element in disputed:
        if own is None:
            found.append(_refusal(element, view, "few_marks"))
            continue
        entry, pieces, left = _inspect(
            pdf, params, pages, record, element, view, own, sheets, grid, neighbours
        )
        found.append(entry)
        if not (accepted and entry["confirmed"]):
            continue
        ground = {
            "schema": SCHEMA,
            "source": entry["element"],
            "cut_m2": entry["cut_m2"],
            "sources": entry["sources"],
        }
        page = pdf[int(record["page"]) - 1]
        rest = remainder(element, left, entry) if left else None
        if not line_plans.is_line_plan(page):
            problem = accept_view(page, params, record, element, pieces, k, ground, rest)
        elif view is None:
            pen = hatch_pen(record, pages)
            problem = accept(page, params, record, pieces, ground, rest, pen)
        else:
            # Лист линейных схем с несколькими планами собирает свой модуль, здесь его правил нет.
            problem = "several_plans"
        entry |= {"accepted": problem is None, "reason": problem or entry["reason"]}
    return found


def confirm(
    pdf: pymupdf.Document,
    params: Params,
    pages: Mapping[int, Record],
    neighbours: Sequence[Neighbour],
    *,
    accepted: bool = False,
    kept: Collection[int] = (),
    pdf_sha256: str | None = None,
    volume: str = "",
) -> list[Record]:
    """Проверить спорные края тома по соседним томам. Возвращает строки отчёта.

    Ответ пишется в `diagnostics.neighbour_edges` и в сам спорный край: диагностику листа портал
    при публикации читает по списку полей, а сведения элемента сохраняет как есть.
    Листы `kept` защищены: к их маскам привязаны решения человека, они не меняются.
    """
    # Свой же PDF соседом не является: иначе том подтверждал бы себя.
    others = [n for n in neighbours if pdf_sha256 is None or n.pdf_sha256 != pdf_sha256]
    rows: list[Record] = []
    for number, record in sorted(pages.items()):
        left = [
            e
            for e in record["elements"]
            if e["class"] == "review" and e["details"].get("reason") == DISPUTED
        ]
        if not left or number in kept:
            continue
        targets = _views(record)
        entries: list[Record] = []
        while left:
            first = left[0]
            target = next((v for v in targets if any(e is first for e in v[3])), None)
            disputed = [first]
            if target is None:
                found = [_refusal(first, first["details"].get("roi"), "scale_unconfirmed")]
            else:
                disputed = [e for e in left if any(e is own for own in target[3])]
                try:
                    found = _review_view(
                        pdf, params, pages, record, target, disputed, others, accepted
                    )
                except _BROKEN:
                    # Основание — справка: из-за неё том не должен остаться без масок.
                    found = [_refusal(e, target[0], "review_error") for e in disputed]
            left = [e for e in left if all(e is not done for done in disputed)]
            for element, entry in zip(disputed, found, strict=True):
                element["details"]["neighbour_edge"] = entry
            entries += found
        record["diagnostics"]["neighbour_edges"] = entries
        rows += [{"volume": volume, "page": number, **entry} for entry in entries]
    return rows
