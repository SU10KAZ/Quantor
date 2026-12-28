"""Замкнутые участки плиты без общей толщины. Только черновые профили в мм."""

from math import isclose, isfinite
from typing import Literal, TypedDict

from app.contracts.cad_monolith import MonolithElementFile, MonolithPagesFile
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from app.services import cad_sheet_bodies as bodies
from app.services import cad_sheet_volumes as volumes
from app.services.cad_sheet_axes import Seat, SheetView
from kr_beam_fit import _profile
from kr_recovery import _position
from shapely import MultiPolygon, Polygon
from shapely.errors import ShapelyError

Shape = Polygon | MultiPolygon
_MASKS = volumes._PLATES | {"slab_hole", "zone", "unresolved_zone"}


class Patch(TypedDict):
    view: str
    tag: str
    z0: int
    z1: int
    shape: Shape
    accepted: Literal[False]


def _label(value: object) -> bool:
    if not isinstance(value, (list, tuple)) or len(value) not in (2, 4):
        return False
    if not all(type(x) in (int, float) and isfinite(x) for x in value):
        return False
    return len(value) == 2 or (value[0] < value[2] and value[1] < value[3])


def _evidence(view: SheetView, zone: MonolithElementFile) -> tuple[str, int] | None:
    plan, d = view.plan, zone.details
    top, mm, closed = d.get("top_mm"), d.get("mm"), d.get("closed_share")
    plate_top = d.get("plate_top_mm")
    number = volumes._ZONE_NUMBER.fullmatch(zone.id)
    if (
        zone.element_class != "zone"
        or not number
        or number[1] != "z"
        or zone.outside_grid
        or d.get("reason")
        or d.get("error")
        or type(closed) not in (int, float)
        or closed != 1
        or not _label(d.get("label_pt"))
        or type(mm) is not int
        or mm <= 0
        or type(top) is not int
        or plan.tops_mm != [top]
        or d.get("plate_mm") is not None
        or (plate_top is not None and (type(plate_top) is not int or plate_top != top))
        or plan.repeats.get(zone.id)
    ):
        return None
    index = int(number[2])
    owners = [key for key, p in plan.plates.items() if index in p.zones]
    if len(owners) != 1:
        return None
    key = owners[0]
    plate = plan.plates[key]
    # В рамке имена масок получают префикс вида, локальное имя в выноске может остаться.
    prefix = zone.id[: number.start(1)]
    if (
        not key
        or not key.startswith(prefix)
        or d.get("host_id", key) not in (key, key.removeprefix(prefix))
        or plate.zones.count(index) != 1
        or plate.reason != "zone_labels"
        or plate.mm is not None
        or not plate.confirmed
        or plate.unresolved
        or plate.top_mm not in (None, top)
        or plan.repeats.get(key)
    ):
        return None
    return key, mm


def _placed(view: SheetView, seat: Seat, e: MonolithElementFile) -> tuple[Shape, float]:
    parts, area, _ = bodies._shape(view, seat, e)
    polygons = []
    for part in parts:
        rings = [[(round(x * 1000), round(y * 1000)) for x, y in ring] for ring in part]
        polygons.append(Polygon(rings[0], rings[1:]))
    shape = polygons[0] if len(polygons) == 1 else MultiPolygon(polygons)
    if shape.is_empty or not shape.is_valid or not isfinite(area) or area <= 0:
        raise ValueError("invalid_mask")
    return shape, area


def _check_area(e: MonolithElementFile, shape: Shape, area: float) -> None:
    if not isclose(shape.area / 1e6, area, rel_tol=0.001):
        raise ValueError("placement_area")
    if e.area_m2 is not None and (
        e.area_m2 <= 0 or not isclose(e.area_m2, area, rel_tol=0.001, abs_tol=0.0005)
    ):
        raise ValueError("area_mismatch")


def _inside(zone: Shape, host: Shape) -> Shape:
    # Как у балок, сохраняем все части и кольца. Снять можно до 1 мм и 0,1%
    # каждой части. После округления ни одна точка не должна выйти за плиту.
    parts = [zone] if isinstance(zone, Polygon) else zone.geoms
    fitted = [_profile(p, p.intersection(host)) for p in parts]
    shape = fitted[0] if len(fitted) == 1 else MultiPolygon(fitted)
    if not shape.is_valid or not host.covers(shape) or shape.area >= host.area:
        raise ValueError("not_local")
    return shape


def _local(view: SheetView, seat: Seat) -> list[Patch]:
    plan = view.plan
    if len(plan.tops_mm) != 1 or plan.reason or plan.note or plan.part_note:
        return []
    top = plan.tops_mm[0]
    candidates = [(e, proof) for e in view.elements if (proof := _evidence(view, e))]
    if not candidates:
        return []

    masks: dict[str, tuple[MonolithElementFile, Shape, float]] = {}
    for e in view.elements:
        if e.element_class not in _MASKS and not bodies.disputed(e):
            continue
        if e.id in masks:
            return []
        masks[e.id] = (e, *_placed(view, seat, e))

    result: list[Patch] = []
    for zone, (key, mm) in candidates:
        if key not in masks:
            continue
        plate, host, area = masks[key]
        if (
            plate.element_class not in volumes._PLATES
            or plate.outside_grid
            or plate.details.get("error")
            or plate.details.get("reason") not in (None, "zone_labels")
        ):
            continue
        _, raw, source_area = masks[zone.id]
        try:
            _check_area(plate, host, area)
            _check_area(zone, raw, source_area)
            shape = _inside(raw, host)
            _check_area(zone, shape, source_area)
            # Касание допустимо. Второй хозяин, отдельная маска выреза или
            # наложение участков делают место неоднозначным для обоих.
            if any(
                other.relate_pattern(shape, "2********")
                for name, (_, other, _) in masks.items()
                if name not in (zone.id, key)
            ):
                continue
        except (ValueError, ShapelyError):
            continue
        result.append(
            Patch(
                view=view.key,
                tag=f"{view.key}:{zone.id}:1",
                z0=top - mm,
                z1=top,
                shape=shape,
                accepted=False,
            )
        )
    return result


def patches(model: CadSheetBuildingRead, doc: MonolithPagesFile) -> list[Patch]:
    """Полная толщина только в пределах собственной маски участка."""
    views, seats = _position(model, doc)
    result: list[Patch] = []
    for v in model.views:
        try:
            result.extend(_local(views[v.view], seats[v.view][0]))
        except (ValueError, ShapelyError):
            # С повреждённой маской нельзя проверить единственность и вырезы вида.
            continue
    return result
