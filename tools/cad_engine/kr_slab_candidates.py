"""Проверка гипотезы о продолжении подписанной плиты за её внешнюю грань.

У фрагмента нет своей подписи. Совпадение candidate_mm с толщиной соседа
не служит независимым свидетельством. Результат только для проверки.
"""

from math import isfinite
from typing import TypedDict

from app.contracts.cad_monolith import MonolithElementFile, MonolithPlanPlate
from app.services.cad_sheet_axes import Seat, SheetView
from shapely import Polygon
from shapely.errors import ShapelyError

_KINDS = {"slab": "floor_slab", "foundation": "foundation_slab"}
_MASKS = set(_KINDS) | {"slab_hole", "zone", "unresolved_zone"}


class Candidate(TypedDict):
    view: str
    key: str
    kind: str
    shape: Polygon
    z0: int
    z1: int
    evidence: dict[str, object]


def _clear(plate: MonolithPlanPlate) -> bool:
    return plate.confirmed and not plate.zones and not plate.unresolved


def _signed(plate: MonolithPlanPlate, top: int, mm: int) -> bool:
    box = plate.label_pt
    return (
        _clear(plate)
        and not plate.reason
        and plate.source in ("label", "region")
        and box is not None
        and len(box) == 4
        and box[0] < box[2]
        and box[1] < box[3]
        and plate.mm == mm
        and plate.candidate_mm in (None, mm)
        and plate.top_mm == top
        and set(plate.labels_mm) == {mm}
    )


def _place(view: SheetView, seat: Seat, element: MonolithElementFile) -> Polygon:
    part = seat.part(view, element)
    rings = element.polygons_pt
    if len(rings) != 1 or not rings[0]:
        raise ValueError("Нужен единый профиль")
    coords = [
        [part.point((x * view.scale, -y * view.scale)) for x, y in ring]
        for ring in rings[0]
    ]
    shape = Polygon(coords[0], coords[1:])
    if not shape.is_valid or not isfinite(shape.area) or shape.area <= 0:
        raise ValueError("Ошибочный контур")
    return shape


def _find(view: SheetView, seat: Seat) -> list[Candidate]:
    plan = view.plan
    if (
        len(plan.tops_mm) != 1
        or plan.reason
        or plan.note
        or plan.part_note
        or not plan.source
        or not isfinite(view.scale)
        or view.scale <= 0
    ):
        return []
    top = plan.tops_mm[0]
    masks: dict[str, tuple[MonolithElementFile, Polygon]] = {}
    for el in view.elements:
        if el.element_class in _MASKS:
            if el.id in masks:
                return []
            masks[el.id] = (el, _place(view, seat, el))
    if not plan.plates.keys() <= masks.keys():
        return []
    out: list[Candidate] = []
    for key, p in plan.plates.items():
        mm = p.candidate_mm
        el, shape = masks[key]
        kind = _KINDS.get(el.element_class)
        if (
            not kind
            or not mm
            or not _clear(p)
            or p.reason != "no_label"
            or p.mm is not None
            or p.labels_mm
            or p.source
            or p.label_pt
            or p.top_mm not in (None, top)
            or el.outside_grid
            or el.details.get("error")
            or key in plan.repeats
        ):
            continue
        if any(
            a.mm is not None and not _signed(a, top, mm) for a in plan.plates.values()
        ):
            continue
        # Вырез в соседней маске не заделываем, даже если его край совпал.
        if any(
            Polygon(other.exterior).relate_pattern(shape, "2********")
            for name, (_, other) in masks.items()
            if name != key
        ):
            continue
        neighbors = [
            name
            for name, (other, poly) in masks.items()
            if name != key
            and other.element_class in _KINDS
            and poly.intersects(shape)
            and poly.boundary.intersection(shape.boundary).length > 0
        ]
        if len(neighbors) != 1:
            continue
        name = neighbors[0]
        witness = plan.plates.get(name)
        other, poly = masks[name]
        if (
            not witness
            or not _signed(witness, top, mm)
            or name in plan.repeats
            or other.outside_grid
            or other.details.get("error")
            or other.element_class != el.element_class
        ):
            continue
        shared = poly.exterior.intersection(shape.exterior).length
        # Порог отбора гипотез, не строительная норма.
        if shared < max(mm, shape.exterior.length / 4):
            continue
        out.append(
            Candidate(
                view=view.key,
                key=key,
                kind=kind,
                z0=top - mm,
                z1=top,
                shape=shape,
                evidence={
                    "code": "external_slab_contact",
                    "accepted": False,
                    "own_label": False,
                    "host": name,
                    "label_pt": witness.label_pt,
                    "mm": mm,
                    "top_mm": top,
                    "shared_mm": round(shared, 3),
                    "perimeter_mm": round(shape.exterior.length, 3),
                },
            )
        )
    return out


def candidates(view: SheetView, seat: Seat) -> list[Candidate]:
    """Координаты мм в сетке группы до округления, отверстия исходной маски."""
    try:
        return _find(view, seat)
    except (ValueError, ShapelyError):
        return []
