"""Двери, шахты и лестницы модели здания в ВОР (ADR-0081). Координаты здания — в мм."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import TYPE_CHECKING, Literal
from unicodedata import normalize
from uuid import UUID

from app.contracts.cad_building3d import (
    CadBuilding3dDoorRead,
    CadBuilding3dLiftShaftRead,
    CadBuilding3dStairFlightRead,
    CadBuilding3dStairRead,
)
from app.contracts.cad_pipeline import CadSheetState
from app.contracts.vor_fill import VorCompletenessFlag, VorObjectRead
from app.services.cad_underground_geometry import Cut, Point, clip_ring, cross
from app.services.cad_underground_tracks import ring_area
from app.services.vor_fill import SheetObjects, SheetSource, door_key
from app.services.vor_fill_kr_monolith import (
    ElementRow,
    FloorStatuses,
    KrSheet,
    Ring,
    contribution,
    dedupe_typical_floors,
    group_rows,
    key_part,
    positive_mm,
)

if TYPE_CHECKING:
    from app.services.cad_stairs_ifc import StairAssemblySpec, StairFlightSpec


def _norm(text: str | None) -> str:
    return " ".join(normalize("NFKC", text or "").casefold().split())


def _hash12(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def spec_hash12(
    type_mark: str | None,
    leaf_count: int | None,
    fire_rating: str | None,
    material: str | None,
    block_name_norm: str | None,
) -> tuple[str, Literal["spec", "block_name_fallback"]]:
    """Инженерные признаки не зависят от переименования блока в чертеже."""
    spec = (_norm(type_mark), leaf_count, _norm(fire_rating), _norm(material))
    if any(spec):
        return _hash12(json.dumps(spec, ensure_ascii=False, separators=(",", ":"))), "spec"
    return _hash12("block:" + _norm(block_name_norm)), "block_name_fallback"


@dataclass(frozen=True, slots=True)
class DoorSpec:
    type_mark: str | None = None
    leaf_count: int | None = None
    fire_rating: str | None = None
    material: str | None = None
    block_name: str | None = None
    legacy_alias_keys: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ArElements:
    """Один вид на одном этаже. Разрывы лифта уже определены в модели или lift_gap_ids."""

    building_key: str
    floor: int
    source: SheetSource
    doors: Sequence[CadBuilding3dDoorRead] = ()
    door_specs: Mapping[str, DoorSpec] = field(default_factory=dict)
    lift_gap_ids: frozenset[str] = frozenset()
    shafts: Sequence[CadBuilding3dLiftShaftRead] = ()
    stairs: Sequence[CadBuilding3dStairRead | StairAssemblySpec] = ()
    stair_discipline: Literal["AR", "KR"] = "AR"
    stair_material: str | None = None
    state: CadSheetState | None = None
    overview: bool = False
    excluded: frozenset[str] = frozenset()


def on_overview(sheet: ArElements, excluded: Iterable[str]) -> ArElements:
    """Исключения общего плана относятся только к этому листу, включая хозяев дверей."""
    return replace(sheet, overview=True, excluded=sheet.excluded.union(excluded))


def _address(s: SheetSource) -> tuple[UUID, UUID, int, int]:
    return s.revision_id, s.job_id, s.page_index, s.view


def align_sources(
    sheets: Sequence[SheetObjects], elements: Sequence[ArElements]
) -> tuple[list[SheetObjects], list[ArElements]]:
    """Сводка и модель могут подписывать один вид по-разному. Чужое задание не подставляем."""
    floors: dict[tuple[UUID, UUID, int, int], set[int]] = defaultdict(set)
    for ar in elements:
        floors[_address(ar.source)].add(ar.floor)
    aligned: list[SheetObjects] = []
    for sheet in sheets:
        source = sheet.source
        numbers = floors[_address(source)]
        if not source.levels and numbers and len(numbers) == source.floors:
            levels = tuple((n, str(n)) for n in sorted(numbers))
            source = replace(source, levels=levels)
        aligned.append(replace(sheet, source=source))
    sources = {_address(sheet.source): sheet.source for sheet in aligned}
    return aligned, [
        replace(ar, source=sources.get(_address(ar.source), ar.source)) for ar in elements
    ]


def _door_floors(elements: Sequence[ArElements]) -> Iterator[ArElements]:
    """Если модель дана для части типовых этажей, на остальных остаются двери сводки."""
    present = {(ar.source, ar.floor) for ar in elements}
    yield from sorted(elements, key=lambda e: e.overview)
    for ar in elements:
        for floor, _ in ar.source.levels:
            if floor is not None and (ar.source, floor) not in present:
                present.add((ar.source, floor))
                yield replace(ar, floor=floor, doors=())


def _door_rows(
    elements: Sequence[ArElements], sheets: Sequence[SheetObjects]
) -> Iterator[tuple[ElementRow, tuple[str, ...]]]:
    by_source = {_address(sheet.source): sheet for sheet in sheets}
    found: dict[tuple[str, int, str], tuple[ElementRow, tuple[str, ...]]] = {}
    for ar in _door_floors(elements):
        sheet = by_source.get(_address(ar.source))
        openings = {o.id: o for o in sheet.openings} if sheet else {}
        doors: dict[str, CadBuilding3dDoorRead] = {}
        for door in ar.doors:
            if door.kind == "lift_door" or door.opening_id not in doors:
                doors[door.opening_id] = door
        for oid in sorted((openings.keys() | doors.keys()) - ar.excluded):
            model = doors.get(oid)
            opening = openings.get(oid)
            lift = oid in ar.lift_gap_ids or (model is not None and model.kind == "lift_door")
            host = model.host_id if model else opening.host_id if opening else None
            if host is not None and host in ar.excluded:
                continue
            if not lift and (
                (model and model.excluded_reason in ("marker_row", "without_finish", "no_gap"))
                or (opening and (opening.kind != "door" or opening.marker_row_gap))
                or (opening and opening.status == "no_data")
            ):
                continue
            old_height = opening.door_height_mm if opening else None
            if old_height is None and sheet and opening and opening.kind == "door":
                old_height = sheet.door_height_mm
            height = model.opening_height_mm if model else old_height
            if height is not None and height <= 0:
                height = None
            width = model.width_mm if model else round(openings[oid].width_mm)
            spec = ar.door_specs.get(oid, DoorSpec())
            block = spec.block_name or (opening.block_name if opening else None)
            digest, basis = spec_hash12(
                spec.type_mark or (model.mark if model else None),
                spec.leaf_count,
                spec.fire_rating,
                spec.material,
                block,
            )
            flags: set[VorCompletenessFlag] = set()
            if basis == "block_name_fallback":
                flags.add("key_fallback_block_name")
            if height is None:
                flags.add("missing_height")
            size = f"{width}x{height or 'n'}"
            prefix = "lift_door" if lift else "door"
            label = "Дверь лифта" if lift else "Дверь"
            part = contribution(
                oid,
                ar.building_key,
                ar.floor,
                "AR",
                ar.source,
                ar.state,
                {"pcs": 1, "m2": width * height / 1e6 if height and width > 0 else None},
                flags,
                model.resolution_source if model else None,
            )
            row = ElementRow(
                f"{prefix}|{digest}|{size}", "lift" if lift else "door", f"{label} {size}", part
            )
            aliases = set(spec.legacy_alias_keys)
            if opening and opening.kind == "door":
                aliases.add(door_key(opening, old_height))
            elif not lift:
                name = (block or "").strip().lower()
                old = hashlib.sha1(name.encode(), usedforsecurity=False).hexdigest()[:8]
                aliases.add(f"door|{old if name else ''}|{size}")
            identity = ar.building_key, ar.floor, oid
            current = found.get(identity)
            if current is None or (lift and current[0].kind == "door"):
                found[identity] = row, tuple(sorted(aliases))
    yield from found.values()


def legacy_alias_keys(
    elements: Sequence[ArElements], sheets: Sequence[SheetObjects] = ()
) -> dict[str, str]:
    """Старый ключ → новый. Разделившуюся группу нельзя привязать к одной из частей наугад."""
    targets: dict[str, set[str]] = defaultdict(set)
    for row, aliases in _door_rows(elements, sheets):
        for alias in aliases:
            targets[alias].add(row.key)
    return {key: next(iter(keys)) for key, keys in targets.items() if len(keys) == 1}


def _shaft(ar: ArElements, shaft: CadBuilding3dLiftShaftRead) -> ElementRow:
    xs, ys = zip(*shaft.zone_shell, strict=True)
    size = f"{max(xs) - min(xs)}x{max(ys) - min(ys) or 'n'}"
    height = None
    if shaft.z_bottom_mm is not None and shaft.z_top_mm > shaft.z_bottom_mm:
        height = (shaft.z_top_mm - shaft.z_bottom_mm) / 1000
    flags: set[VorCompletenessFlag] = set()
    if height is None:
        flags.add("missing_height")
    if shaft.height_assumed:
        flags.add("skill_assumption")
    if shaft.missing_slab_openings:
        flags.add("unverified_slab_hole")
    part = contribution(
        shaft.shaft_id,
        ar.building_key,
        ar.floor,
        "AR",
        ar.source,
        ar.state,
        {"pcs": 1, "m": height},
        flags,
        shaft.resolution_source,
    )
    key = f"lift_shaft|{_hash12(shaft.shaft_id)}|{size}"
    return ElementRow(key, "lift", f"Шахта лифта {size}", part)


@dataclass(frozen=True, slots=True)
class FloorSlab:
    building_key: str
    floor: int
    shell_mm: Ring
    holes_mm: Sequence[Ring] = ()


def confirmed_slabs(sheets: Sequence[KrSheet], statuses: FloorStatuses) -> Iterator[FloorSlab]:
    for sheet in dedupe_typical_floors(sheets):
        for floor in sheet.floors:
            if statuses.get((sheet.building_key, floor)) != "kr_confirmed":
                continue
            for item in sheet.elements:
                if item.kr_kind == "floor_slab" and item.shell_mm:
                    yield FloorSlab(sheet.building_key, floor, item.shell_mm, item.holes_mm)


@dataclass(frozen=True, slots=True)
class Landing:
    row: ElementRow
    shell_mm: Ring


def _points(ring: Ring) -> list[Point]:
    return [(x, y) for x, y in ring]


def _overlap_mm2(shell: Ring, slab: FloorSlab) -> float:
    """Разложение площадки на ориентированные треугольники работает и для вогнутых контуров."""
    # В координатах участка при вычитании произведений теряется точность на границе допуска.
    x0, y0 = shell[0]

    def local(ring: Ring) -> list[Point]:
        return [(x - x0, y - y0) for x, y in ring]

    outer = local(slab.shell_mm)
    holes = [local(hole) for hole in slab.holes_mm]
    a, *points = local(shell)
    pieces: list[float] = []
    for b, c in pairwise(points):
        orientation = cross(a, b, c)
        if not orientation:
            continue
        sign = 1 if orientation > 0 else -1
        cuts = (Cut(a, b, sign), Cut(b, c, sign), Cut(c, a, sign))
        net = ring_area(clip_ring(outer, cuts))
        net -= sum(ring_area(clip_ring(hole, cuts)) for hole in holes)
        pieces.append(sign * net)
    return round(abs(math.fsum(pieces)), 4)


def check_stair_landing_vs_slab(
    landings: Sequence[Landing], slabs: Sequence[FloorSlab], tolerance_m2: float = 0.01
) -> list[VorObjectRead]:
    """Проверка до группировки, чтобы причину получил только пересекающийся элемент."""
    if not math.isfinite(tolerance_m2) or tolerance_m2 < 0:
        raise ValueError("Недопустимый порог пересечения")
    rows: list[ElementRow] = []
    for landing in landings:
        row = landing.row
        part = row.part
        if any(
            slab.building_key == part.building_key
            and slab.floor == part.storey_floor
            and _overlap_mm2(landing.shell_mm, slab) > tolerance_m2 * 1e6
            for slab in slabs
        ):
            flags = (*part.completeness_flags, "open_clash_critical")
            row = replace(row, part=part.model_copy(update={"completeness_flags": flags}))
        rows.append(row)
    return group_rows(rows)


def _flight(
    ar: ArElements,
    stair_id: str,
    flight: CadBuilding3dStairFlightRead | StairFlightSpec,
    flags: set[VorCompletenessFlag],
) -> ElementRow:
    """Длина по наклону, площадь проступей в плане, объём профиля со ступенями как в IFC."""
    run = math.dist(flight.start_xy_mm, flight.end_xy_mm)
    width = positive_mm(flight.width_mm)
    risers = flight.riser_count
    area = run * width / 1e6 if width is not None else None
    length = volume = None
    if flight.inferred_step_indices:
        flags.add("skill_assumption")
    thickness = positive_mm(flight.thickness_mm)
    if thickness is None or width is None:
        flags.add("missing_thickness")
    if (
        run > 0
        and flight.tread_count > 0
        and risers - flight.tread_count in (0, 1)
        and flight.z_top_mm > flight.z_bottom_mm
    ):
        rise = (flight.z_top_mm - flight.z_bottom_mm) / risers
        length = math.hypot(run, flight.tread_count * rise) / 1000
        if thickness is not None and width is not None and area is not None:
            volume = length * width * thickness / 1e6 + area * rise / 2000
    else:
        flags.add("missing_height")
    part = contribution(
        f"{stair_id}/{flight.flight_id}",
        ar.building_key,
        ar.floor,
        ar.stair_discipline,
        ar.source,
        ar.state,
        {"m3": volume, "m2": area, "pcs": 1, "m": length},
        flags,
        flight.resolution_source,
    )
    key = f"stair_flight|{ar.stair_discipline}|{key_part(width)}|{risers or 'n'}"
    title = "Лестничный марш" if width is None else f"Лестничный марш {width:g} мм"
    return ElementRow(f"{key}|{key_part(ar.stair_material)}", "stair", title, part)


def build_ar_elements(
    elements: Sequence[ArElements],
    sheets: Sequence[SheetObjects] = (),
    slabs: Sequence[FloorSlab] = (),
) -> list[VorObjectRead]:
    """Шахта общая для всех этажей. У частей лестницы ключ IFC включает ключ лестницы."""
    rows = [row for row, _ in _door_rows(elements, sheets)]
    landings: list[Landing] = []
    shafts: set[tuple[str, str]] = set()
    seen: set[tuple[str, int, str]] = set()
    for ar in sorted(elements, key=lambda e: e.overview):
        for shaft in ar.shafts:
            identity = ar.building_key, shaft.shaft_id
            if identity not in shafts and shaft.shaft_id not in ar.excluded:
                rows.append(_shaft(ar, shaft))
                shafts.add(identity)
        for stair in ar.stairs:
            if stair.stair_id in ar.excluded:
                continue
            flags: set[VorCompletenessFlag] = set()
            if stair.resolution_source == "skill_assumption" or stair.assumptions:
                flags.add("skill_assumption")
            if not stair.slab_opening_verified:
                flags.add("unverified_slab_hole")
            for flight in stair.flights:
                key = f"{stair.stair_id}/{flight.flight_id}"
                address = ar.building_key, ar.floor, key
                if address not in seen and key not in ar.excluded:
                    rows.append(_flight(ar, stair.stair_id, flight, flags.copy()))
                    seen.add(address)
            for landing in stair.landings:
                key = f"{stair.stair_id}/{landing.landing_id}"
                address = ar.building_key, ar.floor, key
                if address in seen or key in ar.excluded:
                    continue
                seen.add(address)
                own = flags.copy()
                thickness = positive_mm(landing.thickness_mm)
                if thickness is None:
                    own.add("missing_thickness")
                area = ring_area(_points(landing.shell_mm)) / 1e6
                volume = area * thickness / 1000 if thickness else None
                part = contribution(
                    key,
                    ar.building_key,
                    ar.floor,
                    ar.stair_discipline,
                    ar.source,
                    ar.state,
                    {"m3": volume, "m2": area, "pcs": 1},
                    own,
                    landing.resolution_source,
                )
                group = f"stair_landing|{ar.stair_discipline}|{key_part(thickness)}"
                row = ElementRow(
                    f"{group}|{key_part(ar.stair_material)}", "stair", "Лестничная площадка", part
                )
                landings.append(Landing(row, landing.shell_mm))
    return group_rows(rows) + check_stair_landing_vs_slab(landings, slabs)
