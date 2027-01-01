"""«Здание» Quantor в тела для IFC (ADR-0071): только виды, принятые человеком.

Чистый перевод: модель «Здания» (`CadBuilding3dRead` с конструкциями) и действующие одобрения видов
на входе, здания с этажами и телами и отчёт о пропущенном на выходе. Высоты - как в просмотрщике
«Здания» (`building-viewer-geometry.ts`): плита вниз от отметки этажа, стена вверх до своей отметки
или до низа плиты следующего этажа.

Элементы АР доступны в Reference View 1.2 за флагом. Связанный вырез допустим
только в теле стены, которая попадёт в файл.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import cache
from typing import IO, Final
from uuid import UUID

from app.contracts.cad_building3d import (
    CadBuilding3dFloorRead,
    CadBuilding3dLiftShaftRead,
    CadBuilding3dRead,
    CadBuilding3dStairRead,
)
from app.contracts.tender_exchange import ObjectBaseCoordinationAxis
from app.services import cad_stairs_ifc
from app.services.cad_building3d_assembly import wall_resolution_source
from app.services.cad_building3d_shafts import storey_key
from app.services.cad_constructions import SLAB_ID
from app.services.cad_facades_ifc import FacadePanels, FacadePanelSolid
from app.services.cad_facades_ifc_geom import FacadeGeometryError
from app.services.cad_waterproofing_geometry import overlap_mm2
from app.services.model_ifc import (
    HEIGHT_ASSUMED_PROP,
    ModelBuilding,
    ModelIfc,
    ModelSolid,
    ModelStorey,
    Point,
    _signed_area,
    prepare_solid,
)
from app.services.model_ifc import model_ifc as write_model_ifc

# Вид листа: задание преобразования, страница с нуля, номер вида.
SheetKey = tuple[UUID, int, int]

# Доля контура в теле хозяина. В промежутке между порогами посадка неоднозначна.
MIN_OPENING_HOST_OVERLAP_RATIO: Final = 0.90
MIN_LINTEL_HOST_OVERLAP_RATIO: Final = 0.05

NOTE_SLAB_HOLES: Final = "Отверстия в плитах не вырезаны: в модели «Здания» их нет."
NOTE_OPENINGS: Final = "Окна, двери и перемычки в файл пока не входят."
REASON_NOT_APPROVED: Final = "вид не одобрен"
REASON_REMARKS: Final = "после одобрения вида открыто замечание"
REASON_NO_ELEVATION: Final = "отметка этажа не определена"
REASON_NOT_ALIGNED: Final = "этаж не совмещён со зданием по осям"
REASON_NOT_PLACED: Final = "здание не поставлено на площадку"
REASON_HEIGHT_PENDING: Final = "высота ждёт решения"
REASON_OPENING_HOST_SPLIT: Final = "opening_host_split"
REASON_LINTEL_IN_HOST_BODY: Final = "lintel_in_host_body"
REASON_PARTITION_UNRESOLVED: Final = "назначение и высота перегородки не подтверждены"
REASON_SLAB_SHARED: Final = "плита частично стоит на листах частей этажа, целиком не выгружена"
REASON_SLAB_BBOX: Final = "плита не распознана, есть только габарит по стенам"


@dataclass(frozen=True)
class ViewApproval:
    """Действующее одобрение вида и то, что случилось с листом после него."""

    id: UUID
    # Одобряется план (DXF); конструкции по нему пересчитываются и без нового решения.
    walls_newer: bool = False
    open_remarks: bool = False


@dataclass(frozen=True)
class SkippedItem:
    """Что не выгружено: этаж целиком или часть его конструкций."""

    building: str
    floor: str
    reason: str
    count: int = 1


@dataclass(frozen=True)
class ModelPlan:
    buildings: tuple[ModelBuilding, ...]
    skipped: tuple[SkippedItem, ...]
    notes: tuple[str, ...]
    floors_total: int
    floors_exported: int
    complete: bool = True
    is_draft: bool = False


def write_assumptions_draft(
    plan: ModelPlan, out: IO[bytes], *, project_id: UUID, project_name: str, moment: datetime
) -> ModelIfc:
    """Отдельный файл ADR-0078. Задание принятой модели этот путь не вызывает."""
    if not plan.is_draft:
        raise ValueError("Для записи допущений нужен черновой план")
    return write_model_ifc(
        plan.buildings,
        out,
        project_id=project_id,
        project_name=project_name,
        moment=moment,
        description="Черновик допущений АР для проверки инженером",
        file_name="ar-assumptions-draft.ifc",
        view_definition="ReferenceView_V1.2",
        allow_assumptions=True,
    )


def sheet_key(floor: CadBuilding3dFloorRead) -> SheetKey:
    return floor.job_id, floor.page_index, floor.view


def _sheet_slug(floor: CadBuilding3dFloorRead) -> str:
    """Адрес листа для ключа элемента. Документ, а не ревизия: id переживают новую ревизию."""
    source = floor.document_id or floor.revision_id
    return f"{source.hex[:8]}-p{floor.page_index + 1}-v{floor.view}"


def _ring(points: Iterable[Sequence[float]]) -> list[tuple[float, float]]:
    return [(float(p[0]), float(p[1])) for p in points]


def _props(floor: CadBuilding3dFloorRead, approval: ViewApproval) -> dict[str, str | bool]:
    return {
        "Лист": floor.typical_of or floor.label,
        "Страница PDF": str(floor.page_index + 1),
        "Вид": str(floor.view),
        "Ревизия": str(floor.revision_id),
        "Одобрение вида": str(approval.id),
        "Конструкции пересчитаны после одобрения": approval.walls_newer,
        "Копия типового этажа": floor.typical_of is not None,
    }


def _is_slab(key: str) -> bool:
    return key == SLAB_ID or key.startswith(f"{SLAB_ID}-")


def _slabs(floor: CadBuilding3dFloorRead, props: Mapping[str, str | bool]) -> list[ModelSolid]:
    thickness = floor.slab_thickness_mm
    own = {**props, "Толщина плиты принята условно": not floor.slab_thickness_known}
    slug = _sheet_slug(floor)
    if floor.levels:
        return [
            ModelSolid(
                key=f"{slug}-level-{index}",
                kind="floor_slab",
                shell=_ring(zone.shell),
                holes=[_ring(hole) for hole in zone.holes],
                z_bottom=zone.top_mm - thickness,
                z_top=zone.top_mm,
                props={**own, "Отверстия вырезаны": True},
            )
            for index, zone in enumerate(floor.levels, start=1)
        ]
    if floor.outline_source != "slab":
        return []
    parts = [(SLAB_ID, floor.outline)]
    parts += [(f"slab-part-{n}", part) for n, part in enumerate(floor.outline_parts, start=2)]
    return [
        ModelSolid(
            key=f"{slug}-{name}",
            kind="floor_slab",
            shell=_ring(outline),
            z_bottom=floor.base_z_mm - thickness,
            z_top=floor.base_z_mm,
            props={**own, "Отверстия вырезаны": False},
        )
        for name, outline in parts
    ]


def _walls(
    floor: CadBuilding3dFloorRead, props: Mapping[str, str | bool], *, include_ar_elements: bool
) -> tuple[list[ModelSolid], Counter[str]]:
    """Тела конструкций и число пропусков по каждой причине."""
    slug = _sheet_slug(floor)
    # Высота этажа - между верхом плит; стена кончается под плитой следующего этажа.
    default_top = floor.base_z_mm + floor.floor_height_mm - floor.slab_thickness_mm
    solids: list[ModelSolid] = []
    skipped: Counter[str] = Counter()
    for wall in floor.walls or ():
        if include_ar_elements and wall.height_basis == "partition_unresolved":
            skipped[REASON_PARTITION_UNRESOLVED] += 1
            continue
        if wall.height_pending:
            skipped[REASON_HEIGHT_PENDING] += 1
            continue
        by_floor = wall.top_mm is None
        solids.append(
            ModelSolid(
                key=f"{slug}-{wall.id}",
                kind=wall.kind,
                shell=_ring(wall.shell),
                holes=[_ring(hole) for hole in wall.holes],
                z_bottom=floor.base_z_mm,
                z_top=default_top if wall.top_mm is None else wall.top_mm,
                material=wall.material if include_ar_elements else None,
                height_basis=wall.height_basis if include_ar_elements else None,
                thickness_nominal_mm=wall.thickness_nominal_mm if include_ar_elements else None,
                resolution_source=(
                    wall_resolution_source(wall.height_basis, wall.resolution_source)
                    if include_ar_elements
                    else None
                ),
                props={
                    **props,
                    "Верх принят по высоте этажа": by_floor,
                    HEIGHT_ASSUMED_PROP: by_floor and not floor.floor_height_known,
                },
            )
        )
    return solids, skipped


def _valid_body(solid: ModelSolid, elevation: int) -> bool:
    """Та же проверка, что перед записью STEP. Связи с пропущенным телом недопустимы."""
    try:
        prepare_solid(solid, elevation)
    except ValueError:
        return False
    return True


def _openings(
    floor: CadBuilding3dFloorRead,
    props: Mapping[str, str | bool],
    walls: Sequence[ModelSolid],
    skipped: Counter[str],
) -> list[ModelSolid]:
    slug = _sheet_slug(floor)
    host_keys = {f"{slug}-{door.host_id}" for door in floor.doors if door.host_id is not None} | {
        f"{slug}-{lintel.host_id}" for lintel in floor.lintels if lintel.host_id is not None
    }
    hosts = {
        wall.key: wall
        for wall in walls
        if wall.key in host_keys
        and wall.kind in ("masonry", "frame_partition", "monolith_wall")
        and not wall.report_shape_volume
        and wall.resolution_source != "skill_assumption"
        and _valid_body(wall, floor.base_z_mm)
    }

    # Проём и перемычка обычно имеют один контур. Считаем пересечение один раз на этаж.
    @cache
    def host_overlap_ratio(host_key: str, shell: tuple[Point, ...]) -> float:
        """Доля площади самого контура в теле стены за вычетом её отверстий."""
        host = hosts[host_key]
        area = abs(_signed_area(shell))
        return overlap_mm2([host.shell, *host.holes], [shell]) / area if area > 0 else 0.0

    solids: list[ModelSolid] = []
    excluded: set[str] = set()
    for door in floor.doors:
        reason = door.excluded_reason
        if reason is not None or door.resolution_source == "skill_assumption":
            skipped[reason or "skill_assumption"] += 1
            excluded.add(door.opening_id)
            continue
        host = hosts.get(f"{slug}-{door.host_id}") if door.host_id is not None else None
        if host is None or max(host.z_bottom, door.z_bottom_mm) >= min(host.z_top, door.z_top_mm):
            skipped[REASON_OPENING_HOST_SPLIT] += 1
            continue
        opening = ModelSolid(
            key=f"{slug}-opening-{door.opening_id}",
            kind="opening",
            shell=_ring(door.shell),
            z_bottom=door.z_bottom_mm,
            z_top=door.z_top_mm,
            host_key=host.key,
            props=props,
            reference_only=True,
        )
        # Небольшой нахлёст на торец после округления не даёт выреза.
        if (
            not _valid_body(opening, floor.base_z_mm)
            or host_overlap_ratio(host.key, tuple(opening.shell)) < MIN_OPENING_HOST_OVERLAP_RATIO
        ):
            skipped[REASON_OPENING_HOST_SPLIT] += 1
            continue
        source = door.resolution_source
        if door.kind == "lift_door" and source in ("confirmed", "auto_parsed"):
            source = "rule_derived"
        filling = ModelSolid(
            key=f"{slug}-door-{door.opening_id}",
            kind=door.kind,
            # Когда CAD не дал контура полотна, габарит заполнения равен проёму.
            shell=_ring(door.leaf_shell) if door.leaf_shell is not None else opening.shell,
            z_bottom=opening.z_bottom,
            z_top=opening.z_top,
            fills_opening_key=opening.key,
            resolution_source=source,
            props={
                **props,
                "Mark": door.mark or "",
                "WidthMm": door.width_mm,
                "HeightMm": door.z_top_mm - door.z_bottom_mm,
                "DoorCategory": door.kind,
                "SwingDirection": door.swing_direction,
            },
            reference_only=True,
        )
        if not _valid_body(filling, floor.base_z_mm):
            skipped["no_gap"] += 1
            excluded.add(door.opening_id)
            continue
        solids.extend((opening, filling))

    for lintel in floor.lintels:
        host = hosts.get(f"{slug}-{lintel.host_id}") if lintel.host_id is not None else None
        if (
            lintel.opening_id in excluded
            or lintel.host_is_monolith
            or host is None
            or host.kind == "monolith_wall"
            or host.material == "monolith_concrete"
            or lintel.z_top_mm <= lintel.z_bottom_mm
        ):
            continue
        # Над вырезом сплошная стена уже содержит кладку. Отдельное тело нужно в разрыве.
        shell = _ring(lintel.shell)
        if host_overlap_ratio(host.key, tuple(shell)) >= MIN_LINTEL_HOST_OVERLAP_RATIO:
            skipped[REASON_LINTEL_IN_HOST_BODY] += 1
            continue
        solids.append(
            ModelSolid(
                key=f"{slug}-lintel-{lintel.opening_id}",
                kind="lintel",
                shell=shell,
                z_bottom=lintel.z_bottom_mm,
                z_top=lintel.z_top_mm,
                props=props,
                resolution_source=lintel.resolution_source,
                reference_only=True,
            )
        )
    return solids


def _xy(point: Sequence[float]) -> Point:
    x, y = point
    return x, y


def _stair_spec(
    floor: CadBuilding3dFloorRead, stair: CadBuilding3dStairRead
) -> cad_stairs_ifc.StairAssemblySpec:
    return cad_stairs_ifc.StairAssemblySpec(
        stair_id=stair.stair_id,
        building_key=floor.group_key,
        storey_key=f"z{floor.base_z_mm}",
        from_storey_key=stair.from_storey_key,
        to_storey_key=stair.to_storey_key,
        z_bottom_mm=stair.z_bottom_mm,
        z_top_mm=stair.z_top_mm,
        flights=tuple(
            cad_stairs_ifc.StairFlightSpec(
                flight_id=f.flight_id,
                role=f.role,
                start_xy_mm=_xy(f.start_xy_mm),
                end_xy_mm=_xy(f.end_xy_mm),
                z_bottom_mm=f.z_bottom_mm,
                z_top_mm=f.z_top_mm,
                width_mm=f.width_mm,
                riser_count=f.riser_count,
                tread_count=f.tread_count,
                thickness_mm=f.thickness_mm,
                inferred_step_indices=tuple(f.inferred_step_indices),
                resolution_source=f.resolution_source,
            )
            for f in stair.flights
        ),
        landings=tuple(
            cad_stairs_ifc.StairLandingSpec(
                landing_id=landing.landing_id,
                shell_mm=tuple(map(_xy, landing.shell_mm)),
                z_top_mm=landing.z_top_mm,
                thickness_mm=landing.thickness_mm,
                resolution_source=landing.resolution_source,
            )
            for landing in stair.landings
        ),
        slab_opening_verified=stair.slab_opening_verified,
        accepted=stair.accepted,
        resolution_source=stair.resolution_source,
        assumptions=tuple(stair.assumptions),
        rule_package_sha256=stair.rule_package_sha256,
    )


def _shaft_solid(shaft: CadBuilding3dLiftShaftRead, elevation: int) -> ModelSolid | None:
    bottom = elevation if shaft.z_bottom_mm is None else shaft.z_bottom_mm
    if (
        len(shaft.zone_shell) < 3
        or any(len(point) != 2 for point in shaft.zone_shell)
        or shaft.z_top_mm <= bottom
    ):
        return None
    solid = ModelSolid(
        key=shaft.shaft_id,
        kind="lift_shaft",
        shell=_ring(shaft.zone_shell),
        z_bottom=bottom,
        z_top=shaft.z_top_mm,
        reference_only=True,
        resolution_source=wall_resolution_source("shaft_enclosure", shaft.resolution_source),
        props={
            "ShaftId": shaft.shaft_id,
            "Continuous": shaft.continuous,
            "MissingSlabOpenings": json.dumps(shaft.missing_slab_openings, ensure_ascii=False),
            "PitElevationKnown": shaft.z_bottom_mm is not None,
            HEIGHT_ASSUMED_PROP: shaft.height_assumed,
            "EnclosingWallCount": len(shaft.enclosing_wall_ids),
            "LiftDoorCount": len(shaft.lift_door_ids),
        },
    )
    return solid if _valid_body(solid, elevation) else None


def _add_shafts(
    building: CadBuilding3dRead,
    storeys: dict[str, dict[int, list[ModelSolid]]],
    excluded: set[tuple[str, int]],
    skipped: list[SkippedItem],
) -> None:
    """Шахта принадлежит нижнему этажу. Все её этажи должны пройти отбор видов."""
    floors = building.floors
    # По ссылке на этаж нельзя отличить неодобренную часть плана от одобренной на том же Z.
    single_group = len({f.group_key for f in floors}) == 1
    by_key: dict[str, CadBuilding3dFloorRead] = {}
    for floor in floors:
        if not floor.elevation_known or (floor.group_key, floor.base_z_mm) in excluded:
            continue
        by_key[storey_key(floor.group_key, floor.base_z_mm)] = floor
        if single_group:
            by_key[f"z{floor.base_z_mm}"] = floor
    for shaft in building.lift_shafts:
        keys = shaft.storey_keys
        if not keys and floors:
            keys = [storey_key(floors[0].group_key, floors[0].base_z_mm)]
        parts = [by_key[k] for k in keys if k in by_key]
        if len(parts) != len(keys) or len({f.group_key for f in parts}) != 1:
            skipped.append(SkippedItem("", shaft.shaft_id, "shaft_storey_unavailable"))
            continue
        floor = min(parts, key=lambda f: f.base_z_mm)
        solid = _shaft_solid(shaft, floor.base_z_mm)
        if solid is None:
            skipped.append(SkippedItem(floor.group_label, floor.label, "shaft_invalid"))
        else:
            storeys[floor.group_key][floor.base_z_mm].append(solid)


def facades_enabled(flags: Mapping[str, bool]) -> bool:
    """Флаги пространства для отбора панелей и записи Reference View (ADR-0082)."""
    base = ("cad.export", "cad.ifc_export", "cad.ifc_reference_view")
    return all(flags.get(k, False) for k in (*base, "cad.facades_v2", "cad.ifc_facades"))


def plan_model(
    building: CadBuilding3dRead,
    approvals: Mapping[SheetKey, ViewApproval],
    axes: Mapping[str, Sequence[ObjectBaseCoordinationAxis]] | None = None,
    *,
    include_ar_elements: bool = False,
    include_facades: bool = False,
    facade_panels: Sequence[FacadePanelSolid] = (),
    include_assumptions_draft: bool = False,
    draft_thickness_mm: float | None = None,
) -> ModelPlan:
    """Здания и этажи для IFC. `approvals` - действующие одобрения видов человеком.

    `axes` - общая сетка по ключу здания, та же, что в координационном файле базы.
    """
    groups = {group.key: group for group in building.groups}
    # Из общего плана «Здание» уже убрало конструкции и целые части плиты, стоящие на листах частей.
    # Часть, стоящая там не целиком (`slab_left`), и участки уровней остаются во весь контур:
    # тела наложились бы на плиты частей. Адресов у контуров нет, поэтому плита листа не пишется.
    shared: set[SheetKey] = set()
    # Плита листа целиком стоит на листах частей: в файле её нет, но и не потеряна.
    moved: set[SheetKey] = set()
    for sheet in building.reduced_sheets:
        key = (sheet.job_id, sheet.page_index, sheet.view)
        if any(left < 1.0 for left in sheet.slab_left.values()):
            shared.add(key)
        if any(_is_slab(item) for item in sheet.excluded_ids):
            moved.add(key)
    skipped: list[SkippedItem] = []
    # Планы частей этажа на одной отметке - один этаж здания.
    storeys: dict[str, dict[int, list[ModelSolid]]] = defaultdict(lambda: defaultdict(list))
    labels: dict[tuple[str, int], str] = {}
    excluded_storeys: set[tuple[str, int]] = set()
    exported = 0
    plain_slab = False
    recalculated = 0
    stair_notes: list[str] = []
    complete = not include_assumptions_draft
    for floor in building.floors:
        group = groups.get(floor.group_key)
        approval = approvals.get(sheet_key(floor))
        reason: str | None = None
        if approval is None:
            reason = REASON_NOT_APPROVED
        elif approval.open_remarks:
            reason = REASON_REMARKS
        elif not floor.elevation_known:
            reason = REASON_NO_ELEVATION
        elif floor.alignment == "none" and (group is None or group.floor_count > 1):
            reason = REASON_NOT_ALIGNED
        elif len(groups) > 1 and (group is None or group.placement == "none"):
            reason = REASON_NOT_PLACED
        if approval is None or reason is not None:
            skipped.append(SkippedItem(floor.group_label, floor.label, reason or ""))
            if (
                include_facades or (include_ar_elements and building.lift_shafts)
            ) and floor.elevation_known:
                excluded_storeys.add((floor.group_key, floor.base_z_mm))
            continue
        props = _props(floor, approval)
        sheet_id = sheet_key(floor)
        slab_shared = sheet_id in shared or (sheet_id in moved and bool(floor.levels))
        slabs = [] if slab_shared else _slabs(floor, props)
        elements, omissions = _walls(floor, props, include_ar_elements=include_ar_elements)
        if include_ar_elements and (floor.doors or floor.lintels):
            elements.extend(_openings(floor, props, elements, omissions))
        if include_ar_elements or include_assumptions_draft:
            for stair in floor.stairs:
                try:
                    result = cad_stairs_ifc.build_stair_solids(
                        _stair_spec(floor, stair),
                        draft_mode=include_assumptions_draft,
                        draft_thickness_mm=(
                            draft_thickness_mm if include_assumptions_draft else None
                        ),
                    )
                except ValueError as error:
                    omissions[f"stair_invalid:{stair.stair_id}: {error}"] += 1
                    continue
                omissions.update(result.skipped_reasons)
                complete = complete and result.complete
                stair_notes.extend(f"{stair.stair_id}: {note}" for note in result.warnings)
                elements.extend(
                    replace(solid, props={**props, **solid.props}, reference_only=True)
                    for solid in result.solids
                )
        if slab_shared:
            skipped.append(SkippedItem(floor.group_label, floor.label, REASON_SLAB_SHARED))
        elif not slabs and sheet_id not in moved:
            skipped.append(SkippedItem(floor.group_label, floor.label, REASON_SLAB_BBOX))
        skipped.extend(
            SkippedItem(floor.group_label, floor.label, why, count)
            for why, count in omissions.items()
        )
        plain_slab = plain_slab or (bool(slabs) and not floor.levels)
        storeys[floor.group_key][floor.base_z_mm].extend([*slabs, *elements])
        labels.setdefault((floor.group_key, floor.base_z_mm), floor.label)
        exported += 1
        recalculated += approval.walls_newer
    if include_ar_elements and building.lift_shafts:
        _add_shafts(building, storeys, excluded_storeys, skipped)
    panels: dict[tuple[str, int], list[FacadePanelSolid]] = defaultdict(list)
    if include_facades:
        if isinstance(facade_panels, FacadePanels):
            skipped.extend(SkippedItem(*item) for item in facade_panels.skipped)
        approved = labels.keys() - excluded_storeys
        for panel in facade_panels:
            group_id = panel.binding.group_key
            if not panel.accepted or group_id is None:
                continue
            if any((group_id, z) not in approved for z in panel.storeys):
                skipped.append(
                    SkippedItem(group_id, panel.element.element_id, "facade_storey_unavailable")
                )
                continue
            try:
                _ = panel.prepared
            except FacadeGeometryError as error:
                skipped.append(SkippedItem(group_id, panel.element.element_id, str(error)))
                continue
            complete = complete and panel.detail.complete
            panels[group_id, min(panel.storeys)].append(panel)
    buildings = tuple(
        ModelBuilding(
            key=key,
            label=groups[key].label if key in groups else key,
            axes=tuple((axes or {}).get(key, ())),
            storeys=tuple(
                ModelStorey(
                    key=f"z{elevation}",
                    label=labels[(key, elevation)],
                    elevation_mm=elevation,
                    solids=tuple(solids),
                    facades=tuple(panels.get((key, elevation), ())),
                )
                for elevation, solids in sorted(levels.items())
            ),
        )
        for key, levels in storeys.items()
    )
    notes = ["Окна в файл пока не входят." if include_ar_elements else NOTE_OPENINGS]
    if panels:
        notes = [] if include_ar_elements else ["Двери и перемычки в файл пока не входят."]
    notes.extend(stair_notes)
    if plain_slab:
        notes.insert(0, NOTE_SLAB_HOLES)
    if recalculated:
        notes.append(
            f"Этажей, где конструкции пересчитаны после одобрения вида: {recalculated}. "
            "Их состав человек отдельно не подтверждал."
        )
    return ModelPlan(
        buildings=buildings,
        skipped=tuple(skipped),
        notes=tuple(notes),
        floors_total=len(building.floors),
        floors_exported=exported,
        complete=complete and not skipped,
        is_draft=include_assumptions_draft,
    )
