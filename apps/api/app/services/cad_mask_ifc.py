"""Черновая модель тома по маскам КР в тела для IFC: чистый перевод, без ввода-вывода.

Геометрию, отметки, толщины и высоты берёт из `CadSheetBuildingRead` как есть. Человек модель не
принимал: пометка стоит в названии здания и в свойствах каждого тела.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass, replace
from importlib import import_module
from typing import Final

from app.contracts.cad_slab_preview import (
    CadSheetBuildingRead,
    CadSheetFloorRead,
    CadSheetViewRead,
    SheetFrame,
)
from app.domain import GeometryIssueCode
from app.services.model_ifc import (
    ModelBuilding,
    ModelSolid,
    ModelStorey,
    Profile,
    Ring,
    _load_validate_polygon,
    prepare_solid,
)

PRELIMINARY: Final = "Предварительно, не принято"
MARK: Final = PRELIMINARY.lower()

REASON_OWN_AXES: Final = "Вид стоит в своих осях, а не на сетке здания"
REASON_ON_GRID: Final = "Вид стоит на сетке здания, а файл — в своих осях тома"
REASON_NO_SOLIDS: Final = "На виде нет тел плит и вертикалей"
NOTE_NO_GRID: Final = "Сетки осей в файле нет."

_REPEAT = re.compile(
    r"Повтор: (плита этажа|стена или колонна) показана на листе "
    r"(\d+(?:\.\d+)?(?:, \d+(?:\.\d+)?)*): \d+ шт\."
)
# Только причины про тела самого вида. На листе могут быть и другие схемы без контуров.
_BODY_REASONS = (
    "Повтор: ",
    "Плита без подтверждённой толщины",
    "Край плиты не подтверждён",
    "Стена или колонна ",
    "Высота стены или колонны ",
    "Высоту пачки этажей ",
    "Контур по краю плиты ",
    "На проверке у человека:",
)

_VERTICAL_KINDS: Final = {
    "wall": "monolith_wall",
    "column": "monolith_column",
    "pillar": "monolith_pylon",
    "vertical": "vertical",
    "core_candidate": "vertical",
}
_SLAB_KINDS: Final = {"slab": "floor_slab", "foundation": "foundation_slab"}
_OMITTED: Final = (
    ("omitted_zones", "Участки плит другой толщины", "объём (разница с плитой)"),
    ("omitted_beams", "Балки", "объём"),
    ("omitted_capitals", "Капители", "объём"),
)

Parts = list[list[list[tuple[float, float]]]]


@dataclass(frozen=True)
class SkippedItem:
    """Что не вошло в файл. `where` пусто - относится ко всему тому."""

    where: str
    reason: str
    count: int = 1


@dataclass(frozen=True)
class MaskPlan:
    buildings: tuple[ModelBuilding, ...]
    skipped: tuple[SkippedItem, ...]
    notes: tuple[str, ...]
    frame: SheetFrame
    # Система координат словами: для свойств тел и описания проекта IFC.
    coordinates: str
    views_total: int
    views_exported: int
    storeys: int


def volume_name(filename: str) -> str:
    return re.sub(r"\.pdf$", "", filename, flags=re.IGNORECASE)


def _elevation(mm: int) -> str:
    return f"{mm / 1000:+.3f}".replace(".", ",")


def _coordinates(model: CadSheetBuildingRead, frame: SheetFrame) -> str:
    if frame == "volume":
        return "Свои оси тома, не сетка здания"
    return f"Сетка здания, выпуск базы {model.grid_release_id or 'не указан'}"


def _counted(share: float) -> str:
    # Часть сечения не показывается ни целым, ни пустым.
    percent = min(99, max(1, round(share * 100)))
    return f"{percent} %, остальное на другом листе или без высоты"


def _view_name(key: str) -> str:
    """Ключ без точки - лист целиком, с точкой - вид на листе."""
    return f"{'Вид' if '.' in key else 'Лист'} {key}"


def _clean_ring_um(ring: Ring) -> list[tuple[int, int]]:
    """После удаления заново проверяем соседей, включая стык конца и начала кольца."""
    points = deque((round(x * 1000), round(y * 1000)) for x, y in ring)
    stable = 0
    while len(points) >= 3 and stable < len(points):
        ax, ay = points[-1]
        bx, by = points[0]
        cx, cy = points[1]
        # Нулевой векторный продукт включает дубли и развороты на 180°.
        if (bx - ax) * (cy - by) == (by - ay) * (cx - bx):
            points.popleft()
            points.rotate(1)
            stable = 0
        else:
            points.rotate(-1)
            stable += 1
    return list(points)


def _area(ring: Ring) -> float:
    if len(ring) < 3:
        return 0.0
    x0, y0 = ring[0]
    twice = sum(
        (ring[i - 1][0] - x0) * (y - y0) - (ring[i - 1][1] - y0) * (x - x0)
        for i, (x, y) in enumerate(ring)
    )
    return abs(twice) / 2


def _profile_mm(rings_um: Sequence[Ring]) -> Profile:
    shell, *holes = [[(x / 1000, y / 1000) for x, y in ring] for ring in rings_um]
    return shell, holes


def _cut_holes_mm(outer: Ring, holes: Sequence[Ring]) -> list[Profile] | None:
    """Вычитаем объединение вырезов только для простых колец. В API Shapely необязателен."""
    try:
        geometry = import_module("shapely.geometry")
        ops = import_module("shapely.ops")
        errors = import_module("shapely.errors")
    except ImportError:
        return None
    try:
        shell = geometry.Polygon(outer)
        voids = [geometry.Polygon(hole) for hole in holes]
        if not shell.is_valid or any(not hole.is_valid for hole in voids):
            return None
        result = shell.difference(ops.unary_union(voids))
        if result.is_empty or result.geom_type not in ("Polygon", "MultiPolygon"):
            return None
        polygons = [result] if result.geom_type == "Polygon" else result.geoms
        return [
            (list(p.exterior.coords), [list(h.coords) for h in p.interiors])
            for p in sorted(polygons, key=lambda p: p.bounds)
        ]
    except errors.ShapelyError:
        return None


def _normalize_part_mm(outer: Ring, holes: Sequence[Ring]) -> list[Profile] | None:
    """Площадь сравниваем с исходной маской до округления, допуск в мм²."""
    original = _area(outer) - sum(_area(hole) for hole in holes)
    if not math.isfinite(original) or original <= 0:
        return None
    tolerance = max(1e-6 * original, 100.0)
    rings = [_clean_ring_um(ring) for ring in (outer, *holes)]
    areas_um2 = [_area(ring) for ring in rings]
    cleaned_mm2 = (areas_um2[0] - sum(areas_um2[1:])) / 1000**2
    # Вырожденные кольца и отверстия меньше 1 мм² нельзя потерять при вычитании.
    if min(areas_um2) < 1000**2 or abs(cleaned_mm2 - original) > tolerance:
        return None
    issue = _load_validate_polygon()(rings[0], rings[1:])
    if issue is None:
        return [_profile_mm(rings)]
    if issue.code != GeometryIssueCode.RING_INTERSECTION:
        return None

    cut = _cut_holes_mm(*_profile_mm(rings))
    if not cut:
        return None
    parts: list[Profile] = []
    total_um2 = 0.0
    for contour, inner in cut:
        cleaned = [_clean_ring_um(ring) for ring in (contour, *inner)]
        total_um2 += _area(cleaned[0]) - sum(_area(hole) for hole in cleaned[1:])
        parts.append(_profile_mm(cleaned))
    return parts if abs(total_um2 / 1000**2 - original) <= tolerance else None


def _recovered_solids(solid: ModelSolid, elevation: int) -> list[ModelSolid]:
    """В план попадают либо все части исходного тела, либо ни одна."""
    recovered: list[ModelSolid] = []
    try:
        parts = _normalize_part_mm(solid.shell, solid.holes)
        if not parts:
            return []
        for index, (shell, holes) in enumerate(parts, start=1):
            key = solid.key if len(parts) == 1 else f"{solid.key}:part:{index}"
            candidate = replace(solid, key=key, shell=shell, holes=holes)
            prepare_solid(candidate, elevation)
            recovered.append(candidate)
    except (ValueError, OverflowError):
        return []
    return recovered


def _solids(
    key: str,
    kind: str,
    parts: Parts,
    z_bottom: int,
    z_top: int,
    props: dict[str, str | bool],
    *,
    elevation: int,
    label: str,
    errors: list[str],
) -> list[ModelSolid]:
    """Тело на каждую часть: первое кольцо - контур, остальные - отверстия; метры в мм."""
    solids: list[ModelSolid] = []
    for number, part in enumerate(parts, start=1):
        rings = [[(x * 1000, y * 1000) for x, y in ring] for ring in part]
        solid = ModelSolid(
            key=f"{key}:{number}",
            kind=kind,
            shell=rings[0] if rings else (),
            holes=rings[1:],
            z_bottom=z_bottom,
            z_top=z_top,
            props=props,
        )
        try:
            prepare_solid(solid, elevation)
        except ValueError as error:
            recovered = _recovered_solids(solid, elevation)
            if not recovered:
                errors.append(f"{label} {solid.key}: {error}")
            solids.extend(recovered)
        else:
            solids.append(solid)
    return solids


def _floor_solids(
    model: CadSheetBuildingRead,
    floor: CadSheetFloorRead,
    view: CadSheetViewRead | None,
    coordinates: str,
    errors: list[str],
) -> list[ModelSolid]:
    props: dict[str, str | bool] = {
        "Статус": PRELIMINARY,
        "Система координат": coordinates,
        "Том": model.filename,
        "Вид": floor.view,
        "Схема": (view.title or "") if view else "",
        "Версия движка": model.generator_version,
        "Задание масок": str(model.job_id),
        "SHA-256 масок": model.masks_sha256,
    }
    solids: list[ModelSolid] = []
    for slab in floor.slabs:
        parts = model.shapes_m.get(slab.shape)
        if not parts or any(not part for part in parts):
            errors.append(f"Плита {slab.shape}: отсутствует контур")
            continue
        if sum(len(part) - 1 for part in parts) != slab.holes:
            errors.append(f"Плита {slab.shape}: число отверстий не совпадает с маской")
            continue
        own = dict(props)
        if slab.repeated_m2 is not None:
            own["Площадь посчитана на другом листе, м²"] = f"{slab.repeated_m2:.1f}".replace(
                ".", ","
            )
        solids += _solids(
            slab.shape,
            _SLAB_KINDS[slab.kind],
            parts,
            slab.top_mm - slab.thickness_mm,
            slab.top_mm,
            own,
            elevation=floor.top_mm,
            label="Плита",
            errors=errors,
        )
    for beam in floor.beams:
        own = dict(props)
        own.update(
            {
                "Балка": beam.id,
                "Сечение, мм": f"{beam.width_mm}×{beam.height_mm}",
                "Верх, мм": str(beam.top_mm),
                "Низ, мм": str(beam.bottom_mm),
                "Источник": beam.source,
            }
        )
        solids += _solids(
            f"{floor.view}:beam:{beam.id}:{beam.bottom_mm}:{beam.top_mm}",
            "beam",
            beam.polygons_m,
            beam.bottom_mm,
            beam.top_mm,
            own,
            elevation=floor.top_mm,
            label="Балка",
            errors=errors,
        )
    for upright in model.verticals_m[floor.verticals] if floor.verticals else []:
        own = dict(props)
        if upright.kind == "core_candidate":
            own["Вид по маске"] = "Стена у проёма, предположение"
        if upright.counted_share is not None:
            own["Доля сечения в объёме тома"] = _counted(upright.counted_share)
        if upright.height_note is not None:
            own["Высота"] = upright.height_note
        solids += _solids(
            f"{floor.view}:{upright.id}",
            _VERTICAL_KINDS.get(upright.kind, upright.kind),
            upright.polygons_m,
            floor.top_mm,
            floor.top_mm + upright.height_mm,
            own,
            elevation=floor.top_mm,
            label="Вертикаль",
            errors=errors,
        )
    return solids


def _storey_solids(solids: list[ModelSolid]) -> tuple[ModelSolid, ...]:
    """У одной части маски геометрия общая. Различаем только реальные варианты на этаже."""
    variants: dict[str, set[tuple[str, float, float]]] = defaultdict(set)
    for solid in solids:
        if solid.kind in _SLAB_KINDS.values():
            variants[solid.key].add((solid.kind, solid.z_bottom, solid.z_top))
    return tuple(
        replace(s, key=f"{s.key}:{s.kind}:z{s.z_bottom}:z{s.z_top}")
        if s.kind in _SLAB_KINDS.values() and len(variants[s.key]) > 1
        else s
        for s in solids
    )


def _notes(model: CadSheetBuildingRead, partial_frame: bool) -> list[str]:
    notes = [model.note]
    for name, label, volume_label in _OMITTED:
        omitted = getattr(model, name)
        if omitted.count <= 0:
            continue
        volume = f"{omitted.volume_m3:.1f}".replace(".", ",")
        note = f"{label} в файл не вошли: {omitted.count} шт., {volume_label} {volume} м³"
        if omitted.without_volume:
            note += f", без объёма {omitted.without_volume} шт."
        notes.append(note.rstrip(".") + ".")
    slabs = f"{model.slabs_m3:.1f}".replace(".", ",")
    verticals = f"{model.verticals_m3:.1f}".replace(".", ",")
    beams = f", балки {model.beams_m3:.3f} м³".replace(".", ",") if model.beams_m3 else ""
    scope = " всего тома, включая виды вне файла" if partial_frame else ""
    notes.append(
        f"Объём по контурам{scope}: плиты {slabs} м³, вертикали {verticals} м³{beams}. Контуры "
        "повторённых участков целые, поэтому объём тел в файле может быть больше."
    )
    notes.append(NOTE_NO_GRID)
    return notes


def plan_masks(model: CadSheetBuildingRead, frame: SheetFrame) -> MaskPlan:
    """Один том — одно здание. Повтор справочный, только если источник попал в этот файл."""
    coordinates = _coordinates(model, frame)
    views = {view.view: view for view in model.views}
    notes = _notes(model, any(view.frame != frame for view in model.views))
    skipped: list[SkippedItem] = []
    slabs = {
        f.view
        for f in model.floors
        if f.frame == frame and any(model.shapes_m.get(s.shape) for s in f.slabs)
    }
    uprights = {
        f.view
        for f in model.floors
        if f.frame == frame and f.verticals and model.verticals_m.get(f.verticals)
    }
    for key, reasons in model.excluded.items():
        for reason, count in Counter(reasons).items():
            repeat = _REPEAT.fullmatch(reason)
            if repeat and key in views and views[key].frame == frame:
                sources = set(repeat[2].split(", "))
                included = slabs if repeat[1] == "плита этажа" else uprights
                if sources <= included and not sources.intersection(model.excluded):
                    notes.append(f"{_view_name(key)}. {reason}")
                    continue
            skipped.append(SkippedItem(_view_name(key), reason, count))
    for view in model.views:
        if view.frame == frame:
            continue
        reason = REASON_ON_GRID
        if frame == "building":
            reason = REASON_OWN_AXES
            if view.frame_note:
                reason = f"{reason}. {view.frame_note}"
        skipped.append(SkippedItem(_view_name(view.view), reason))
    # Отметка - один этаж здания, даже если его показывают несколько видов.
    solids: dict[int, list[ModelSolid]] = defaultdict(list)
    numbers: dict[int, set[int | None]] = defaultdict(set)
    exported: set[str] = set()
    invalid: set[str] = set()
    for floor in model.floors:
        if floor.frame != frame:
            continue
        where = f"{_view_name(floor.view)}, отметка {_elevation(floor.top_mm)}"
        for gap in floor.vertical_gaps:
            reason = gap.reason
            if gap.volume_gap_m3 is not None:
                volume = f"{gap.volume_gap_m3:.1f}".replace(".", ",")
                if 0 < gap.volume_gap_m3 < 0.05:
                    volume = "менее 0,1"
                reason = f"{reason}. Не поставлено {volume} м³"
            skipped.append(SkippedItem(where, reason, gap.count))
        errors: list[str] = []
        found = _floor_solids(model, floor, views.get(floor.view), coordinates, errors)
        if errors:
            invalid.add(floor.view)
            skipped.extend(SkippedItem(where, reason) for reason in errors)
        if not found:
            continue
        solids[floor.top_mm] += found
        numbers[floor.top_mm].add(floor.floor)
        exported.add(floor.view)
    for view in model.views:
        reasons = model.excluded.get(view.view, [])
        if (
            view.frame == frame
            and view.view not in exported
            and view.view not in invalid
            and not any(reason.startswith(_BODY_REASONS) for reason in reasons)
        ):
            skipped.append(SkippedItem(_view_name(view.view), REASON_NO_SOLIDS))
    storeys: list[ModelStorey] = []
    for top, found in sorted(solids.items()):
        found_numbers = numbers[top]
        number = next(iter(found_numbers)) if len(found_numbers) == 1 else None
        label = (
            f"Отметка {_elevation(top)}" if number is None else f"Этаж {number}, {_elevation(top)}"
        )
        storeys.append(
            ModelStorey(key=f"z{top}", label=label, elevation_mm=top, solids=_storey_solids(found))
        )
    buildings: tuple[ModelBuilding, ...] = ()
    if storeys:
        buildings = (
            ModelBuilding(
                # Положение тел в двух системах разное, поэтому и GlobalId разные.
                key=f"masks-{model.revision_id}-{frame}",
                label=f"{volume_name(model.filename)} — {MARK}",
                storeys=tuple(storeys),
            ),
        )
    return MaskPlan(
        buildings=buildings,
        skipped=tuple(skipped),
        notes=tuple(notes),
        frame=frame,
        coordinates=coordinates,
        views_total=model.views_total,
        views_exported=len(exported),
        storeys=len(storeys),
    )
