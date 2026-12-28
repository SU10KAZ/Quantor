"""Шаг после разбора тома: записать опору спорных краёв плиты и, по параметру, принять их.

По умолчанию маски не меняются: действует решение владельца «неподтверждённый край в объём не
входит», поэтому в `details` спорного края появляется только основание. Приём включает отдельный
аргумент; сначала проверяются все листы, затем меняются, и принятый так край опорой не служит.

Отдельный запуск сводит несколько томов: вторая опора — плита соседнего тома на той же отметке.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    import pymupdf
    from cad_monolith.elements import El
    from cad_monolith.params import Params
    from shapely.geometry import Polygon

    from monolith_edge_support import Check, Ink
    from monolith_sheet_places import Sheet

SCHEMA: Final = "quantor.monolith_edge_review.v1"
_EDGE_REASONS: Final = frozenset({"slab_unconfirmed", "slab_edge_gap"})
# Что движок добавляет к готовым контурам линейного плана и что пишет об этом в диагностику.
_PARTS: Final = frozenset({"zone", "unresolved_zone", "beam"})
_FAILED: Final = "zone_beams_failed"
_PARTS_LOG: Final = ("thickness", "plates", "beams", _FAILED)

type Record = dict[str, Any]


def hatch_pen(record: Record, pages: Mapping[int, Record]) -> float | None:
    """Перо штриховки листа; лист без своей штриховки берёт перо листов того же стиля."""
    own = record["diagnostics"]
    if own.get("hatch_signature_matched_hint"):
        return float(own["hatch_selected"]["pen"])
    peers = [pages[n]["diagnostics"] for n in own.get("style_pages") or [] if n in pages]
    pens = Counter(
        float(d["hatch_selected"]["pen"]) for d in peers if d.get("hatch_signature_matched_hint")
    )
    return pens.most_common(1)[0][0] if pens else None


def read_ink(page: pymupdf.Page, params: Params, record: Record, sheet: Sheet, pen: float) -> Ink:
    """Линии листа в сетке. Отношения перьев к штриховке — те же, что у контура движка."""
    from cad_monolith import line_plans, page_cache
    from cad_monolith.context import Ctx
    from shapely.affinity import affine_transform
    from shapely.geometry import LineString

    from monolith_edge_support import Ink

    win = tuple(record["diagnostics"]["window_pt"])
    ctx = Ctx(page, params, page_cache.drawings(page), win, record["scale"]["mm_per_pt"], None)
    thick, medium = [], []
    for a, b, width in line_plans.strokes_of(ctx, underlay=False):
        if 3 <= width / pen <= 6:
            thick.append(affine_transform(LineString([a, b]), sheet.place))
        elif 1.9 <= width / pen < 3:
            medium.append(affine_transform(LineString([a, b]), sheet.place))
    return Ink(tuple(thick), tuple(medium))


def _solid(element: Record) -> El:
    from cad_monolith.elements import El
    from shapely import union_all
    from shapely.geometry import Polygon

    rings = [Polygon(r[0], r[1:]).buffer(0) for r in element["polygons_pt"]]
    return El(element["id"], element["class"], union_all(rings), {})


def accept(
    page: pymupdf.Page,
    params: Params,
    record: Record,
    shapes: Sequence[Polygon],
    ground: Record,
    rest: Record | None = None,
    pen: float | None = None,
) -> str | None:
    """Построить плиту по подтверждённому краю тем же способом, что и движок, с вырезами.

    Контуров несколько, когда плита соседнего тома делит спорную на части. `rest` — спорный край
    тех частей, которые не подтверждены. `pen` — перо штриховки листа: по нему движок читает
    толщину, участки и балки уже готовой плиты.

    Возвращает причину отказа; лист при этом не меняется.
    """
    from cad_monolith import line_plans, page_cache, zone_beams
    from cad_monolith.context import Ctx
    from shapely import union_all
    from shapely.geometry import Polygon

    from monolith_sheet_places import DISPUTED, SUPPORTED

    if sum(e["details"].get("reason") == DISPUTED for e in record["elements"]) > 1:
        return "several_edges"
    # У листа с несколькими видами общего масштаба нет: строить плиту здесь не по чему.
    if not record.get("scale"):
        return "view_sheet"
    k = float(record["scale"]["mm_per_pt"])
    win = tuple(record["diagnostics"]["window_pt"])
    ctx = Ctx(page, params, page_cache.drawings(page), win, k, None)
    walls = union_all(
        [
            Polygon(r[0], r[1:]).buffer(0)
            for e in record["elements"]
            if e["class"] == "vertical"
            for r in e["polygons_pt"]
        ]
    )
    built: list[El] = []
    for number, shape in enumerate(shapes, 1):
        plate = line_plans._plate(ctx, shape, walls, k, number)
        if not any(el.cls == "slab" for el in plate):
            return "slab_holes_conflict"
        built += plate
    whole = union_all(shapes)
    kept = [e for e in record["elements"] if e["details"].get("reason") not in _EDGE_REASONS]
    if rest is not None:
        kept.append(rest)
    names = {e["id"] for e in kept}
    if any(el.id in names for el in built):
        return "ambiguous_element"
    outside: list[Record] = []
    for element in kept:
        if element["class"] == "vertical":
            solid = union_all([Polygon(r[0], r[1:]).buffer(0) for r in element["polygons_pt"]])
            if solid.difference(whole).area > 0.05 * solid.area:
                outside.append(element)
    for el in built:
        if el.cls == "slab":
            el.details.update(perimeter=SUPPORTED, edge_support=ground)
    built_rows = [el.out(None, None) for el in built]
    log: Record = {}
    if pen is not None and not line_plans.roof_floor_conflict(page_cache.text(page)):
        # До приёма плиты на листе не было, и движок искал её толщину в пустом контуре.
        base = [e for e in [*kept, *built_rows] if e["class"] not in _PARTS]
        parts = zone_beams.extract(ctx, [_solid(e) for e in base], pen, k)
        log = {name: ctx.log[name] for name in _PARTS_LOG if name in ctx.log}
        if _FAILED not in log:
            kept = [e for e in kept if e["class"] not in _PARTS]
            built_rows += [el.out(None, None) for el in parts]
    elements = [*kept, *built_rows]
    totals: dict[str, dict[str, float]] = {}
    for element in elements:
        row = totals.setdefault(element["class"], {"n": 0, "area_pt2": 0.0})
        row["n"] += 1
        row["area_pt2"] = round(row["area_pt2"] + element["area_pt2"], 2)
    # Лист меняется только целиком: до этой строки сбой оставляет его прежним.
    for element in outside:
        element["details"]["outside"] = True
    record["elements"] = elements
    record["totals"] = dict(sorted(totals.items()))
    record["diagnostics"].update(log, line_warning="supported_perimeter")
    return None


def review(
    pdf: pymupdf.Document,
    params: Params,
    pages: Mapping[int, Record],
    *,
    accepted: bool = False,
    sheets: Sequence[Sheet] | None = None,
    volume: str = "",
) -> list[Record]:
    """Опора спорных краёв и догадки для листов без плиты. Возвращает строки отчёта."""
    from cad_monolith import line_plans
    from shapely.errors import ShapelyError

    from monolith_edge_support import as_details, check, propose
    from monolith_sheet_places import load_volume, to_page

    # Основание — справка: из-за неё том не должен остаться без масок.
    broken = (ArithmeticError, LookupError, RuntimeError, ValueError, ShapelyError)
    lost: Record = {"volume": volume, "accepted": False, "failed": ["review_error"]}
    try:
        known = list(sheets) if sheets is not None else load_volume(volume, list(pages.values()))
    except broken:
        return [{**lost, "page": None}]
    rows: list[Record] = []
    ready: list[tuple[int, Polygon, Record, Record]] = []

    def add(sheet: Sheet, source: str, shape: Polygon, result: Check) -> Record:
        details = as_details(result, sheet.place)
        row = {
            "volume": sheet.volume,
            "page": sheet.page,
            "source": source,
            "area_m2": round(shape.area / 1e6, 1),
            "accepted": False,
            **details,
        }
        rows.append(row)
        if result.confirmed:
            ready.append((sheet.page, to_page(shape, sheet.place), row, details))
        return details

    def inspect(sheet: Sheet, record: Record) -> None:
        line_plan = line_plans.is_line_plan(pdf[sheet.page - 1])
        if not sheet.disputed and (sheet.plates or not line_plan):
            return
        pen = hatch_pen(record, pages) if line_plan else None
        ink = read_ink(pdf[sheet.page - 1], params, record, sheet, pen) if pen else None
        for name, shape in sheet.disputed:
            details = add(sheet, name, shape, check(shape, sheet, known, ink))
            for element in record["elements"]:
                if element["id"] == name:
                    element["details"]["edge_support"] = details
        if not sheet.disputed:
            for name, shape, result in propose(sheet, known, ink)[:1]:
                guess = add(sheet, name, shape, result)
                record["diagnostics"]["edge_guess"] = {"source": name, **guess}

    for sheet in known:
        if sheet.volume != volume or sheet.page not in pages:
            continue
        try:
            inspect(sheet, pages[sheet.page])
        except broken:
            rows.append({**lost, "page": sheet.page})
    if accepted:
        for number, shape, row, details in ready:
            ground = {"source": row["source"], **details}
            try:
                record = pages[number]
                pen = hatch_pen(record, pages)
                problem = accept(pdf[number - 1], params, record, [shape], ground, pen=pen)
            except broken:
                problem = "review_error"
            row["accepted"] = problem is None
            if problem:
                row["failed"] = [*row["failed"], problem]
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    for name in ("generators", "params", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument(
        "--volume",
        nargs=3,
        action="append",
        required=True,
        metavar=("NAME", "PDF", "MASKS"),
    )
    parser.add_argument("--site", type=Path, help="Сетка и отметки листов по томам")
    parser.add_argument("--accept-supported-edges", action="store_true")
    parser.add_argument(
        "--neighbour-masks",
        type=Path,
        action="append",
        default=[],
        help="monolith_pages.json соседнего тома",
    )
    parser.add_argument("--masks-out", type=Path, help="Каталог для масок с принятыми краями")
    args = parser.parse_args()
    sys.path[:0] = [
        str(Path(__file__).resolve().parent),
        str(args.generators / "cad_monolith"),
    ]
    import pymupdf
    from cad_monolith.params import load_params

    from monolith_sheet_places import load_volume

    if args.accept_supported_edges and args.masks_out is None:
        parser.error("--accept-supported-edges requires --masks-out")
    params = load_params(args.params)
    site = json.loads(args.site.read_bytes()) if args.site else {}
    documents = {name: json.loads(Path(masks).read_bytes()) for name, _, masks in args.volume}
    sheets: list[Sheet] = []
    for name, document in documents.items():
        extra = site.get(name, {})
        grid = {a: (x, y, c) for a, (x, y, c) in extra["grid"].items()} if extra else None
        sheets += load_volume(name, document["pages"], grid, extra.get("levels_mm"))
    rows: list[Record] = []
    for name, source, _ in args.volume:
        pages = {p["page"]: p for p in documents[name]["pages"]}
        with pymupdf.open(source) as pdf:
            rows += review(
                pdf,
                params,
                pages,
                accepted=args.accept_supported_edges,
                sheets=sheets,
                volume=name,
            )
            if args.neighbour_masks:
                from monolith_edge_neighbours import confirm, read_neighbours

                rows += confirm(
                    pdf,
                    params,
                    pages,
                    read_neighbours(args.neighbour_masks),
                    accepted=args.accept_supported_edges,
                    pdf_sha256=documents[name].get("source", {}).get("pdf_sha256"),
                    volume=name,
                )
        if args.masks_out:
            args.masks_out.mkdir(parents=True, exist_ok=True)
            text = json.dumps(documents[name], ensure_ascii=False, allow_nan=False)
            (args.masks_out / f"{name}.json").write_text(text, encoding="utf-8")
    report = {"schema": SCHEMA, "rows": rows}
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=1), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
