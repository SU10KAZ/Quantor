"""Модель здания Quantor в IFC4 (ADR-0071): тела конструкций по зданиям и этажам.

Чистый модуль: на входе готовые тела в мм системы здания, файл пишется в переданный поток. Откуда
взяты тела и что из них принято человеком, решает вызывающий. Каркас (участок, здание, этаж) - тот
же, что у `coordination.ifc`, запись - `ifc_step`.

В режиме сверки КР записывается геометрический объём профиля с источником.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import IO, Final

from app.contracts.tender_exchange import ObjectBaseCoordinationAxis
from app.services.ifc_grid import add_grid
from app.services.ifc_step import IFC_GUID_CHARS, StepWriter, ifc_guid, real, step_text

# Версия таблицы соответствия видов конструкций классам IFC: попадает в свойства элемента.
CLASS_MAP_VERSION: Final = "quantor.ifc_classes.v1"
IFC_NAME: Final = "model.ifc"
DEFAULT_DESCRIPTION: Final = "Модель здания Quantor"
PSET_NAME: Final = "Quantor_Source"
# Тоньше не выдавливаем: нулевое тело сторонние программы считают ошибкой файла.
MIN_DEPTH_MM: Final = 1.0
MIN_RING_POINTS: Final = 3

Point = tuple[float, float]
Ring = Sequence[Point]


@dataclass(frozen=True)
class IfcClass:
    """Класс IFC, предопределённый тип и подпись вида для имени элемента."""

    entity: str
    predefined: str
    label: str


CLASS_MAP: Final[Mapping[str, IfcClass]] = {
    "masonry": IfcClass("IFCWALL", ".SOLIDWALL.", "Кладка"),
    "monolith_wall": IfcClass("IFCWALL", ".SOLIDWALL.", "Монолитная стена"),
    "monolith_pylon": IfcClass("IFCCOLUMN", ".COLUMN.", "Пилон"),
    "monolith_column": IfcClass("IFCCOLUMN", ".COLUMN.", "Колонна"),
    "frame_partition": IfcClass("IFCWALL", ".PARTITIONING.", "Каркасная перегородка"),
    "floor_slab": IfcClass("IFCSLAB", ".FLOOR.", "Плита перекрытия"),
    "foundation_slab": IfcClass("IFCSLAB", ".BASESLAB.", "Фундаментная плита"),
    "beam": IfcClass("IFCBEAM", ".BEAM.", "Балка"),
    "capital": IfcClass("IFCSLAB", ".NOTDEFINED.", "Капитель"),
    "slab_thickening": IfcClass("IFCSLAB", ".NOTDEFINED.", "Участок плиты"),
    # Маски КР не делят вертикали на стены, пилоны и колонны: тип остаётся неопределённым.
    "vertical": IfcClass("IFCWALL", ".NOTDEFINED.", "Вертикаль"),
}
UNKNOWN_CLASS: Final = IfcClass("IFCBUILDINGELEMENTPROXY", ".NOTDEFINED.", "Конструкция")


@dataclass(frozen=True)
class ModelSolid:
    """Тело конструкции: призма от `z_bottom` до `z_top`, мм от 0.000 здания."""

    # Ключ внутри этажа: из него считается GlobalId, поэтому он не меняется между выгрузками.
    key: str
    kind: str
    shell: Ring
    z_bottom: float
    z_top: float
    holes: Sequence[Ring] = ()
    # Свойства набора `Quantor_Source`: источник, допущения. Пустые значения не пишутся.
    props: Mapping[str, str | bool] = field(default_factory=dict)
    # Отдельные части того же профиля после проверки топологии в CAD. Общий GlobalId.
    extra_profiles: Sequence[tuple[Ring, Sequence[Ring]]] = ()
    # Только для контрольной выгрузки КР. Условные доли ВОР сюда не относятся.
    report_shape_volume: bool = False
    # Только проверенные в CAD отверстия из масок с точностью 0,001 мм.
    precise_voids: bool = False
    # Стабильный идентификатор источника, если он уже назначен элементу.
    global_id: str | None = None


@dataclass(frozen=True)
class ModelStorey:
    key: str
    label: str
    elevation_mm: float
    solids: Sequence[ModelSolid]


@dataclass(frozen=True)
class ModelBuilding:
    key: str
    label: str
    storeys: Sequence[ModelStorey]
    # Общая сетка здания; без осей обоих направлений в файл не пишется.
    axes: Sequence[ObjectBaseCoordinationAxis] = ()


@dataclass(frozen=True)
class ModelIfc:
    """Отчёт: сколько элементов каждого вида записано и что не записано с причиной."""

    written: Mapping[str, int]
    unmapped_kinds: tuple[str, ...]
    # Здания, у которых нет сетки: их нечем совместить с другими разделами.
    without_grid: tuple[str, ...]
    skipped: tuple[tuple[str, str], ...]


def _clean_ring(ring: Ring) -> list[Point]:
    """Кольцо без повторов подряд и без замыкающей точки: IFC-профиль их не допускает."""
    points: list[Point] = []
    for x, y in ring:
        # До 0,001 мм: столько знаков пишется в файл.
        point = (round(float(x), 3), round(float(y), 3))
        if not points or points[-1] != point:
            points.append(point)
    while len(points) > 1 and points[0] == points[-1]:
        points.pop()
    return points


def _signed_area(ring: Sequence[Point]) -> float:
    total = 0.0
    for index, (x1, y1) in enumerate(ring):
        x2, y2 = ring[(index + 1) % len(ring)]
        total += x1 * y2 - x2 * y1
    return total / 2.0


def _usable(ring: Ring, *, min_area: float = 1.0) -> list[Point] | None:
    points = _clean_ring(ring)
    if len(points) < MIN_RING_POINTS or abs(_signed_area(points)) < min_area:
        return None
    return points


def _curve(step: StepWriter, ring: Sequence[Point], *, clockwise: bool) -> str:
    """Замкнутая полилиния: внешнее кольцо против часовой стрелки, отверстие - по часовой."""
    points = list(ring)
    if (_signed_area(points) < 0) != clockwise:
        points.reverse()
    if step.view_definition == "ReferenceView_V1.2":
        return step.indexed_curve(points, closed=True)
    refs = [step.point2(x, y) for x, y in points]
    return step.add(f"IFCPOLYLINE(({','.join([*refs, refs[0]])}))")


def _product_shape(
    step: StepWriter,
    profiles: Sequence[tuple[Ring, Sequence[Ring]]],
    body: str,
    world: str,
    up: str,
    depth: float,
) -> str:
    shapes = []
    for contour, rings in profiles:
        outer = _curve(step, contour, clockwise=False)
        inner = [_curve(step, hole, clockwise=True) for hole in rings]
        profile = step.add(
            f"IFCARBITRARYPROFILEDEFWITHVOIDS(.AREA.,$,{outer},({','.join(inner)}))"
            if inner
            else f"IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,{outer})"
        )
        shapes.append(step.add(f"IFCEXTRUDEDAREASOLID({profile},{world},{up},{real(depth)})"))
    shape = step.add(f"IFCSHAPEREPRESENTATION({body},'Body','SweptSolid',({','.join(shapes)}))")
    return step.add(f"IFCPRODUCTDEFINITIONSHAPE($,$,({shape}))")


def _property(step: StepWriter, name: str, value: str | bool) -> str:
    if isinstance(value, bool):
        nominal = f"IFCBOOLEAN({'.T.' if value else '.F.'})"
    else:
        nominal = f"IFCTEXT({step_text(value)})"
    return step.add(f"IFCPROPERTYSINGLEVALUE({step_text(name)},$,{nominal},$)")


def _next_guid(guid: Callable[..., str], path: Sequence[str], names: Iterator[str]) -> str:
    return guid(*path, next(names))


def model_ifc(
    buildings: Sequence[ModelBuilding],
    out: IO[bytes],
    *,
    project_id: uuid.UUID,
    project_name: str,
    moment: datetime,
    description: str = DEFAULT_DESCRIPTION,
    file_name: str = IFC_NAME,
    view_definition: str = "CoordinationView",
) -> ModelIfc:
    """IFC4 модели в `out`. GlobalId - из проекта и ключей: повторная выгрузка даёт те же id."""
    step = StepWriter(out, name=file_name, moment=moment, view_definition=view_definition)
    generated_ids: set[str] = set()
    supplied_ids: set[str] = set()

    def guid(*parts: str) -> str:
        path = "/".join(("model-ifc", *parts))
        value = ifc_guid(uuid.uuid5(project_id, path))
        if value in generated_ids:
            raise ValueError(f"повтор ключа элемента модели: {path}")
        if value in supplied_ids:
            raise ValueError("invalid_or_duplicate_global_id")
        generated_ids.add(value)
        return f"'{value}'"

    length = step.add("IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.)")
    angle = step.add("IFCSIUNIT(*,.PLANEANGLEUNIT.,$,.RADIAN.)")
    units = step.add(f"IFCUNITASSIGNMENT(({length},{angle}))")
    origin = step.add("IFCCARTESIANPOINT((0.,0.,0.))")
    world = step.add(f"IFCAXIS2PLACEMENT3D({origin},$,$)")
    context = step.add(f"IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-05,{world},$)")
    body = step.add(
        f"IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Body','Model',*,*,*,*,{context},$,.MODEL_VIEW.,$)"
    )
    axis_context = step.add(
        f"IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Axis','Model',*,*,*,*,{context},$,.GRAPH_VIEW.,$)"
    )
    up = step.add("IFCDIRECTION((0.,0.,1.))")
    project = step.add(
        f"IFCPROJECT({guid('project')},$,{step_text(project_name)},"
        f"{step_text(description)},$,$,$,({context}),{units})"
    )
    site_place = step.add(f"IFCLOCALPLACEMENT($,{world})")
    site = step.add(
        f"IFCSITE({guid('site')},$,{step_text('Участок')},$,$,{site_place},$,$,.ELEMENT.,$,$,$,$,$)"
    )
    step.add(f"IFCRELAGGREGATES({guid('site', 'rel')},$,$,$,{project},({site}))")

    written: Counter[str] = Counter()
    unmapped: set[str] = set()
    skipped: list[tuple[str, str]] = []
    volume_unit: str | None = None
    without_grid: list[str] = []
    building_refs: list[str] = []
    for building in buildings:
        building_place = step.placement(0.0, site_place)
        building_ref = step.add(
            f"IFCBUILDING({guid('building', building.key)},$,"
            f"{step_text(building.label or 'Здание')},$,$,{building_place},$,$,.ELEMENT.,$,$,$)"
        )
        building_refs.append(building_ref)
        storey_refs: list[str] = []
        has_grid = False
        for storey in building.storeys:
            path = ("building", building.key, "storey", storey.key)
            storey_place = step.placement(storey.elevation_mm, building_place)
            storey_ref = step.add(
                f"IFCBUILDINGSTOREY({guid(*path)},$,{step_text(storey.label)},$,$,{storey_place},"
                f"$,$,.ELEMENT.,{real(storey.elevation_mm)})"
            )
            storey_refs.append(storey_ref)
            grid_ids = iter(("grid", "grid-rel"))
            has_grid |= add_grid(
                step,
                building.axes,
                storey_place,
                storey_ref,
                axis_context,
                partial(_next_guid, guid, path, grid_ids),
            )
            elements: list[str] = []
            keys: set[str] = set()
            for solid in storey.solids:
                if solid.global_id is not None and (
                    not isinstance(solid.global_id, str)
                    or len(solid.global_id) != 22
                    or any(char not in IFC_GUID_CHARS for char in solid.global_id)
                    or solid.global_id in generated_ids
                    or solid.global_id in supplied_ids
                ):
                    raise ValueError("invalid_or_duplicate_global_id")
                name = f"{building.label} / {storey.label} / {solid.key}"
                if solid.key in keys:
                    # Второй такой GlobalId испортил бы файл, а отказ - всю выгрузку из-за одного.
                    skipped.append((name, "повтор ключа конструкции"))
                    continue
                keys.add(solid.key)
                shell = _usable(solid.shell)
                if shell is None:
                    skipped.append((name, "контур вырожден"))
                    continue
                depth = solid.z_top - solid.z_bottom
                if depth < MIN_DEPTH_MM:
                    skipped.append((name, "высота не определена или нулевая"))
                    continue
                ifc_class = CLASS_MAP.get(solid.kind)
                if ifc_class is None:
                    unmapped.add(solid.kind)
                    ifc_class = UNKNOWN_CLASS
                pieces = [(solid.shell, solid.holes), *solid.extra_profiles]
                profiles: list[tuple[list[Point], list[list[Point]]]] = []
                area = 0.0
                for outer_ring, voids in pieces:
                    contour = _usable(outer_ring)
                    minimum = 0.001 if solid.precise_voids and solid.report_shape_volume else 1.0
                    rings = [
                        ring
                        for hole in voids
                        if (ring := _usable(hole, min_area=minimum)) is not None
                    ]
                    if contour is None or (
                        (solid.report_shape_volume or solid.extra_profiles)
                        and len(rings) != len(voids)
                    ):
                        break
                    area += abs(_signed_area(contour)) - sum(
                        abs(_signed_area(ring)) for ring in rings
                    )
                    profiles.append((contour, rings))
                if len(profiles) != len(pieces) or (solid.report_shape_volume and area <= 0):
                    skipped.append((name, "Проверьте контур и отверстия профиля"))
                    continue
                # Отверстия принадлежат профилю. Вычитание отдельных тел теряет точность.
                product_shape = _product_shape(step, profiles, body, world, up, depth)
                # Низ тела - от отметки этажа: этаж в файле можно двигать вместе с конструкциями.
                place = step.placement(solid.z_bottom - storey.elevation_mm, storey_place)
                element_path = (*path, "element", solid.key)
                if solid.global_id is None:
                    element_guid = guid(*element_path)
                else:
                    supplied_ids.add(solid.global_id)
                    element_guid = f"'{solid.global_id}'"
                element = step.add(
                    f"{ifc_class.entity}({element_guid},$,"
                    f"{step_text(f'{ifc_class.label} {solid.key}')},$,{step_text(solid.kind)},"
                    f"{place},{product_shape},{step_text(solid.key)},{ifc_class.predefined})"
                )
                elements.append(element)
                if solid.report_shape_volume:
                    if volume_unit is None:
                        volume_unit = step.add("IFCSIUNIT(*,.VOLUMEUNIT.,$,.CUBIC_METRE.)")
                    volume = area * round(depth, 3) / 1e9
                    quantity = step.add(
                        f"IFCQUANTITYVOLUME('NetVolume',$,{volume_unit},{volume:.12f},$)"
                    )
                    name_id = guid(*element_path, "geometry")
                    method = step_text("Объём тела IFC с вычетом отверстий, м³. Не для ВОР.")
                    group = step.add(
                        f"IFCELEMENTQUANTITY({name_id},$,'Quantor_Geometry',$,"
                        f"{method},({quantity}))"
                    )
                    step.add(
                        f"IFCRELDEFINESBYPROPERTIES({guid(*element_path, 'geometry-rel')},$,$,$,"
                        f"({element}),{group})"
                    )
                written[solid.kind] += 1
                props = {
                    **{k: v for k, v in solid.props.items() if v != ""},
                    "Таблица классов": CLASS_MAP_VERSION,
                }
                refs = [_property(step, key, value) for key, value in props.items()]
                pset = step.add(
                    f"IFCPROPERTYSET({guid(*element_path, 'pset')},$,{step_text(PSET_NAME)},$,"
                    f"({','.join(refs)}))"
                )
                step.add(
                    f"IFCRELDEFINESBYPROPERTIES({guid(*element_path, 'pset-rel')},$,$,$,"
                    f"({element}),{pset})"
                )
            if elements:
                step.add(
                    f"IFCRELCONTAINEDINSPATIALSTRUCTURE({guid(*path, 'contains')},$,$,$,"
                    f"({','.join(elements)}),{storey_ref})"
                )
        if not has_grid:
            without_grid.append(building.label or building.key)
        if storey_refs:
            step.add(
                f"IFCRELAGGREGATES({guid('building', building.key, 'rel')},$,$,$,{building_ref},"
                f"({','.join(storey_refs)}))"
            )
    if building_refs:
        step.add(
            f"IFCRELAGGREGATES({guid('buildings', 'rel')},$,$,$,{site},({','.join(building_refs)}))"
        )
    step.close()
    return ModelIfc(
        written=dict(written),
        unmapped_kinds=tuple(sorted(unmapped)),
        without_grid=tuple(without_grid),
        skipped=tuple(skipped),
    )
