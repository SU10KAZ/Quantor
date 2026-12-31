"""Сохранённая сверка АР и КР. Только исполнитель вызывает build_clash_report_payload."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad import CadFrameRead
from app.contracts.cad_building3d import CadBuilding3dFloorRead, CadBuilding3dRead
from app.contracts.cad_clashes import (
    ClashInputSnapshotRead,
    ClashReportRead,
    FloorElements,
    Opening,
    Shaft,
    Stair,
)
from app.contracts.cad_clashes import ClashType as Kind
from app.domain import JobType
from app.models import (
    CadConstructionProps,
    CadSectionLevel,
    CadSlabHoleDecision,
    CadZone,
    DocQuestionAnswer,
    Document,
    DocumentRevision,
    Job,
    Project,
)
from app.models.cad_facade_view import CadFacadeView
from app.services import cad_building3d as b3d
from app.services import cad_building3d_assembly, monolith_report, stored_report
from app.services.cad_building3d_shafts import storey_key
from app.services.cad_clash_detect import detect_clashes
from app.services.cad_clash_detect_ar import has_area
from app.services.cad_site_cores import transform_point
from app.services.monolith_pairs import ArFloor, KrView
from app.services.plan_raster import PlanSizeError, Point, Shape, fill
from app.storage.base import ObjectStorage, StorageUnavailableError

STORED_VERSION: Final = 1
current_moment = stored_report.current_moment


class _Stored(BaseModel):
    version: Literal[1]
    computed_at: datetime | None
    inputs: list[int]
    report: ClashReportRead


def storage_key(project: Project) -> str:
    return f"workspaces/{project.workspace_id}/projects/{project.id}/cad-clashes/latest.json"


def serialize_report(report: ClashReportRead) -> bytes:
    stored = _Stored(
        version=STORED_VERSION,
        computed_at=report.computed_at,
        inputs=report.inputs.input_counts,
        report=report,
    )
    return stored.model_dump_json().encode()


def deserialize_report(data: bytes) -> ClashReportRead | None:
    try:
        stored = _Stored.model_validate_json(data)
    except ValidationError:
        return None
    report = stored.report
    if stored.inputs != report.inputs.input_counts or stored.computed_at != report.computed_at:
        return None
    return report


async def save(
    storage: ObjectStorage,
    project: Project,
    report: ClashReportRead,
    *,
    computed_at: datetime | None = None,
    inputs: list[int] | None = None,
) -> None:
    """Вызывать после проверки аренды задания, с отметкой и счётчиками начала чтения."""
    if report.project_id != project.id:
        raise ValueError("Отчёт принадлежит другому проекту")
    snapshot = report.inputs
    if inputs is not None:
        snapshot = snapshot.model_copy(update={"input_counts": inputs})
    payload = report.model_copy(
        update={
            "computed_at": computed_at or report.computed_at,
            "inputs": snapshot,
            "stale": False,
        }
    )
    if payload.computed_at is None:
        raise ValueError("Нет времени начала сверки")
    await stored_report.write_json(
        storage,
        project,
        storage_key(project),
        serialize_report(payload),
        filename="cad-clashes.json",
    )


async def load(storage: ObjectStorage, project: Project) -> ClashReportRead | None:
    data = await stored_report.read_json(storage, storage_key(project))
    report = deserialize_report(data) if data is not None else None
    return report if report and report.project_id == project.id else None


def is_stale(
    stored: ClashReportRead, current_inputs: Sequence[int] | ClashInputSnapshotRead
) -> bool:
    if isinstance(current_inputs, ClashInputSnapshotRead):
        return stored.inputs != current_inputs
    return stored.inputs.input_counts != list(current_inputs)


def _extra_inputs(project_id: UUID) -> list[stored_report.Input]:
    """Сведения об отверстиях и высотах, которых нет в сверке монолита."""
    revisions = (
        select(DocumentRevision.id)
        .join(Document, Document.id == DocumentRevision.document_id)
        .where(Document.project_id == project_id)
    )
    return [
        (CadSlabHoleDecision.updated_at, CadSlabHoleDecision.project_id == project_id),
        (CadSectionLevel.decided_at, CadSectionLevel.project_id == project_id),
        (CadConstructionProps.updated_at, CadConstructionProps.revision_id.in_(revisions)),
        (CadZone.updated_at, CadZone.project_id == project_id),
        (CadFacadeView.decided_at, CadFacadeView.project_id == project_id),
        (DocQuestionAnswer.confirmed_at, DocQuestionAnswer.project_id == project_id),
    ]


async def input_counts(session: AsyncSession, project_id: UUID) -> list[int]:
    return await stored_report.input_counts(
        session, [*monolith_report._inputs(project_id), *_extra_inputs(project_id)]
    )


async def changed_after(session: AsyncSession, project_id: UUID, moment: datetime) -> bool:
    if await monolith_report.changed_after(session, project_id, moment):
        return True
    return await stored_report.changed_after(
        session,
        project_id,
        moment,
        inputs=_extra_inputs(project_id),
        jobs=Job.job_type.in_((JobType.CAD_FACADES, JobType.CAD_ZONES)),
    )


async def view(
    session: AsyncSession, storage: ObjectStorage, project: Project
) -> ClashReportRead | None:
    """Чтение для API. До первого расчёта отчёта нет."""
    report = await load(storage, project)
    if report is None or report.computed_at is None:
        return None
    stale = await changed_after(session, project.id, report.computed_at)
    stale = stale or is_stale(report, await input_counts(session, project.id))
    return report.model_copy(update={"stale": stale})


def _projection(
    floor: CadBuilding3dFloorRead, frame: CadFrameRead
) -> Callable[[Point], Point | None] | None:
    scale, origin = frame.mm_per_pdf_point, frame.origin_pt
    if not frame.confirmed or scale is None or scale <= 0 or origin is None:
        return None
    dx, dy = floor.offset_mm
    angle = -floor.rotation_deg

    def project(point: Point) -> Point:
        x, y = transform_point(point[0] - dx, point[1] - dy, angle, 0, 0)
        return origin[0] + x / scale, origin[1] - y / scale

    return project


def _shape(shell: Sequence[Sequence[float]]) -> Shape:
    return [[(p[0], p[1]) for p in shell]] if all(len(p) == 2 for p in shell) else []


def _stairs(
    building: CadBuilding3dRead, key: str, skipped: list[tuple[Kind, str]]
) -> tuple[Stair, ...]:
    # Марш входит в вырез верхнего этажа. Высота прохода по одному контуру неизвестна.
    kind = Kind.STAIR_OPENING_MISMATCH
    result: list[Stair] = []
    for floor in building.floors:
        for stair in floor.stairs:
            if stair.to_storey_key != key:
                continue
            if not stair.accepted or not (stair.flights or stair.landings):
                skipped.append((kind, f"Лестница {stair.stair_id} не принята или без контуров"))
                continue
            for landing in stair.landings:
                shape = _shape(landing.shell_mm)
                if has_area(shape):
                    result.append(Stair(shape))
                else:
                    skipped.append((kind, f"Нет площади площадки {landing.landing_id}"))
            for flight in stair.flights:
                if len(flight.start_xy_mm) != 2 or len(flight.end_xy_mm) != 2:
                    skipped.append((kind, f"Нет координат марша {flight.flight_id}"))
                    continue
                x, y = flight.start_xy_mm
                u, v = flight.end_xy_mm
                length = math.hypot(u - x, v - y)
                width = flight.width_mm
                if not all(math.isfinite(d) and d > 0 for d in (length, width)):
                    skipped.append((kind, f"Не определены размеры марша {flight.flight_id}"))
                    continue
                k = width / (2 * length)
                a, b = (y - v) * k, (u - x) * k
                ring = [(x + a, y + b), (u + a, v + b), (u - a, v - b), (x - a, y - b)]
                result.append(Stair([ring]))
    return tuple(result)


def _elements(building: CadBuilding3dRead, floor: CadBuilding3dFloorRead) -> FloorElements:
    key = storey_key(floor.group_key, floor.base_z_mm)
    skipped: list[tuple[Kind, str]] = []
    levels = Kind.OPENING_LEVEL_MISMATCH
    openings = []
    for door in floor.doors:
        shape = _shape(door.shell)
        if door.excluded_reason not in (None, "height_missing") or not has_area(shape):
            detail = f"Дверь {door.opening_id} исключена или без контура"
            for kind in (Kind.DOOR_IN_KR_CONCRETE, Kind.DOOR_OPENING_MISMATCH, levels):
                skipped.append((kind, detail))
            continue
        known = door.excluded_reason is None and door.resolution_source != "skill_assumption"
        height = door.opening_height_mm if known else None
        sill = floor.opening_floor_z_mm
        openings.append(
            Opening(
                shape,
                door.width_mm,
                height,
                sill,
                sill + height if sill is not None and height is not None else None,
            )
        )
    for window in floor.windows or ():
        shape = _shape(window.shell)
        if not window.accepted or not has_area(shape):
            skipped.append((levels, f"Окно {window.opening_id} не принято или без контура"))
            continue
        openings.append(
            Opening(
                shape,
                sill_mm=window.glass_z_bottom_mm,
                head_mm=window.glass_z_top_mm,
                door=False,
            )
        )
    shafts = []
    candidates = [s for s in building.lift_shafts if key in s.storey_keys]
    holes = (_shape(ring) for ring in floor.slab_holes)
    cutouts = [(hole, fill([hole])) for hole in holes if has_area(hole)] if candidates else []
    for shaft in candidates:
        zone = _shape(shaft.zone_shell)
        # Общий контур шахты не доказывает одинаковость сечений на всех этажах.
        reference = fill([zone]) if has_area(zone) else None
        matches = [
            hole for hole, mask in cutouts if reference is not None and reference.common(mask).rows
        ]
        gap = f"{floor.group_key}:gap:z{floor.base_z_mm}.."
        missing = tuple(m for m in shaft.missing_slab_openings if m == key or m.startswith(gap))
        if reference is None or len(matches) > 1 or (not matches and key not in missing):
            if len(matches) > 1:
                detail = f"Несколько вырезов АР у шахты {shaft.shaft_id}"
            else:
                detail = f"Нет сечения шахты {shaft.shaft_id} с ненулевой площадью"
            for kind in (Kind.SHAFT_BLOCKED_BY_SLAB, Kind.SHAFT_VERTICAL_DISCONTINUITY):
                skipped.append((kind, detail))
            for marker in missing:
                if marker.startswith(gap):
                    text = f"Пропущен этаж АР у шахты {shaft.shaft_id} ({marker})"
                    skipped.append((Kind.SHAFT_VERTICAL_DISCONTINUITY, text))
            continue
        shafts.append(Shaft(shaft.shaft_id, matches[0] if matches else zone, missing))
    stairs = _stairs(building, key, skipped)
    return FloorElements(
        openings=tuple(openings),
        shafts=tuple(shafts),
        stairs=stairs,
        masonry_mm=tuple(w.thickness_nominal_mm for w in floor.walls or () if w.kind == "masonry"),
        skipped=tuple(skipped),
    )


async def _ar_inputs(
    storage: ObjectStorage,
    assembly: cad_building3d_assembly.Assembly,
    floors: list[ArFloor],
) -> dict[str, FloorElements]:
    gate = asyncio.Semaphore(b3d.READ_CONCURRENCY)
    frames: dict[str, CadFrameRead] = {}
    elements: dict[str, FloorElements] = {}
    for index, ar in enumerate(floors):
        floor = assembly.building.floors[int(ar.key)]
        if ar.sheet.key not in frames:
            ref, _ = assembly.sheets[floor.revision_id, floor.page_index, floor.view]
            frame, ok = await b3d._read_frame(storage, ref, gate)
            if not ok:
                raise StorageUnavailableError("Кадр листа АР не прочитан")
            frames[ar.sheet.key] = frame
        project = _projection(floor, frames[ar.sheet.key])
        floors[index] = replace(ar, sheet=replace(ar.sheet, to_sheet_pt=project))
        try:
            elements[ar.key] = await asyncio.to_thread(_elements, assembly.building, floor)
        except PlanSizeError:
            elements[ar.key] = FloorElements(invalid_extent=True)
    return elements


@dataclass(frozen=True, slots=True)
class ClashInputs:
    """Снимок задания до расчёта. Ключ этажа — индекс в той же сборке «Здания»."""

    project_id: UUID
    started: datetime
    counts: Sequence[int]
    assembly: cad_building3d_assembly.Assembly
    floors: Sequence[ArFloor]
    views: Sequence[KrView]
    unread_volumes: Sequence[str] = ()
    notes: Sequence[str] = ()


async def build_clash_report_payload(
    storage: ObjectStorage,
    inputs: ClashInputs,
    *,
    track_c: Mapping[str, FloorElements] | None = None,
) -> ClashReportRead:
    """Исполнитель передаёт планы и виды без решения о выборе источника монолита."""
    if any(item.storage_failed for _, item in inputs.assembly.sheets.values()):
        raise StorageUnavailableError("Лист АР не прочитан")
    floors = list(inputs.floors)
    elements = await _ar_inputs(storage, inputs.assembly, floors)
    # Дополнительные сведения КР не должны стирать двери и шахты из «Здания».
    for key, extra in (track_c or {}).items():
        if key in elements:
            built = elements[key]
            elements[key] = replace(
                extra,
                openings=extra.openings or built.openings,
                shafts=extra.shafts or built.shafts,
                stairs=extra.stairs or built.stairs,
                masonry_mm=extra.masonry_mm or built.masonry_mm,
                invalid_extent=extra.invalid_extent or built.invalid_extent,
                skipped=built.skipped + extra.skipped,
            )
    report = await asyncio.to_thread(
        detect_clashes,
        inputs.project_id,
        floors,
        inputs.views,
        track_c=elements,
        unread_volumes=inputs.unread_volumes,
    )
    report.computed_at = inputs.started
    report.inputs.input_counts = list(inputs.counts)
    report.notes = list(inputs.notes)
    return report
