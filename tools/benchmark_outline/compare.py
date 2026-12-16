"""Сравнение предсказанного walls.json с эталоном того же формата.

Длины — по классам и номиналам (ошибка абсолютная и относительная к эталону), IoU площади
по классу на сетке `grid_mm` (по умолчанию 20 мм, координаты walls.json — мм), двери —
полнота и точность при оптимальном сопоставлении центров «один к одному»
(допуск `door_tol_mm`, по умолчанию 300 мм).

Отдельно — сравнение с растровым эталоном по типам легенды (`compare_by_type`): IoU, полнота
и точность по площади и «метры» (площадь / номинальная толщина типа). Сетка — шаг эталона.
Тип pred определяется по классу (kind), номиналу и коду материала (material_hint.value). Когда
типов эталона с тем же классом и номиналом несколько (три типа 80 мм), а код их не
разделяет, pred относится к группе и показывается отдельной строкой «тип не различён»:
тип не угадывается. Зоны исключения (pt) вычитаются и из pred, и из эталона.

Двери эталона сопоставляются отдельно (compare_doors.py) и входят в результат `compare_by_type`.
"""

import math

from .compare_doors import DEFAULT_DOOR_TOL_MM, _pred_doors, compare_doors
from .door_assignment import compatible, measure
from .jsonx import JsonObject, num, obj, text
from .models import (
    Comparison,
    DoorMatch,
    IouResult,
    RasterComparison,
    Stat,
    TypeCompare,
    ValueDiff,
    WallsMetrics,
)
from .raster import (
    Ring,
    Rows,
    cells,
    intersection_cells,
    parse_polygon,
    rasterize,
    rect_rows,
    subtract_rows,
    union_rows,
)
from .refraster import RefRaster, RefType, pt_to_mm
from .wall_connectivity import connectivity
from .walls_metrics import CLASS_ORDER, NONE_NOMINAL, check_units, compute_metrics, iter_items

DEFAULT_GRID_MM = 20.0
_ZERO = Stat(0, 0.0, 0.0)


def value_diff(pred: float, ref: float) -> ValueDiff:
    abs_err = abs(pred - ref)
    rel_err = (0.0 if abs_err == 0 else None) if ref == 0 else abs_err / abs(ref)
    return ValueDiff(
        pred=round(pred, 3),
        ref=round(ref, 3),
        delta=round(pred - ref, 3),
        abs_err=round(abs_err, 3),
        rel_err=None if rel_err is None else round(rel_err, 5),
    )


def _union_order(a: list[str], b: list[str]) -> list[str]:
    keys = set(a) | set(b)
    return [c for c in CLASS_ORDER if c in keys] + sorted(keys - set(CLASS_ORDER))


def _nominal_order(key: str) -> tuple[int, float]:
    return (1, 0.0) if key == NONE_NOMINAL else (0, float(key))


def door_centers(walls: JsonObject) -> list[tuple[float, float]]:
    return [door.block for door in _pred_doors(walls) if all(map(math.isfinite, door.block))]


def match_doors(pred: JsonObject, ref: JsonObject, tolerance_mm: float) -> DoorMatch:
    predicted, reference = _pred_doors(pred), _pred_doors(ref)
    edges = {
        (i, j): dist
        for i, r in enumerate(reference)
        for j, p in enumerate(predicted)
        if compatible(p.host_id, p.direction, p.width, r.host_id, r.direction, r.width)
        if (
            dist := math.dist(
                p.opening if p.opening and r.opening else p.block,
                r.opening if p.opening and r.opening else r.block,
            )
        )
        <= max(300.0, tolerance_mm)
    }
    return measure(edges, len(reference), len(predicted), tolerance_mm)[0]


def _iou_for_class(pred: JsonObject, ref: JsonObject, cls: str, step_mm: float) -> IouResult:
    sides = []
    for walls in (pred, ref):
        polygons = [parse_polygon(item) for c, _, item in iter_items(walls) if c == cls]
        sides.append(rasterize([p for p in polygons if p], step_mm))
    pred_rows, ref_rows = sides
    inter = intersection_cells(pred_rows, ref_rows)
    n_pred, n_ref = cells(pred_rows), cells(ref_rows)
    union = n_pred + n_ref - inter
    cell_m2 = (step_mm / 1000) ** 2
    return IouResult(
        iou=round(inter / union, 5) if union else None,
        pred_area_m2=round(n_pred * cell_m2, 3),
        ref_area_m2=round(n_ref * cell_m2, 3),
        inter_area_m2=round(inter * cell_m2, 3),
        union_area_m2=round(union * cell_m2, 3),
        connectivity=connectivity(ref_rows, pred_rows),
    )


def compare_metrics(
    pred: WallsMetrics, ref: WallsMetrics
) -> tuple[dict[str, ValueDiff], dict[str, dict[str, ValueDiff]], ValueDiff, ValueDiff | None]:
    by_class = {
        c: value_diff(pred.classes.get(c, _ZERO).length_m, ref.classes.get(c, _ZERO).length_m)
        for c in _union_order(list(pred.classes), list(ref.classes))
    }
    by_nominal: dict[str, dict[str, ValueDiff]] = {}
    for c in by_class:
        p_nom, r_nom = pred.nominals.get(c, {}), ref.nominals.get(c, {})
        keys = sorted(set(p_nom) | set(r_nom), key=_nominal_order)
        by_nominal[c] = {
            k: value_diff(p_nom.get(k, _ZERO).length_m, r_nom.get(k, _ZERO).length_m) for k in keys
        }
    no_nominal = value_diff(pred.masonry_no_nominal.length_m, ref.masonry_no_nominal.length_m)
    slab = (
        value_diff(pred.slab_area_m2, ref.slab_area_m2)
        if pred.slab_area_m2 is not None and ref.slab_area_m2 is not None
        else None
    )
    return by_class, by_nominal, no_nominal, slab


def compare_walls(
    pred: JsonObject,
    ref: JsonObject,
    grid_mm: float = DEFAULT_GRID_MM,
    door_tol_mm: float = DEFAULT_DOOR_TOL_MM,
) -> Comparison:
    check_units(pred)
    check_units(ref)
    by_class, by_nominal, no_nominal, slab = compare_metrics(
        compute_metrics(pred), compute_metrics(ref)
    )
    classes = list(by_class)
    return Comparison(
        grid_mm=grid_mm,
        lengths_by_class=by_class,
        lengths_by_nominal=by_nominal,
        masonry_no_nominal=no_nominal,
        iou_by_class={c: _iou_for_class(pred, ref, c, grid_mm) for c in classes},
        doors=match_doors(pred, ref, door_tol_mm),
        slab_area_m2=slab,
    )


type _Bucket = tuple[str, str]  # (type | undistinguished | outside, ключ типа / группы / класс)

_CLASS_LABEL = {"masonry": "кладка", "monolith": "монолит"}


def _group_key(t: RefType) -> str:
    return f"masonry_{t.nominal_mm:g}" if t.cls == "masonry" else t.cls


def _classify(item: JsonObject, cls: str, types: tuple[RefType, ...]) -> _Bucket:
    nominal = num(item.get("thickness_nominal_mm"))
    candidates = [
        t
        for t in types
        if t.cls == cls and (cls == "monolith" or (nominal is not None and t.nominal_mm == nominal))
    ]
    if not candidates:
        return "outside", cls
    if len(candidates) == 1:
        return "type", candidates[0].key
    code = text(obj(item.get("material_hint")).get("value"))
    by_code = [t for t in candidates if code is not None and code in t.material_codes]
    if len(by_code) == 1:
        return "type", by_code[0].key
    return "undistinguished", _group_key(candidates[0])


def _pred_rows(pred: JsonObject, types: tuple[RefType, ...], step_mm: float) -> dict[_Bucket, Rows]:
    polygons: dict[_Bucket, list[list[Ring]]] = {}
    for cls, _, item in iter_items(pred):
        if cls not in _CLASS_LABEL:
            continue
        rings = parse_polygon(item)
        if rings:
            polygons.setdefault(_classify(item, cls, types), []).append(rings)
    return {bucket: rasterize(rings, step_mm) for bucket, rings in sorted(polygons.items())}


def _round(value: float | None, digits: int = 5) -> float | None:
    return None if value is None else round(value, digits)


def _ratio(a: int, b: int) -> float | None:
    return _round(a / b) if b else None


def _metres(cell_count: int, cell_m2: float, nominal_mm: float | None) -> float | None:
    if nominal_mm is None:
        return None
    return round(cell_count * cell_m2 / (nominal_mm / 1000), 3)


def _score_row(
    *,
    key: str,
    label: str,
    kind: str,
    nominal_mm: float | None,
    pred: Rows,
    ref: Rows,
    scope: Rows,
    distinguished: bool,
    cell_m2: float,
) -> TypeCompare:
    """Метрики пары масок; `scope` — pred, по которому считается покрытие эталона."""
    n_ref = cells(ref)
    coverage = _ratio(intersection_cells(ref, scope), n_ref)
    ref_area, ref_m = round(n_ref * cell_m2, 3), _metres(n_ref, cell_m2, nominal_mm)
    if not distinguished:
        return TypeCompare(
            key,
            label,
            kind,
            nominal_mm,
            False,
            ref_area_m2=ref_area,
            coverage=coverage,
            ref_m=ref_m,
        )
    n_pred = cells(pred)
    inter = intersection_cells(pred, ref)
    union = n_pred + n_ref - inter
    return TypeCompare(
        key,
        label,
        kind,
        nominal_mm,
        True,
        pred_area_m2=round(n_pred * cell_m2, 3),
        ref_area_m2=ref_area,
        inter_area_m2=round(inter * cell_m2, 3),
        union_area_m2=round(union * cell_m2, 3),
        iou=_ratio(inter, union),
        precision=_ratio(inter, n_pred),
        recall=_ratio(inter, n_ref),
        coverage=coverage,
        pred_m=_metres(n_pred, cell_m2, nominal_mm),
        ref_m=ref_m,
    )


def _legend_note(pred: JsonObject, gkey: str, nominal: float, labels: list[str]) -> str:
    legend = obj(obj(obj(pred.get("legend")).get("masonry")).get(f"{nominal:g}"))
    code = text(legend.get("code")) or "—"
    return (
        f"тип не различён: легенда walls.json хранится словарём по толщине ({nominal:g} мм ->"
        f" один код {code}), а в эталоне {len(labels)} типа ({', '.join(labels)});"
        f" pred засчитан в группу {gkey}"
    )


def compare_by_type(
    pred: JsonObject,
    ref: RefRaster,
    ignore_regions_pt: list[list[float]] | None = None,
    door_tol_mm: float = DEFAULT_DOOR_TOL_MM,
) -> RasterComparison:
    """Сравнение walls.json с растровым эталоном по типам легенды (сетка — шаг эталона)."""
    check_units(pred)
    step = ref.step_mm
    cell_m2 = (step / 1000) ** 2
    regions = ignore_regions_pt or []
    ignore: Rows = {}
    regions_mm: list[tuple[float, float, float, float]] = []
    for x0, y0, x1, y1 in regions:
        ax, ay = pt_to_mm(ref, x0, y0)
        bx, by = pt_to_mm(ref, x1, y1)
        regions_mm.append((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))
        ignore = union_rows(ignore, rect_rows(ax, ay, bx, by, step))

    def clip(rows: Rows) -> Rows:
        return subtract_rows(rows, ignore) if ignore else rows

    ref_rows = {t.key: clip(t.rows) for t in ref.types}
    pred_rows = {b: clip(r) for b, r in _pred_rows(pred, ref.types, step).items()}
    groups: dict[str, list[RefType]] = {}
    for t in ref.types:
        groups.setdefault(_group_key(t), []).append(t)

    def undistinguished(gkey: str) -> Rows:
        return pred_rows.get(("undistinguished", gkey), {})

    def group_pred(gkey: str) -> Rows:
        parts = [pred_rows.get(("type", t.key), {}) for t in groups[gkey]]
        return union_rows(*parts, undistinguished(gkey))

    rows: list[TypeCompare] = []
    for t in ref.types:
        gkey = _group_key(t)
        solo = len(groups[gkey]) == 1 or cells(undistinguished(gkey)) == 0
        own = pred_rows.get(("type", t.key), {})
        rows.append(
            _score_row(
                key=t.key,
                label=t.label,
                kind="type",
                nominal_mm=t.nominal_mm,
                pred=own,
                ref=ref_rows[t.key],
                scope=own if solo else group_pred(gkey),
                distinguished=solo,
                cell_m2=cell_m2,
            )
        )
    notes: list[str] = []
    for gkey, members in groups.items():
        if len(members) < 2:
            continue
        merged = group_pred(gkey)
        nominal = members[0].nominal_mm
        label = (
            f"вся кладка {nominal:g} мм (сумма типов)"
            if members[0].cls == "masonry"
            else f"вся группа {gkey} (сумма типов)"
        )
        rows.append(
            _score_row(
                key=gkey,
                label=label,
                kind="group",
                nominal_mm=nominal,
                pred=merged,
                ref=union_rows(*(ref_rows[m.key] for m in members)),
                scope=merged,
                distinguished=True,
                cell_m2=cell_m2,
            )
        )
        und = undistinguished(gkey)
        if cells(und):
            rows.append(
                TypeCompare(
                    f"undistinguished_{gkey}",
                    f"{label.split(' (')[0]}, тип не различён",
                    "undistinguished",
                    nominal,
                    False,
                    pred_area_m2=round(cells(und) * cell_m2, 3),
                    pred_m=_metres(cells(und), cell_m2, nominal),
                )
            )
            if members[0].cls == "masonry":
                notes.append(_legend_note(pred, gkey, nominal, [m.label for m in members]))
    outside = union_rows(*(r for (bucket, _), r in pred_rows.items() if bucket == "outside"))
    if cells(outside):
        rows.append(
            TypeCompare(
                "outside_legend",
                "pred вне типов легенды (кладка без номинала или иной толщины)",
                "outside",
                None,
                False,
                pred_area_m2=round(cells(outside) * cell_m2, 3),
            )
        )
    return RasterComparison(
        grid_mm=step,
        ref_file=ref.source_file,
        ref_sha256=ref.source_sha256,
        ignore_regions_pt=[list(r) for r in regions],
        ignored_area_m2=round(cells(ignore) * cell_m2, 3),
        rows=rows,
        notes=notes,
        connectivity=connectivity(union_rows(*ref_rows.values()), union_rows(*pred_rows.values())),
        doors=compare_doors(pred, ref, regions_mm, door_tol_mm),
    )
