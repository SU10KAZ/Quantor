"""Допуск повторного распознавания листа КР к пробной сборке.

Сравниваются две записи pages[] (MonolithPageFile) одного листа. Разрешение значит только,
что кандидата можно пробовать собрать: выпуск, приёмку и объёмы модуль не решает.
Варианты не складываются, результат — один из них целиком. Сомнение — отказ.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from shapely import Polygon, STRtree, union_all
from shapely.errors import ShapelyError
from shapely.geometry.base import BaseGeometry

_PLATES = frozenset({"slab", "foundation"})
_UPRIGHTS = frozenset({"vertical", "wall", "column", "pillar", "core_candidate"})
_ZONES = frozenset({"zone", "unresolved_zone"})
_FAMILY = {
    **dict.fromkeys(_PLATES, "plate"),
    **dict.fromkeys(_UPRIGHTS, "upright"),
    **dict.fromkeys(_ZONES, "zone"),
    "slab_hole": "hole",
    "beam": "beam",
    "capital": "capital",
    "stairs": "stairs",
}
# Пометки на проверку и подписи: конструкцию они не доказывают.
_NOTES = frozenset(
    {"review", "perimeter_review", "shaft_review", "depth_label", "frame"}
)
# Уточнение класса — не потеря. Обратная замена — потеря.
_REFINED = {"vertical": _UPRIGHTS, "unresolved_zone": _ZONES}
# Край плиты на проверке: рядом с ним плита не считается полной.
_OPEN_EDGE = frozenset({"slab_unconfirmed", "slab_edge_gap"})

_SOURCES = frozenset({"dimension_chains", "axis_grid"})
_CHECKED = "dimension_checks_passed"
_K_RANGE = (1.0, 500.0)  # Границы и допуск — из monolith_axis_scale.
_K_AGREE = 0.005
# Округление координат маски, пункты PDF. Более широкий остаток — настоящая разница.
_DRIFT_PT = 0.05
_LIMIT = 1e7
# Рамки соседних видов заходят друг на друга на поле, как в split_overlaps.
_STRIP = 0.12


class Refusal(Exception):
    def __init__(self, code: str, **evidence: object) -> None:
        super().__init__(code)
        self.code = code
        self.evidence = evidence


@dataclass(frozen=True)
class Mask:
    id: str
    cls: str
    roi: str
    shape: BaseGeometry
    outside: bool


@dataclass(frozen=True)
class Sheet:
    masks: list[Mask]
    open_edges: list[Mask]
    scales: dict[str, float]
    bounds: dict[str, tuple[float, ...]]
    unproven: int

    def family(self, name: str) -> list[Mask]:
        return [m for m in self.masks if _FAMILY[m.cls] == name]


def _map(value: object, code: str, **where: object) -> Mapping[str, object]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise Refusal(code, **where)
    return value


def _number(value: object) -> float | None:
    # Сравнение отсекает также nan и inf; bool — не число.
    if (type(value) is int or type(value) is float) and -_LIMIT < value < _LIMIT:
        return float(value)
    return None


def _numbers(value: object, size: int) -> tuple[float, ...] | None:
    if not isinstance(value, list | tuple) or len(value) != size:
        return None
    found = [n for v in value if (n := _number(v)) is not None]
    return tuple(found) if len(found) == size else None


def _agree(a: float, b: float) -> bool:
    return max(a, b) <= min(a, b) * (1 + _K_AGREE)


def _ratio(raw: object, side: str, view: str) -> float | None:
    """Коэффициент проверенной шкалы. None — не подтверждена, спорная запись — отказ."""
    scale = _map(raw, "bad_scale", side=side, view=view)
    confirmed = (
        scale["confirmed"]
        if "confirmed" in scale
        else scale.get("status") == "confirmed"
    )
    if type(confirmed) is not bool:
        raise Refusal("bad_scale", side=side, view=view)
    if not confirmed:
        return None
    k = _number(scale.get("mm_per_pt"))
    if (
        k is None
        or not _K_RANGE[0] <= k <= _K_RANGE[1]
        or scale.get("source") not in tuple(_SOURCES)
        or scale.get("engine_status") != _CHECKED
    ):
        raise Refusal("scale_ambiguous", side=side, view=view)
    return k


def _bounds(diag: Mapping[str, object], side: str) -> dict[str, tuple[float, ...]]:
    raw = diag.get("region_candidates") or []
    if not isinstance(raw, list):
        raise Refusal("bad_views", side=side)
    result: dict[str, tuple[float, ...]] = {}
    for row in raw:
        view = _map(row, "bad_views", side=side)
        roi, box = view.get("roi"), _numbers(view.get("bounds_norm"), 4)
        if (
            type(roi) is not int
            or str(roi) in result
            or box is None
            or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1)
        ):
            raise Refusal("bad_views", side=side)
        result[str(roi)] = box
    return result


def _scales(
    page: Mapping[str, object],
    diag: Mapping[str, object],
    bounds: dict[str, tuple[float, ...]],
    side: str,
) -> dict[str, float]:
    """Проверенные виды. Ключ «» — весь лист без деления на виды."""
    rows = _map(diag.get("view_scales"), "bad_scale", side=side)
    if not rows:
        k = _ratio(page.get("scale"), side, "")
        if k is None or (len(bounds) > 1 and side == "after"):
            return {}
        return {next(iter(bounds)) if len(bounds) == 1 else "": k}
    skipped = _map(diag.get("view_skipped"), "bad_views", side=side)
    grids: dict[str, list[float | None]] = {}
    for key, raw in rows.items():
        # «вид» или «вид.корпус»: у вида нескольких корпусов проверены должны быть все сетки.
        roi = str(key).partition(".")[0]
        grids.setdefault(roi, []).append(_ratio(raw, side, str(key)))
    result: dict[str, float] = {}
    for roi, values in grids.items():
        known = [k for k in values if k is not None]
        if len(known) != len(values) or roi in skipped:
            continue
        if not _agree(min(known), max(known)):
            raise Refusal("scale_ambiguous", side=side, view=roi)
        result[roi] = known[0]
    return result


def _shape(raw: object, side: str, name: str) -> BaseGeometry:
    def bad() -> Refusal:
        return Refusal("bad_geometry", side=side, element=name)

    if not isinstance(raw, list) or not raw:
        raise bad()
    parts = []
    for part in raw:
        if not isinstance(part, list) or not part:
            raise bad()
        rings = []
        for ring in part:
            if not isinstance(ring, list) or len(ring) < 4:
                raise bad()
            points = [p for pt in ring if (p := _numbers(pt, 2)) is not None]
            if len(points) != len(ring) or points[0] != points[-1]:
                raise bad()
            rings.append(points)
        polygon = Polygon(rings[0], rings[1:])
        if not polygon.is_valid or polygon.area <= 0:
            raise bad()
        parts.append(polygon)
    shape = union_all(parts)
    if not shape.is_valid or sum(p.area for p in parts) - shape.area > 0.001:
        raise bad()
    return shape


def _view(
    details: Mapping[str, object],
    page: object,
    scales: dict[str, float],
    bounds: dict[str, tuple[float, ...]],
) -> str | None:
    """Вид элемента. None — видов несколько, а свой не назван."""
    if "" in scales:
        return ""
    roi = details.get("roi")
    if type(roi) is int:
        return str(roi)
    if roi is None and isinstance(name := details.get("view"), str) and name:
        head, _, tail = name.partition(".")
        return (tail if tail and head == str(page) else name).partition(".")[0]
    views = scales.keys() | bounds.keys()
    return next(iter(views)) if roi is None and len(views) == 1 else None


def _read(page: Mapping[str, object], side: str) -> Sheet:
    diag = _map(page.get("diagnostics"), "bad_page", side=side)
    elements = page.get("elements")
    if not isinstance(elements, list):
        raise Refusal("bad_page", side=side)
    # У листа без плана или масштаба прежние контуры ничего не доказывают.
    if page["status"] != "ok":
        return Sheet([], [], {}, {}, len(elements))
    bounds = _bounds(diag, side)
    scales = _scales(page, diag, bounds, side)
    classes = _map(diag.get("vertical_classes"), "bad_page", side=side)
    masks: list[Mask] = []
    edges: list[Mask] = []
    seen: set[str] = set()
    unproven = 0
    for raw in elements:
        element = _map(raw, "bad_element", side=side)
        name, cls = element.get("id"), element.get("class")
        if not isinstance(name, str) or not name or not isinstance(cls, str):
            raise Refusal("bad_element", side=side)
        if name in seen:
            raise Refusal("duplicate_id", side=side, element=name)
        seen.add(name)
        details = _map(element.get("details"), "bad_element", side=side, element=name)
        kind = _map(classes.get(name), "bad_page", side=side).get("kind")
        edge = cls == "review" and details.get("reason") in tuple(_OPEN_EDGE)
        if not edge and (cls in _NOTES or kind == "perimeter_review"):
            continue
        # Без единой проверенной шкалы вид прежней маски уже не важен.
        roi = _view(details, page["page"], scales, bounds) if scales else ""
        if roi is None:
            raise Refusal("view_ambiguous", side=side, element=name)
        if roi not in scales:
            if side == "after" and not edge:
                raise Refusal("scale_unverified", side=side, element=name)
            unproven += 1
            continue
        if not edge and cls not in _FAMILY:
            raise Refusal("unknown_class", side=side, element=name, kind=cls)
        shape = _shape(element.get("polygons_pt"), side, name)
        mask = Mask(name, cls, roi, shape, details.get("outside_grid") is True)
        (edges if edge else masks).append(mask)
    return Sheet(masks, edges, scales, bounds, unproven)


def _union(masks: Iterable[Mask]) -> BaseGeometry:
    return union_all([m.shape for m in masks])


def _solid(shape: BaseGeometry) -> BaseGeometry:
    """Без полосок уже округления координат."""
    half = _DRIFT_PT / 2
    core = shape.buffer(-half, join_style="mitre")
    return core.buffer(half, join_style="mitre")


def _overlap(a: BaseGeometry, b: BaseGeometry) -> bool:
    return a.intersects(b) and not _solid(a.intersection(b)).is_empty


def _polygons(shape: BaseGeometry) -> list[Polygon]:
    parts = getattr(shape, "geoms", [shape])
    return [p for p in parts if isinstance(p, Polygon) and not p.is_empty]


def _voids(sheet: Sheet) -> BaseGeometry:
    """Проёмы: свои маски и внутренние кольца плит, кроме мест под вертикалями."""
    plates = _union(sheet.family("plate"))
    rings = union_all([Polygon(r) for p in _polygons(plates) for r in p.interiors])
    inner = rings.difference(union_all([plates, _union(sheet.family("upright"))]))
    return union_all([_solid(inner), _union(sheet.family("hole"))])


def _check_conflicts(sheet: Sheet) -> None:
    """Одно место в двух масках одного вида конструкций удвоит объём."""
    masks = sheet.masks
    shapes = [m.shape for m in masks]
    left, right = STRtree(shapes).query(shapes, predicate="intersects")
    for i, j in zip(left.tolist(), right.tolist(), strict=True):
        if i >= j:
            continue
        a, b = masks[i], masks[j]
        pair = {_FAMILY[a.cls], _FAMILY[b.cls]}
        same = len(pair) == 1 and (
            a.roi != b.roi or pair <= {"plate", "upright", "hole"}
        )
        filled = "hole" in pair and bool(pair & {"plate", "upright"})
        if (same or filled) and _overlap(a.shape, b.shape):
            code = "duplicate_masks" if same else "opening_conflict"
            raise Refusal(code, elements=[a.id, b.id], views=[a.roi, b.roi])


def _check_scales(before: Sheet, after: Sheet) -> None:
    for old, k in before.scales.items():
        was = _union(m for m in before.masks if m.roi == old)
        for new, value in after.scales.items():
            now = _union(m for m in after.masks if m.roi == new)
            if not _agree(k, value) and _overlap(was, now):
                raise Refusal("scale_changed", views=[old, new], mm_per_pt=[k, value])


def _losses(before: Sheet, after: Sheet) -> list[dict[str, object]]:
    """Прежние места, которых у кандидата нет в том же классе."""
    grown: dict[tuple[str, bool], BaseGeometry] = {}
    lost: list[dict[str, object]] = []
    for m in before.masks:
        if m.cls == "slab_hole":
            continue
        key = m.cls, m.outside
        if key not in grown:
            allowed = _REFINED.get(m.cls, frozenset({m.cls}))
            # Вертикаль вне сетки в сборку не идёт и обычную не заменяет.
            have = _union(
                a
                for a in after.masks
                if a.cls in allowed and (m.outside or not a.outside)
            )
            grown[key] = have.buffer(_DRIFT_PT, join_style="mitre")
        rest = m.shape.difference(grown[key]).area
        if rest > 1e-9:
            lost.append({"element": m.id, "class": m.cls, "pt2": round(rest, 3)})
    return lost


def _open_views(sheet: Sheet) -> set[str]:
    """Виды, где вертикаль стоит отдельно от всех плит: перекрытие найдено не целиком."""
    result = set()
    for roi in sheet.scales:
        plates = _union(m for m in sheet.family("plate") if m.roi == roi)
        cover = union_all([Polygon(p.exterior) for p in _polygons(plates)])
        if not cover.is_empty and any(
            m.shape.distance(cover) > _DRIFT_PT
            for m in sheet.family("upright")
            if m.roi == roi and not m.outside
        ):
            result.add(roi)
    return result


def _unconfirmed(page: Mapping[str, object]) -> set[str]:
    """Плиты, край которых движок сам не подтвердил."""
    diag = _map(page.get("diagnostics"), "bad_page", side="after")
    plans = _map(diag.get("plan_views"), "bad_page", side="after")
    views = plans.get("views") or []
    if not isinstance(views, list):
        raise Refusal("bad_page", side="after")
    result = set()
    for view in views:
        plates = _map(view, "bad_page", side="after").get("plates")
        for name, raw in _map(plates, "bad_page", side="after").items():
            if _map(raw, "bad_page", side="after").get("confirmed", True) is not True:
                result.add(name)
    return result


def _new_plates(
    before: Sheet, after: Sheet, unconfirmed: set[str]
) -> tuple[list[str], list[str]]:
    """Новые полные плиты и новые, полнота которых не доказана. Рост прежней — не новая."""
    old = _union(before.family("plate"))
    held_views = _open_views(after)
    new, held = [], []
    for m in after.family("plate"):
        if _overlap(m.shape, old):
            continue
        partial = (
            m.id in unconfirmed
            or m.roi in held_views
            or any(
                e.roi == m.roi and e.shape.distance(m.shape) <= _DRIFT_PT
                for e in after.open_edges
            )
        )
        (held if partial else new).append(m.id)
    return new, held


def _new_views(before: Sheet, after: Sheet) -> list[str]:
    """Проверенные виды с телами на месте, где раньше доказанного вида не было.

    Номера видов между прогонами меняются, поэтому сравниваются места, а не номера.
    """
    proven = {m.roi for m in before.masks}
    old = _union(before.masks)
    result = []
    for roi in after.scales:
        masks = [m for m in after.masks if m.roi == roi]
        if not any(
            _FAMILY[m.cls] in ("plate", "upright") and not m.outside for m in masks
        ):
            continue
        if proven:
            box = after.bounds.get(roi)
            places = [before.bounds.get(name) for name in proven]
            if box is None or any(
                place is None or _share(box, place) > _STRIP for place in places
            ):
                continue
            if _overlap(_union(masks), old):
                continue
        result.append(roi)
    return result


def _share(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    """Общая часть двух рамок в долях меньшей."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    small = min((r[2] - r[0]) * (r[3] - r[1]) for r in (a, b))
    return max(w, 0) * max(h, 0) / small


def _check_page(before: Mapping[str, object], after: Mapping[str, object]) -> None:
    sizes, turns = [], []
    for side, page in (("before", before), ("after", after)):
        number = page.get("page")
        if type(number) is not int or number < 1:
            raise Refusal("bad_page", side=side)
        if not isinstance(page.get("status"), str):
            raise Refusal("bad_page", side=side)
        diag = _map(page.get("diagnostics"), "bad_page", side=side)
        size, turn = diag.get("page_size_pt"), diag.get("rotation")
        # Лист без плана мог остаться без размеров, лист с масками — нет.
        if not size and side == "before" and page["status"] != "ok":
            continue
        found = _numbers(size, 2)
        if (
            found is None
            or min(found) <= 0
            or type(turn) is not int
            or turn not in (0, 90, 180, 270)
        ):
            raise Refusal("bad_page", side=side)
        sizes.append(found)
        turns.append(turn)
    if before["page"] != after["page"]:
        raise Refusal("different_page")
    if len(sizes) == 2 and (
        turns[0] != turns[1]
        or any(abs(a - b) > 0.02 for a, b in zip(*sizes, strict=True))
    ):
        raise Refusal("different_page_geometry")


def _assess(before: object, after: object) -> tuple[str, dict[str, object]]:
    if not isinstance(before, Mapping) or not isinstance(after, Mapping):
        raise Refusal("bad_page")
    _check_page(before, after)
    if after["status"] != "ok":
        raise Refusal("after_not_ok", status=after["status"])
    diag = _map(after.get("diagnostics"), "bad_page", side="after")
    if diag.get("protected_scale_rejection") is not None:
        raise Refusal("scale_ambiguous", side="after")
    old, new = _read(before, "before"), _read(after, "after")
    if not new.masks:
        raise Refusal("no_masks")
    _check_conflicts(new)
    _check_scales(old, new)
    facts: dict[str, object] = {
        "page": after["page"],
        "before": dict(sorted(Counter(m.cls for m in old.masks).items())),
        "after": dict(sorted(Counter(m.cls for m in new.masks).items())),
        "unproven_before": old.unproven,
    }
    if lost := _losses(old, new):
        raise Refusal("mask_lost", **facts, lost=lost)
    gone = _voids(old).difference(_voids(new).buffer(_DRIFT_PT, join_style="mitre"))
    if gone.area > 1e-9:
        places = [[round(v, 2) for v in p.bounds] for p in _polygons(gone)]
        raise Refusal("opening_lost", **facts, places_pt=places)
    plates, held = _new_plates(old, new, _unconfirmed(after))
    views = _new_views(old, new)
    facts.update(new_plates=plates, held_plates=held, new_views=views)
    if not plates and not views:
        raise Refusal("no_gain", **facts)
    return "new_view" if views else "new_plate", facts


def assess(before: dict, after: dict) -> dict:
    """Можно ли пробовать собрать кандидата after вместо before.

    ok=True — только допуск к пробной сборке, evidence.accepted всегда False.
    Негодные данные дают ok=False с кодом, а не исключение. Входы не меняются.
    """
    try:
        code, evidence = _assess(before, after)
        ok = True
    except Refusal as refusal:
        ok, code, evidence = False, refusal.code, refusal.evidence
    except ShapelyError as error:
        ok, code, evidence = False, "geometry_failed", {"error": type(error).__name__}
    return {"ok": ok, "code": code, "evidence": {**evidence, "accepted": False}}
