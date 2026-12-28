"""Координационный файл выпуска базы объекта: общая сетка осей и этажи здания.

ADR-0051, дополнение 2026-11-18. Источник — то, что уже лежит в выпуске: оси каждого вида
(`axes.json`, мм кадра вида, приняты движком) и размещение этажа в здании (`building.json`:
`p = R(rotation_deg) · p_вида + offset_mm`, отметка `base_z_mm`). Ничего не распознаём заново:
этажи группы уже совмещены «Зданием» по общим осям, здесь их оси переводятся в систему здания
и сводятся по подписи. Расхождение одной оси между этажами - качество совмещения, оно пишется
в файл и в сомнения.

Два файла в корне ZIP:
- `coordination.json` — `quantor.object_base.coordination.v1`: по группам (корпус/секция) оси
  линиями в мм системы здания и этажи с отметками;
- `coordination.ifc` — то же в IFC4 (мм): участок, здание на группу, этажи на отметках,
  `IfcGrid` на каждом этаже. Пишется текстом STEP без ifcopenshell: в образе API тяжёлых
  зависимостей нет (ADR-0035).
"""

from __future__ import annotations

import io
import math
import statistics
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from app.contracts.tender_exchange import (
    ObjectBaseAxis,
    ObjectBaseCoordination,
    ObjectBaseCoordinationAxis,
    ObjectBaseCoordinationGroup,
    ObjectBaseCoordinationStorey,
)
from app.services.ifc_grid import add_grid
from app.services.ifc_step import StepWriter, ifc_guid, real, step_text

# Две подписи одной оси на разных этажах после совмещения расходятся больше - сомнение: совмещение
# «Здания»
# допускает до ширины линии, 50 мм уже видно на плане 1:100.
SPREAD_DOUBT_MM = 50.0


@dataclass(frozen=True)
class CoordinationFloor:
    """Один вид выпуска: что о нём нужно координационному файлу."""

    view_key: str
    label: str
    group_key: str
    group_label: str
    base_z_mm: int
    floor_height_mm: int
    offset_mm: tuple[float, float]
    rotation_deg: float
    alignment: str
    axes: Sequence[ObjectBaseAxis]
    # Отметка известна (`base_z_mm` из листа); неизвестная хранится 0 и не должна сливаться с 0.000.
    elevation_known: bool = True
    # Оси под углом к листу (cad_walls v1.19): подпись, точка и направление в мм кадра вида.
    oblique: Sequence[tuple[str, tuple[float, float], tuple[float, float]]] = ()


@dataclass
class _Line:
    point: tuple[float, float]
    direction: tuple[float, float]
    view_key: str


@dataclass
class _GroupAcc:
    label: str
    floors: list[CoordinationFloor] = field(default_factory=list)


def _rotate(x: float, y: float, degrees: float) -> tuple[float, float]:
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    return c * x - s * y, s * x + c * y


def _axis_line(axis: ObjectBaseAxis, floor: CoordinationFloor) -> _Line:
    """Ось вида линией в системе здания: вертикальная - x = pos, горизонтальная - y = pos (мм кадра
    вида).
    """
    if axis.orient == "vertical":
        point, direction = (float(axis.pos_mm), 0.0), (0.0, 1.0)
    else:
        point, direction = (0.0, float(axis.pos_mm)), (1.0, 0.0)
    px, py = _rotate(*point, floor.rotation_deg)
    dx, dy = _rotate(*direction, floor.rotation_deg)
    return _Line((px + floor.offset_mm[0], py + floor.offset_mm[1]), (dx, dy), floor.view_key)


def _oblique_line(
    point: tuple[float, float], direction: tuple[float, float], floor: CoordinationFloor
) -> _Line:
    """Ось под углом к листу линией в системе здания: тот же поворот и сдвиг этажа."""
    px, py = _rotate(*point, floor.rotation_deg)
    dx, dy = _rotate(*direction, floor.rotation_deg)
    return _Line((px + floor.offset_mm[0], py + floor.offset_mm[1]), (dx, dy), floor.view_key)


def _merge(lines: Sequence[_Line], reference_view: str | None) -> tuple[_Line, float]:
    """Сводная линия оси и разброс (мм поперёк оси) между этажами.

    Направление берётся у эталонного этажа группы (по нему «Здание» совмещало остальные), положение
    поперёк - медиана по этажам: один плохо совмещённый лист не сдвигает сетку.
    """
    ref = next((line for line in lines if line.view_key == reference_view), lines[0])
    dx, dy = ref.direction
    nx, ny = -dy, dx
    offsets = [nx * line.point[0] + ny * line.point[1] for line in lines]
    middle = statistics.median(offsets)
    along = dx * ref.point[0] + dy * ref.point[1]
    point = (nx * middle + dx * along, ny * middle + dy * along)
    return _Line(point, (dx, dy), ref.view_key), max(offsets) - min(offsets)


def _parallel(a: _Line, b: _Line) -> bool:
    """Направления совпадают или противоположны (лист повёрнут на 180°) - одна ось."""
    return abs(a.direction[0] * b.direction[1] - a.direction[1] * b.direction[0]) < 0.05


def _aligned_with(line: _Line, ref: _Line) -> _Line:
    """Линия в том же направлении, что эталон (противоположное направление разворачивается)."""
    dot = line.direction[0] * ref.direction[0] + line.direction[1] * ref.direction[1]
    if dot >= 0:
        return line
    return _Line(line.point, (-line.direction[0], -line.direction[1]), line.view_key)


def _label_order(label: str) -> tuple[int, int, str]:
    """Цифровые оси по числу, буквенные - по русскому алфавиту осей (без Ё, З, Й, О, Х, Ъ, Ы, Ь)."""
    if label.isdigit():
        return 0, int(label), label
    alphabet = "АБВГДЕЖИКЛМНПРСТУФЦЧШЭЮЯ"
    head = label[:1].upper()
    return 1, alphabet.index(head) if head in alphabet else len(alphabet), label


def build_coordination(floors: Iterable[CoordinationFloor]) -> ObjectBaseCoordination:
    """Сетка осей и этажи по группам здания из видов выпуска."""
    groups: dict[str, _GroupAcc] = {}
    for floor in floors:
        groups.setdefault(floor.group_key, _GroupAcc(label=floor.group_label)).floors.append(floor)
    doubts: list[str] = []
    out: list[ObjectBaseCoordinationGroup] = []
    for group_key, acc in groups.items():
        placed = [f for f in acc.floors if f.alignment != "none"]
        for f in acc.floors:
            if f.alignment == "none":
                doubts.append(
                    f"{acc.label}: вид «{f.label}» не совмещён с остальными этажами - "
                    "его оси в сетку не вошли"
                )
        reference = next((f.view_key for f in placed if f.alignment == "reference"), None)
        # Ось сводится по подписи и направлению в здании, а не по тому, как она нарисована на
        # своём листе: лист, повёрнутый на 90°, рисует вертикальную ось горизонтальной.
        lines: dict[tuple[str, str], list[_Line]] = {}
        families: dict[str, list[tuple[str, _Line]]] = {}
        ordered = sorted(placed, key=lambda f: f.view_key != reference)
        for f in ordered:
            entries = [(a.label, a.orient, _axis_line(a, f)) for a in f.axes] + [
                (label, "oblique", _oblique_line(point, direction, f))
                for label, point, direction in f.oblique
            ]
            for label, orient, line in entries:
                known = families.setdefault(label, [])
                match = next((fam for fam, ref in known if _parallel(line, ref)), None)
                if match is None:
                    match = orient if not known else f"{orient}#{len(known)}"
                    if known:
                        doubts.append(
                            f"{acc.label}: ось {label} на виде «{f.label}» "
                            "идёт поперёк той же оси "
                            "на других этажах - проверьте подписи или совмещение"
                        )
                    known.append((match, line))
                ref_line = next(ref for fam, ref in known if fam == match)
                lines.setdefault((match, label), []).append(_aligned_with(line, ref_line))
        floors_with_axes = sum(1 for f in placed if f.axes or f.oblique)
        axes_out: list[ObjectBaseCoordinationAxis] = []
        for (_family, label), group_lines in sorted(
            lines.items(), key=lambda kv: (kv[0][0] != "vertical", _label_order(kv[0][1]))
        ):
            merged, spread = _merge(group_lines, reference)
            if spread > SPREAD_DOUBT_MM:
                doubts.append(
                    f"{acc.label}: ось {label} расходится между этажами на {round(spread)} мм"
                )
            if floors_with_axes >= 4 and len(group_lines) * 2 < floors_with_axes:
                doubts.append(
                    f"{acc.label}: ось {label} найдена только на {len(group_lines)} из "
                    f"{floors_with_axes} этажей"
                )
            axes_out.append(
                ObjectBaseCoordinationAxis(
                    label=label,
                    # Семья оси - по направлению в здании (IFC: U вертикальные, V горизонтальные).
                    orient=(
                        "vertical"
                        if abs(merged.direction[1]) >= abs(merged.direction[0])
                        else "horizontal"
                    ),
                    point_mm=[round(merged.point[0]), round(merged.point[1])],
                    direction=[round(merged.direction[0], 6), round(merged.direction[1], 6)],
                    views=len(group_lines),
                    spread_mm=round(spread),
                )
            )
        if not axes_out:
            doubts.append(f"{acc.label}: оси не найдены ни на одном этаже - сетки нет")
        storeys: dict[tuple[bool, int, str], ObjectBaseCoordinationStorey] = {}
        for f in sorted(acc.floors, key=lambda f: (not f.elevation_known, f.base_z_mm)):
            # Неизвестная отметка - свой этаж с пометкой, а не «этаж на 0.000».
            key = (True, f.base_z_mm, "") if f.elevation_known else (False, 0, f.view_key)
            row = storeys.get(key)
            if row is None:
                storeys[key] = ObjectBaseCoordinationStorey(
                    label=f.label,
                    base_z_mm=f.base_z_mm,
                    floor_height_mm=f.floor_height_mm,
                    elevation_known=f.elevation_known,
                    view_keys=[f.view_key],
                )
                if not f.elevation_known:
                    doubts.append(
                        f"{acc.label}: у вида «{f.label}» отметка не найдена - "
                        "этаж без отметки, в IFC не вошёл"
                    )
            else:
                row.view_keys.append(f.view_key)
        out.append(
            ObjectBaseCoordinationGroup(
                group_key=group_key,
                group_label=acc.label,
                axes=axes_out,
                storeys=list(storeys.values()),
            )
        )
    return ObjectBaseCoordination(
        schema_name="quantor.object_base.coordination.v1",
        units="mm",
        frame="building_mm",
        groups=out,
        doubts=doubts,
    )


# ------------------------------------------------------------------------------------------- IFC


def coordination_ifc(
    coordination: ObjectBaseCoordination,
    *,
    project_name: str,
    release_id: uuid.UUID,
    moment: datetime,
) -> bytes:
    """`coordination.ifc`: IFC4, мм. GlobalId - из id выпуска: тот же выпуск, те же id."""
    out = io.BytesIO()
    step = StepWriter(out, name="coordination.ifc", moment=moment)
    counter = iter(range(1, 1_000_000))

    def guid() -> str:
        return "'" + ifc_guid(uuid.uuid5(release_id, f"coordination-{next(counter)}")) + "'"

    length = step.add("IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.)")
    angle = step.add("IFCSIUNIT(*,.PLANEANGLEUNIT.,$,.RADIAN.)")
    units = step.add(f"IFCUNITASSIGNMENT(({length},{angle}))")
    world_origin = step.add("IFCCARTESIANPOINT((0.,0.,0.))")
    world = step.add(f"IFCAXIS2PLACEMENT3D({world_origin},$,$)")
    context = step.add(f"IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-05,{world},$)")
    axis_context = step.add(
        f"IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Axis','Model',*,*,*,*,{context},$,.GRAPH_VIEW.,$)"
    )
    project = step.add(
        f"IFCPROJECT({guid()},$,{step_text(project_name)},"
        f"{step_text('Координационный файл: сетка осей и этажи')},$,$,$,({context}),{units})"
    )
    site_place = step.add(f"IFCLOCALPLACEMENT($,{world})")
    site = step.add(
        f"IFCSITE({guid()},$,{step_text('Участок')},$,$,{site_place},$,$,.ELEMENT.,$,$,$,$,$)"
    )
    step.add(f"IFCRELAGGREGATES({guid()},$,$,$,{project},({site}))")
    buildings: list[str] = []
    for group in coordination.groups:
        building_place = step.placement(0.0, site_place)
        building = step.add(
            f"IFCBUILDING({guid()},$,{step_text(group.group_label or 'Здание')},$,$,"
            f"{building_place},$,$,.ELEMENT.,$,$,$)"
        )
        buildings.append(building)
        storeys: list[str] = []
        for storey in group.storeys:
            if not storey.elevation_known:
                continue
            storey_place = step.placement(storey.base_z_mm, building_place)
            storey_ref = step.add(
                f"IFCBUILDINGSTOREY({guid()},$,{step_text(storey.label)},$,$,{storey_place},$,$,"
                f".ELEMENT.,{real(storey.base_z_mm)})"
            )
            storeys.append(storey_ref)
            add_grid(step, group.axes, storey_place, storey_ref, axis_context, guid)
        if storeys:
            step.add(f"IFCRELAGGREGATES({guid()},$,$,$,{building},({','.join(storeys)}))")
    if buildings:
        step.add(f"IFCRELAGGREGATES({guid()},$,$,$,{site},({','.join(buildings)}))")
    step.close()
    return out.getvalue()
