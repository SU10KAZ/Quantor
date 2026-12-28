"""Вид с заголовком в проверке края: свои линии, вертикали и сборка принятой плиты.

У линейного плана всё это умеет `monolith_edge_review`: перо края там берётся от штриховки. У вида
с заголовком штриховки плиты нет, и движок ищет край толстым чёрным пером. Здесь те же правила
движка (`edge_bridges`, `plan_masks.separate`), своих порогов нет.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final

from cad_monolith import view_parts
from cad_monolith.contour_plates import _STEPS, _areas, _split, stroke_lines
from cad_monolith.geom import poly_rings
from cad_monolith.paint_zones import BOLD_PT
from cad_monolith.plan_masks import Layers, separate
from shapely import union_all
from shapely.affinity import affine_transform
from shapely.errors import ShapelyError
from shapely.geometry import LineString, Polygon, box

from monolith_edge_support import Ink
from monolith_sheet_places import DISPUTED, SUPPORTED, Affine
from monolith_view_masks import _mask_profile, window

if TYPE_CHECKING:
    import pymupdf
    from cad_monolith.params import Params

type Record = dict[str, Any]

# Чёрное перо — как в `edge_bridges.complete`.
_BLACK: Final = 0.05
_UPRIGHTS: Final = frozenset({"vertical", "wall", "column", "pillar"})
_PLATES: Final = frozenset({"slab", "foundation"})


def titled(record: Mapping[str, Any], roi: int) -> str | None:
    """Тип вида из его собственного заголовка; None — край искали не пером, а заливкой."""
    profile = (record["diagnostics"].get("view_profiles") or {}).get(str(roi)) or {}
    kind = profile.get("view_kind")
    return str(kind) if kind else None


def _area(page: pymupdf.Page, record: Mapping[str, Any], roi: int) -> Polygon:
    (bounds,) = [
        r["bounds_norm"] for r in record["diagnostics"]["region_candidates"] if r["roi"] == roi
    ]
    return box(*window(page, bounds))


def _thick(page: pymupdf.Page, area: Polygon) -> list[LineString]:
    return [
        line
        for line, width, color in stroke_lines(page)
        if width >= BOLD_PT and max(color) < _BLACK and area.contains(line)
    ]


def view_ink(page: pymupdf.Page, record: Mapping[str, Any], roi: int, place: Affine) -> Ink:
    """Толстые линии вида в сетке. Средним пером край вида движок сам не доказывает."""
    lines = _thick(page, _area(page, record, roi))
    return Ink(tuple(affine_transform(line, place) for line in lines), ())


def twin_walls(record: Mapping[str, Any], roi: int) -> tuple[int, list[Record]] | None:
    """План вертикалей того же листа: у вида плиты своих вертикалей нет. Два плана — не ответ."""
    profiles = record["diagnostics"].get("view_profiles") or {}
    twins = [int(name) for name in profiles if titled(record, int(name)) == "vertical"]
    if len(twins) != 1 or twins[0] == roi:
        return None
    walls = [
        e
        for e in record["elements"]
        if e["class"] in _UPRIGHTS and e["details"].get("roi") == twins[0]
    ]
    return twins[0], walls


def min_plate_mm2(params: Params) -> float:
    """Наименьшая плита вида: то, что меньше, движок плитой не считает."""
    return _mask_profile(params).min_slab_m2 * 1e6


def remainder(element: Record, shapes: Sequence[Polygon], answer: Record) -> Record:
    """Край неподтверждённых частей: номер прежний, полоса ±1 pt — как её пишет движок."""
    bands = [Polygon(shape.exterior).exterior.buffer(1) for shape in shapes]
    rest = {
        **element,
        "polygons_pt": [poly_rings(band) for band in bands],
        "details": {**element["details"], "neighbour_edge": answer},
    }
    if "area_pt2" in element:
        rest["area_pt2"] = round(sum(band.area for band in bands), 2)
    return rest


def _parts(
    page: pymupdf.Page, params: Params, allowed: Polygon, layers: Layers, k: float
) -> tuple[list[Record], Record]:
    """Толщина, отметка и участки принятых плит — тем же вызовом, что и в движке."""
    try:
        found = view_parts.extract(
            page.parent, page, allowed, layers.slab, layers.vertical, params, k
        )
    except (ArithmeticError, LookupError, ValueError, ShapelyError) as error:
        return [], {"failed": type(error).__name__}
    rows = [
        {
            "id": part.id,
            "class": part.cls,
            "polygons_pt": [poly_rings(part.geom)],
            "details": dict(part.details),
        }
        for part in found.items
    ]
    return rows, found.log


def accept_view(
    page: pymupdf.Page,
    params: Params,
    record: Record,
    element: Record,
    shapes: Sequence[Polygon],
    k: float,
    ground: Record,
    rest: Record | None = None,
) -> str | None:
    """Заменить спорный край вида плитами `shapes` (пункты листа) с проёмами, как их режет движок.

    `rest` — спорный край частей, которые не подтверждены.

    Возвращает причину отказа; лист при этом не меняется.
    """
    roi = element["details"]["roi"]
    own = [e for e in record["elements"] if e["details"].get("roi") == roi]
    if sum(e["details"].get("reason") == DISPUTED for e in own) > 1:
        return "several_edges"
    allowed = _area(page, record, roi)
    # Замкнутое своей толстой линией внутри плиты движок оставляет кольцом, то есть проёмом.
    loops = _areas(_split(_thick(page, allowed), _STEPS[0]))
    slabs = [
        shape.difference(union_all([g for g in loops if shape.contains_properly(g)]))
        for shape in shapes
    ]
    if not all(isinstance(g, Polygon) and g.is_valid for g in slabs):
        return "slab_holes_conflict"
    walls = [
        Polygon(r[0], r[1:]).buffer(0)
        for e in own
        if e["class"] in _UPRIGHTS
        for r in e["polygons_pt"]
    ]
    layers = Layers("vector")
    separate(layers, slabs, walls, allowed, allowed, k, _mask_profile(params))
    if layers.notes:
        return layers.notes[0]
    solid = union_all([*layers.slab, *layers.vertical])
    double = union_all(layers.openings).intersection(solid).area
    if len(layers.slab) != len(shapes) or double > 1e-3:
        return "slab_holes_conflict"
    kept = [e for e in record["elements"] if e is not element]
    if rest is not None:
        kept.append(rest)
    cls = "foundation" if titled(record, roi) == "foundation" else "slab"
    proof = {"perimeter": SUPPORTED, "edge_support": ground}
    rows = [
        *((cls, g, proof) for g in layers.slab),
        *(("slab_hole", g, {}) for g in layers.openings),
        *(("review", f.shape, {"reason": f.reason, "origin": f.origin}) for f in layers.review),
    ]
    view = {"view": element["details"]["view"]} if "view" in element["details"] else {}
    built: list[Record] = []
    for name, shape, extra in rows:
        # Номера продолжаются: на прежние элементы вида ссылаются сведения о толщине.
        index = 1 + max(
            (
                e["details"].get("index", -1)
                for e in [*own, *built]
                if e["class"] == name and e["id"].startswith(f"{roi}-{name}-")
            ),
            default=-1,
        )
        built.append(
            {
                "id": f"{roi}-{name}-{index}",
                "class": name,
                "polygons_pt": [poly_rings(shape)],
                "details": {"index": index, "roi": roi, **view, **extra},
            }
        )
    parts: list[Record] = []
    if not any(e["class"] in _PLATES for e in own):
        # Движок не разбирал толщину вида, на котором не нашёл ни одной плиты.
        parts, log = _parts(page, params, allowed, layers, k)
        names = {e["id"] for e in [*kept, *built]}
        parts = [
            {**e, "id": f"{roi}-{e['id']}", "details": {"roi": roi, **view, **e["details"]}}
            for e in parts
        ]
        if any(e["id"] in names for e in parts):
            return "ambiguous_element"
        if log:
            record["diagnostics"]["view_profiles"][str(roi)]["parts"] = log
    built += parts
    totals: dict[str, dict[str, int]] = {}
    for row in (elements := [*kept, *built]):
        totals.setdefault(row["class"], {"n": 0})["n"] += 1
    record["elements"], record["totals"] = elements, totals
    if not record["diagnostics"].get("line_warning"):
        record["diagnostics"]["line_warning"] = "supported_perimeter"
    return None
