"""Заполнение ВОР Заказчика (ADR-0055 п. 7): объекты, сравнение, выгрузка копии формы.

Книги синтетические: структура формы пилота (шапка в середине листа, данные ниже), без данных
Заказчика. Цен в выгрузке нет, исходные ячейки не меняются.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any, cast

import pytest
from httpx import AsyncClient
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import cad_vor_collect
from app.contracts.cad_building3d import (
    CadBuilding3dReducedSheetRead,
    CadBuilding3dServiceSheetRead,
    CadBuilding3dWarningRead,
)
from app.contracts.cad_constructions import CadConstructionGroupRead, CadOpeningRead
from app.contracts.cad_finishes import CadFinishLayerRead, CadFinishZoneRead, FinishSurface
from app.contracts.cad_finishes import CadFinishWallsBreakdownRead as Breakdown
from app.contracts.cad_vor import CadVorItemRead, CadVorLinkRead, CadVorSheetColumnsRead
from app.contracts.cad_zones import CadZoneKind
from app.contracts.vor_fill import VorObjectRead
from app.models import Document
from app.services import (
    cad_building3d_assembly,
    cad_vor,
    project_volumes,
    vor_fill,
    vor_fill_export,
)
from app.services import cad_constructions as calc
from app.services.cad_building3d_overviews import CODE_REDUCED
from app.services.cad_sheet_state import SheetState
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_apartment_finishing import WITH, WITHOUT, ctx, one_door
from tests.test_cad_apartment_partitions import BATH_ZONES, LEFT_12, RIGHT_MOP, sheet
from tests.test_cad_constructions_api import _ready_sheet, walls_settings
from tests.test_cad_constructions_calc import NO_LEVELS, document, section_item
from tests.test_cad_vor_api import _upload, walls_tools  # noqa: F401
from tests.test_cad_vor_import import workbook_bytes

JOB = uuid.uuid4()
REVISION = uuid.uuid4()
SOURCE = vor_fill.SheetSource("План 1 · лист 1", JOB, 0, 1, revision_id=REVISION)
TYPICAL = vor_fill.SheetSource(
    "План 2 · лист 2", JOB, 1, 1, "типовой лист: этажи 2–5, ×4", 4, revision_id=REVISION
)


def group(
    kind: str = "masonry",
    thickness: float = 200.0,
    *,
    volume: float | None = 10.0,
    wall_area: float = 50.0,
    length: float = 25.0,
    count: int = 3,
    element: str = "construction",
    material: str | None = None,
    area: float | None = None,
) -> CadConstructionGroupRead:
    return CadConstructionGroupRead.model_validate(
        {
            "kind": kind,
            "element": element,
            "thickness_mm": thickness,
            "material": material,
            "count": count,
            "length_m": length,
            "wall_area_m2": wall_area,
            "volume_m3": volume,
            "area_m2": area,
        }
    )


def opening(kind: str = "door", width: float = 900.0, **extra: Any) -> CadOpeningRead:
    return CadOpeningRead.model_validate(
        {
            "id": uuid.uuid4().hex[:12],
            "kind": kind,
            "status": "ok",
            "host_id": None,
            "adjacent_ids": [],
            "width_mm": width,
            "width_source": "block",
            "thickness_mm": 200.0,
            "block_name": None,
            "handle": None,
            "center": [0.0, 0.0],
            **extra,
        }
    )


def zone(kind: str, layers: list[tuple[str, str, str | None, float | None]]) -> CadFinishZoneRead:
    empty = Breakdown.model_validate(
        {
            "linked": False,
            "monolith_m": None,
            "masonry_m": None,
            "gkl_m": None,
            "door_m": None,
            "gap_m": None,
            "open_m": None,
            "area_by_base": {"monolith": None, "masonry": None, "gkl": None},
            "door_over_area_m2": None,
            "reveal_m": None,
            "reveal_area_m2": None,
        }
    )
    return CadFinishZoneRead(
        zone_id=uuid.uuid4(),
        name=None,
        apartment_no=None,
        room_mark=None,
        kind=cast(CadZoneKind, kind),
        room_type=None,
        template_id=None,
        template_source=None,
        floor_area_m2=None,
        ceiling_area_m2=None,
        perimeter_m=None,
        wall_height_mm=None,
        wall_height_source=None,
        wall_area_m2=None,
        walls_breakdown=empty,
        layers=[
            CadFinishLayerRead(
                surface=cast(FinishSurface, surface),
                work=work,
                material=material,
                coats=1,
                thickness_mm=None,
                bases=None,
                area_m2=area,
                material_qty=None,
                material_unit=None,
            )
            for surface, work, material, area in layers
        ],
    )


def item(
    name: str,
    unit: str | None,
    quantity: float | None,
    row: int = 1,
    sheet: str = "Расчет стоимости",
) -> CadVorItemRead:
    return CadVorItemRead(
        id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        row_no=row,
        sheet=sheet,
        code=None,
        name=name,
        unit=unit,
        quantity=quantity,
        section=None,
        thickness_hint_mm=None,
        kind_hint=None,
    )


def link(key: str, row: CadVorItemRead) -> CadVorLinkRead:
    from datetime import UTC, datetime

    return CadVorLinkRead(id=uuid.uuid4(), group_key=key, item=row, created_at=datetime.now(UTC))


def objects_by_key(objects: list[VorObjectRead]) -> dict[str, VorObjectRead]:
    return {obj.group_key: obj for obj in objects}


def quantity(obj: VorObjectRead, unit: str) -> float | None:
    return next((q.value for q in obj.quantities if q.unit == unit), None)


# ------------------------------------------------------------------ единицы


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("м3", "m3"),
        ("м³", "m3"),
        ("куб.м", "m3"),
        ("м2", "m2"),
        ("м²", "m2"),
        ("кв. м", "m2"),
        ("м.п.", "m"),
        ("пог.м", "m"),
        ("шт.", "pcs"),
        ("Шт", "pcs"),
        ("т", None),
        (None, None),
    ],
)
def test_normalize_unit(raw: str | None, expected: str | None) -> None:
    assert vor_fill.normalize_unit(raw) == expected


# ------------------------------------------------------------------ объекты


def test_construction_objects_sum_over_sheets_and_keep_sources() -> None:
    sheets = [
        vor_fill.SheetObjects(SOURCE, [group(volume=10.0, wall_area=50.0)], [], 2100),
        vor_fill.SheetObjects(TYPICAL, [group(volume=5.0, wall_area=20.0)], [], 2100),
    ]
    objects = objects_by_key(vor_fill.build_objects(sheets, []))
    wall = objects["masonry|200|"]
    assert wall.kind == "construction" and not wall.incomplete
    # Типовой лист (этажи 2-5) входит ×4: 10 + 5 x 4, 50 + 20 x 4.
    assert quantity(wall, "m3") == 30.0 and quantity(wall, "m2") == 130.0
    assert [s.label for s in wall.sources] == [SOURCE.label, TYPICAL.label]
    assert wall.sources[1].note == "типовой лист: этажи 2–5, ×4"


def test_typical_sheet_multiplies_constructions_doors_and_finish() -> None:
    sheets = [
        vor_fill.SheetObjects(
            TYPICAL,
            [
                group(volume=5.0, wall_area=20.0),
                group("monolith_wall", 200.0, element="lintel", wall_area=0.0, count=3),
            ],
            [opening(), opening()],
            2100,
        )
    ]
    finish = vor_fill.FinishObjects(
        TYPICAL,
        [zone("room_mop", [("floor", "Плитка", None, 10.0), ("walls", "Окраска", None, None)])],
    )
    objects = objects_by_key(vor_fill.build_objects(sheets, [finish]))
    assert quantity(objects["masonry|200|"], "m3") == 20.0
    assert quantity(objects["masonry|200|"], "m2") == 80.0
    assert quantity(objects["monolith_wall|200||lintel"], "pcs") == 12.0
    assert quantity(objects["monolith_wall|200||lintel"], "m3") == 40.0
    assert quantity(objects["door||900x2100"], "pcs") == 8.0
    floor = next(o for o in objects.values() if o.group_key.startswith("finish|floor|"))
    assert quantity(floor, "m2") == 40.0
    walls = next(o for o in objects.values() if o.group_key.startswith("finish|walls|"))
    assert walls.incomplete and quantity(walls, "m2") is None


@pytest.mark.parametrize(
    ("floor_from", "floor_to", "floors", "note"),
    [
        (2, 5, 4, "типовой лист: этажи 2–5, ×4"),
        (None, None, 1, None),
        (3, None, 1, None),
        (5, 2, 1, None),
        (3, 3, 1, None),
    ],
)
def test_floors_from_passport_range(
    floor_from: int | None, floor_to: int | None, floors: int, note: str | None
) -> None:
    from app.api.v1.cad_vor_collect import _floors_count, _floors_note

    assert _floors_count(floor_from, floor_to) == floors
    assert _floors_note(floor_from, floor_to) == note
    sheets = [
        vor_fill.SheetObjects(
            vor_fill.SheetSource("Лист", JOB, 0, 1, note, floors, revision_id=REVISION),
            [group(volume=5.0, wall_area=20.0)],
            [],
            None,
        )
    ]
    wall = objects_by_key(vor_fill.build_objects(sheets, []))["masonry|200|"]
    assert quantity(wall, "m3") == 5.0 * floors


@pytest.mark.parametrize(
    ("title", "passport", "count", "note", "conflict"),
    [
        ([5, 7], (5, 7), 2, "типовой лист: этажи 5, 7, ×2", False),
        ([1, 17], (1, 17), 2, "типовой лист: этажи 1, 17, ×2", False),
        ([2, 3, 4], (2, 4), 3, "типовой лист: этажи 2–4, ×3", False),
        ([5], (5, None), 1, None, False),
        ([5], (2, 17), 1, None, True),
        ([5, 7], (None, None), 2, "типовой лист: этажи 5, 7, ×2", False),
        ([], (2, 5), 4, "типовой лист: этажи 2–5, ×4", False),
    ],
)
def test_floors_of_a_list_are_not_a_range(
    title: list[int],
    passport: tuple[int | None, int | None],
    count: int,
    note: str | None,
    conflict: bool,
) -> None:
    from app.api.v1.cad_vor_collect import _sheet_floors

    floors = _sheet_floors(title, *passport)
    assert (floors.count, floors.note, floors.conflict is not None) == (count, note, conflict)
    # Этажи - те же, на которые умножается лист.
    expected = title or range(passport[0] or 0, (passport[1] or 0) + 1)
    assert floors.levels == tuple((n, f"{n} этаж") for n in expected)


@pytest.mark.parametrize(
    ("passport", "kind", "count", "levels"),
    [
        ((None, None), None, 1, ()),
        ((None, None), "roof", 1, ((None, "кровля"),)),
        ((3, None), "roof", 1, ((3, "3 этаж"),)),
        # Диапазон перевёрнут; диапазон через ноль умножает и на нулевой этаж - номера не названы.
        ((5, 2), None, 1, ()),
        ((-1, 2), None, 4, ()),
    ],
)
def test_levels_are_named_only_when_they_are_the_multiplied_floors(
    passport: tuple[int | None, int | None],
    kind: str | None,
    count: int,
    levels: tuple[vor_fill.Level, ...],
) -> None:
    floors = cad_vor_collect._sheet_floors([], *passport, kind)
    assert (floors.count, floors.levels) == (count, levels)


def _with_levels(page: int, *floors: int) -> vor_fill.SheetSource:
    return vor_fill.SheetSource(
        f"План · лист {page + 1}",
        JOB,
        page,
        1,
        None,
        len(floors) or 1,
        revision_id=REVISION,
        levels=tuple((floor, f"{floor} этаж") for floor in floors),
    )


def test_floor_shares_add_up_to_the_sheet_exactly() -> None:
    typical, single, unknown = _with_levels(0, 5, 7, 8), _with_levels(1, 9), _with_levels(2)
    sheets = [
        # 1,23456 x 3 = 3,7037: поровну до 4 знаков не делится.
        vor_fill.SheetObjects(typical, [group(volume=1.23456, length=0.0)], [opening()], 2100),
        vor_fill.SheetObjects(single, [group(volume=2.5)], [], 2100),
        vor_fill.SheetObjects(unknown, [group(volume=1.0)], [], 2100),
    ]
    objects = objects_by_key(vor_fill.build_objects(sheets, []))
    parts = project_volumes.contributions(sheets, [], [])
    for obj in objects.values():
        for source in obj.sources:
            part = parts[(source.revision_id, source.page_index, source.view)][obj.group_key]
            totals: dict[str, float] = {}
            for floor in source.floors:
                for q in floor.quantities:
                    totals[q.unit] = totals.get(q.unit, 0.0) + q.value
            if source.floors:
                assert {unit: round(value, 4) for unit, value in totals.items()} == {
                    q.unit: q.value for q in part.quantities if q.value
                }
    wall = objects["masonry|200|"].sources
    assert [(f.floor, f.label) for f in wall[0].floors] == [
        (5, "5 этаж"),
        (7, "7 этаж"),
        (8, "8 этаж"),
    ]
    volumes = [q.value for f in wall[0].floors for q in f.quantities if q.unit == "m3"]
    assert volumes == [1.2345, 1.2346, 1.2346]
    # Величины нет (длина 0) - её нет и на этаже; этаж не определён - раскладки нет.
    assert {q.unit for f in wall[0].floors for q in f.quantities} == {"m3", "m2"}
    assert wall[2].floors == []
    door = objects["door||900x2100"].sources[0]
    assert [q.value for f in door.floors for q in f.quantities] == [1.0, 1.0, 1.0]


def test_missing_constructions_mark_objects_and_name_the_sheet() -> None:
    missing = vor_fill.Missing(
        groups=(("masonry", 100.0, None),),
        kinds=frozenset({"monolith_wall"}),
        height_count=2,
        thickness_count=1,
        infill_count=3,
        infill_area_m2=5.4,
    )
    sheets = [
        vor_fill.SheetObjects(SOURCE, [group()], [], None),
        vor_fill.SheetObjects(TYPICAL, [group(), group("monolith_wall")], [], None, missing),
    ]
    objects = objects_by_key(vor_fill.build_objects(sheets, []))
    assert not objects["masonry|200|"].incomplete
    assert objects["monolith_wall|200|"].incomplete
    lost = objects["masonry|100|"]
    assert lost.incomplete and lost.quantities == []
    assert [s.label for s in lost.sources] == [TYPICAL.label]
    # Площадь под окнами - на все этажи типового листа: 5,4 x 4.
    assert vor_fill.missing_warning(sheets) == (
        "Не вошло в количества, листов: 1. План 2 · лист 2: без высоты - 2, без толщины - 1, "
        "под окнами без материала - 21,60 м²."
    )
    assert vor_fill.missing_warning(sheets[:1]) is None


def test_measured_column_on_two_sheets_is_one_object() -> None:
    # Аудит F12: 548,7 и 551,4 мм давали два ключа, и позиция ВОР получала половину объёма.
    results = [
        calc.compute_sheet(document([section_item(measured=measured)]), {}, NO_LEVELS)
        for measured in (548.7, 551.4)
    ]
    sheets = [vor_fill.SheetObjects.from_result(SOURCE, result) for result in results]
    (column,) = vor_fill.build_objects(sheets, [])
    assert column.group_key == "monolith_column|550|"
    assert quantity(column, "m3") == pytest.approx(
        sum(result.totals[0].volume_m3 or 0 for result in results), abs=1e-3
    )
    # Покрытие листа: конструкция находит связь своей группы, а не «не в ВОР».
    coverage = cad_vor.build_coverage(
        totals=results[0].totals,
        constructions=results[0].constructions,
        linked={},
        thicknesses=[550],
        has_vor=True,
    )
    assert coverage.not_in_vor_keys == ["col"] and coverage.thickness_not_in_vor == []


def test_partition_has_no_volume_and_slab_uses_area() -> None:
    sheets = [
        vor_fill.SheetObjects(
            SOURCE,
            [
                group("frame_partition", 100.0, volume=None, wall_area=30.0),
                group("floor_slab", 200.0, volume=20.0, wall_area=0.0, area=100.0),
                group("monolith_wall", 200.0, element="lintel", wall_area=0.0, count=4),
            ],
            [],
            None,
        )
    ]
    objects = objects_by_key(vor_fill.build_objects(sheets, []))
    partition = objects["frame_partition|100|"]
    assert quantity(partition, "m3") is None and quantity(partition, "m2") == 30.0
    slab = objects["floor_slab|200|"]
    assert quantity(slab, "m2") == 100.0 and quantity(slab, "m3") == 20.0
    lintel = objects["monolith_wall|200||lintel"]
    assert quantity(lintel, "pcs") == 4.0 and quantity(lintel, "m2") is None


def test_doors_group_by_type_and_size_and_skip_non_doors() -> None:
    sheets = [
        vor_fill.SheetObjects(
            SOURCE,
            [],
            [
                opening(width=900.0),
                opening(width=900.0),
                opening(width=1000.0),
                opening(width=900.0, block_name="DOOR_A"),
                opening("gap"),
                opening("window"),
                opening(width=900.0, marker_row_gap=True),
                opening(width=900.0, status="no_data"),
            ],
            2100,
        )
    ]
    objects = vor_fill.build_objects(sheets, [])
    doors = {o.group_key: quantity(o, "pcs") for o in objects if o.kind == "door"}
    typed = [k for k in doors if k.startswith("door|") and not k.startswith("door||")]
    assert doors["door||900x2100"] == 2.0 and doors["door||1000x2100"] == 1.0
    assert len(typed) == 1 and typed[0].endswith("|900x2100") and doors[typed[0]] == 1.0


def test_shell_core_excludes_only_interior_leaves_before_floor_multiplier() -> None:
    inside = sheet(partition=ctx(BATH_ZONES, WITHOUT), openings=one_door())
    entrance = sheet(partition=ctx([LEFT_12, RIGHT_MOP], WITHOUT), openings=one_door())
    finished = sheet(partition=ctx(BATH_ZONES, WITH), openings=one_door())
    assert inside.openings == finished.openings
    assert inside.totals == finished.totals
    objects = vor_fill.build_objects(
        [
            vor_fill.SheetObjects.from_result(TYPICAL, inside),
            vor_fill.SheetObjects.from_result(TYPICAL, entrance),
            vor_fill.SheetObjects.from_result(SOURCE, finished),
        ],
        [],
    )
    (door,) = [o for o in objects if o.kind == "door"]
    assert quantity(door, "pcs") == 5  # четыре входных и одна внутренняя с отделкой


def test_door_height_from_its_zone_wins_over_the_sheet() -> None:
    doors = [opening(), opening(door_height_mm=2100), opening(door_height_mm=2400)]
    objects = objects_by_key(
        vor_fill.build_objects([vor_fill.SheetObjects(SOURCE, [], doors, 2100)], [])
    )
    assert quantity(objects["door||900x2100"], "pcs") == 2.0
    assert quantity(objects["door||900x2400"], "pcs") == 1.0


def test_door_without_known_height_gets_n_key() -> None:
    sheets = [vor_fill.SheetObjects(SOURCE, [], [opening()], None)]
    (door,) = vor_fill.build_objects(sheets, [])
    assert door.group_key == "door||900xn" and "высота не определена" in door.title


def test_finish_objects_only_from_mop_and_unknown_area_is_incomplete() -> None:
    finish = vor_fill.FinishObjects(
        SOURCE,
        [
            zone(
                "room_mop",
                [("floor", "Плитка", "керамогранит", 12.5), ("walls", "Окраска", None, 40.0)],
            ),
            zone("room_mop", [("floor", "Плитка", "керамогранит", None)]),
            zone("room_apartment", [("floor", "Ламинат", None, 99.0)]),
        ],
    )
    objects = vor_fill.build_objects([], [finish])
    assert [o.kind for o in objects] == ["finish", "finish"]
    floor = next(o for o in objects if o.group_key.startswith("finish|floor|"))
    assert quantity(floor, "m2") == 12.5 and floor.incomplete
    walls = next(o for o in objects if o.group_key.startswith("finish|walls|"))
    assert quantity(walls, "m2") == 40.0 and not walls.incomplete
    assert vor_fill.finish_key("floor", "Плитка", "керамогранит") == floor.group_key
    assert floor.title.startswith("Пол (МОП): Плитка")


def test_unavailable_reasons_per_kind() -> None:
    reasons = {
        u.kind: u.reason for u in vor_fill.unavailable_kinds([], sheets_count=0, mop_zones_count=0)
    }
    assert set(reasons) == {"construction", "door", "finish"}
    sheets = [vor_fill.SheetObjects(SOURCE, [group()], [], 2100)]
    objects = vor_fill.build_objects(sheets, [])
    left = vor_fill.unavailable_kinds(objects, sheets_count=1, mop_zones_count=2)
    assert [u.kind for u in left] == ["door", "finish"]
    assert "шаблоны отделки" in left[1].reason


# ------------------------------------------------------------------ сравнение


def _objects() -> dict[str, VorObjectRead]:
    sheets = [
        vor_fill.SheetObjects(
            SOURCE,
            [group(volume=10.0, wall_area=50.0), group("monolith_wall", 200.0, volume=7.0)],
            [opening(), opening()],
            2100,
        )
    ]
    return _split_objects(sheets, "done")


def test_compare_statuses() -> None:
    objects = _objects()
    match = item("Кладка", "м3", 10.1, 1)
    differs = item("Монолит", "м3", 9.0, 2)
    doors = item("Двери", "шт.", 2.0, 3)
    wrong_unit = item("Кладка по площади", "т", 5.0, 4)
    absent = item("Нет объекта", "м3", 5.0, 5)
    no_customer = item("Без количества", "м3", None, 6)
    mixed = item("Смесь", "м3", 5.0, 7)
    rows = vor_fill.compare(
        [
            link("masonry|200|", match),
            link("monolith_wall|200|", differs),
            link("door||900x2100", doors),
            link("masonry|200|", wrong_unit),
            link("masonry|100|", absent),
            link("masonry|200|", no_customer),
            link("masonry|200|", mixed),
            link("door||900x2100", mixed),
        ],
        objects,
    )
    by_name = {r.item.name: r for r in rows}
    assert by_name["Кладка"].status == "match" and by_name["Кладка"].quantor_quantity == 10.0
    assert by_name["Кладка"].difference == -0.1
    assert by_name["Монолит"].status == "differs"
    assert by_name["Монолит"].difference == -2.0 and by_name["Монолит"].difference_percent == -22.22
    assert by_name["Двери"].status == "match" and by_name["Двери"].quantor_quantity == 2.0
    assert by_name["Кладка по площади"].status == "unit_mismatch"
    assert by_name["Кладка по площади"].quantor_quantity is None
    assert by_name["Нет объекта"].status == "no_quantor"
    assert by_name["Нет объекта"].missing_group_keys == ["masonry|100|"]
    assert by_name["Без количества"].status == "no_customer"
    # Конструкция в м3 и дверь в шт в одной позиции в м3 не складываются.
    assert by_name["Смесь"].status == "unit_mismatch"
    assert [r.item.row_no for r in rows] == sorted(r.item.row_no for r in rows)


def test_compare_tolerance_is_two_percent() -> None:
    objects = _objects()
    near = vor_fill.compare([link("masonry|200|", item("a", "м3", 10.19))], objects)[0]
    far = vor_fill.compare([link("masonry|200|", item("b", "м3", 10.3))], objects)[0]
    assert near.status == "match" and far.status == "differs"


def _split_objects(
    sheets: list[vor_fill.SheetObjects], *states: SheetState
) -> dict[str, VorObjectRead]:
    """Объекты листов, чьё состояние - по порядку страниц."""
    objects = vor_fill.build_objects(sheets, [])
    parts = project_volumes.contributions(sheets, [], [])
    known = {(REVISION, page): state for page, state in enumerate(states)}
    return objects_by_key(project_volumes.with_object_split(objects, parts, known))


def test_position_is_split_by_acceptance_and_floors_are_in_its_unit() -> None:
    first, second = _with_levels(0, 1), _with_levels(1, 2, 3)
    sheets = [
        vor_fill.SheetObjects(
            first, [group(volume=10.0), group("monolith_wall", volume=4.0)], [opening()], 2100
        ),
        vor_fill.SheetObjects(second, [group(volume=3.0)], [], 2100),
    ]
    both, door = item("Стены", "м3", 25.0, 1), item("Двери", "шт", 1.0, 2)
    wrong = item("Стены, т", "т", 1.0, 3)
    links = [
        link("masonry|200|", both),
        link("monolith_wall|200|", both),
        link("door||900x2100", door),
        link("masonry|200|", wrong),
    ]
    rows = vor_fill.compare(links, _split_objects(sheets, "done", "review"))
    stenas, doors, tons = rows
    assert stenas.quantor_quantity == 20.0
    assert stenas.difference is None and stenas.difference_percent is None
    assert (stenas.accepted_quantity, stenas.review_quantity, stenas.awaiting) == (14.0, 6.0, True)
    # Кладка и монолит одного листа сложены: этажи дают вклад листа в позицию.
    assert [
        (s.state, [(f.floor, [(q.unit, q.value) for q in f.quantities]) for f in s.floors])
        for s in stenas.sources
    ] == [("done", [(1, [("m3", 14.0)])]), ("review", [(2, [("m3", 3.0)]), (3, [("m3", 3.0)])])]
    assert (doors.accepted_quantity, doors.review_quantity, doors.awaiting) == (1.0, 0.0, False)
    # Единицы разные - частей нет, но непринятый лист виден.
    assert (tons.accepted_quantity, tons.review_quantity, tons.awaiting) == (None, None, True)
    assert all(source.floors == [] for source in tons.sources)

    nothing = vor_fill.compare(links[:1], _split_objects(sheets, "review", "failed"))[0]
    assert (nothing.accepted_quantity, nothing.review_quantity) == (0.0, 16.0)


def test_unknown_quantity_on_unaccepted_sheet_keeps_the_position_waiting() -> None:
    no_height = vor_fill.Missing(groups=(("masonry", 200.0, None),), height_count=1)
    sheets = [
        vor_fill.SheetObjects(_with_levels(0, 1), [group(volume=10.0)], [], None),
        vor_fill.SheetObjects(_with_levels(1, 2), [], [], None, no_height),
    ]
    links = [link("masonry|200|", item("Кладка", "м3", 10.0))]
    row = vor_fill.compare(links, _split_objects(sheets, "done", "review"))[0]
    assert row.awaiting and row.incomplete
    # На проверке не 0, а неизвестно; этаж назван, величины на нём нет.
    assert (row.accepted_quantity, row.review_quantity) == (10.0, None)
    assert [(f.floor, f.quantities) for f in row.sources[1].floors] == [(2, [])]
    accepted = vor_fill.compare(links, _split_objects(sheets, "done", "done"))[0]
    assert accepted.incomplete and not accepted.awaiting


# ------------------------------------------------------------------ выгрузка

# Структура формы пилота: заголовок и шапка в середине листа, данные ниже, колонки цен справа.
FORM_HEADER = [
    "№ п/п",
    "Наименование работ",
    "Ед. изм.",
    "Кол-во",
    "Цена",
    "Стоимость",
    "Примечания",
]


def form_book() -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Расчет стоимости"
    sheet["A1"] = "Форма расчёта стоимости"
    for index, title in enumerate(FORM_HEADER, start=1):
        sheet.cell(row=14, column=index, value=title)
    sheet.append([])
    sheet.append([])
    sheet.append([1, "Кладка стен", "м3", 10.0, 1000, "=D17*E17", "прим"])
    sheet.append([2, "Двери", "шт", 3, None, None, None])
    sheet.append([3, "Не связана", "м2", 5, None, None, None])
    return _dump(book)


def _dump(book: Workbook) -> bytes:
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def _form_layout() -> list[CadVorSheetColumnsRead]:
    return [
        CadVorSheetColumnsRead(
            sheet="Расчет стоимости",
            header_row=14,
            rows_count=3,
            columns={"code": 1, "name": 2, "unit": 3, "quantity": 4},
        )
    ]


def test_export_adds_columns_right_and_block_at_the_end_without_changing_source() -> None:
    source = form_book()
    objects = _objects()
    wall = item("Кладка стен", "м3", 10.0, 17)
    door = item("Двери", "шт", 3.0, 18)
    rows = vor_fill.compare([link("masonry|200|", wall), link("door||900x2100", door)], objects)
    unlinked = [o for o in objects.values() if o.group_key == "monolith_wall|200|"]
    result = vor_fill_export.fill_workbook(source, _form_layout(), rows, unlinked)

    before = load_workbook(BytesIO(source))["Расчет стоимости"]
    after = load_workbook(BytesIO(result))["Расчет стоимости"]
    # Исходные ячейки не изменены (формулы - как были).
    for row in before.iter_rows():
        for cell in row:
            assert after[cell.coordinate].value == cell.value, cell.coordinate
    assert after["F17"].value == "=D17*E17"
    # Колонки справа от последней колонки шапки (G): H, I, J.
    assert [after.cell(row=14, column=c).value for c in (8, 9, 10)] == [
        vor_fill_export.HEADER_QUANTITY,
        vor_fill_export.HEADER_DIFFERENCE,
        vor_fill_export.HEADER_SOURCE,
    ]
    assert after["H17"].value == 10.0 and after["I17"].value == 0.0
    assert SOURCE.label in str(after["J17"].value)
    assert after["H18"].value == 2.0 and after["I18"].value == -1.0
    assert after["H19"].value is None
    # Блок «нет в ВОР» - в конце листа, в колонках формы; цены не заполняются.
    last = after.max_row
    assert after.cell(row=last - 1, column=2).value == vor_fill_export.EXTRA_TITLE
    assert after.cell(row=last, column=2).value == "Монолитная стена, 200 мм"
    assert after.cell(row=last, column=3).value == "м3"
    assert after.cell(row=last, column=8).value == 7.0
    assert after.cell(row=last, column=5).value is None
    assert after.cell(row=last, column=6).value is None
    assert load_workbook(BytesIO(source))["Расчет стоимости"].max_row == 19


def test_export_writes_accepted_part_and_names_the_rest() -> None:
    sheets = [
        vor_fill.SheetObjects(
            _with_levels(0, 1), [group(volume=10.0), group("monolith_wall", volume=4.0)], [], None
        ),
        vor_fill.SheetObjects(
            _with_levels(1, 2),
            [group(volume=534.2), group("monolith_wall", volume=1.5), group("floor_slab")],
            [opening()],
            2100,
        ),
    ]
    objects = _split_objects(sheets, "done", "review")
    rows = vor_fill.compare(
        [
            link("masonry|200|", item("Кладка стен", "м3", 600.0, 17)),
            link("door||900x2100", item("Двери", "шт", 3.0, 18)),
        ],
        objects,
    )
    unlinked = [objects["monolith_wall|200|"], objects["floor_slab|200|"]]
    book = load_workbook(BytesIO(form_book()))
    form = book["Расчет стоимости"]
    form.merge_cells("A1:D1")
    form.freeze_panes = "A15"
    form.column_dimensions["B"].width = 42.0
    form["B17"].fill = PatternFill("solid", fgColor="FFFF00")
    form["D17"].number_format = "0.000"
    book.create_sheet("Смета")["B2"] = "=SUM('Расчет стоимости'!D17:D19)"
    source = _dump(book)
    result = load_workbook(
        BytesIO(vor_fill_export.fill_workbook(source, _form_layout(), rows, unlinked))
    )
    after = result["Расчет стоимости"]
    assert after["H17"].value == 10.0 and after["I17"].value is None
    assert str(after["J17"].value).startswith("ещё 534,2 м³ на проверке. ")
    # Принятого нет - пусто, а не 0.
    assert after["H18"].value is None and after["I18"].value is None
    assert str(after["J18"].value).startswith("ещё 1 шт на проверке. ")
    last = after.max_row
    assert [after.cell(row=last - 1, column=c).value for c in (2, 8)] == [
        "Монолитная стена, 200 мм",
        4.0,
    ]
    assert str(after.cell(row=last - 1, column=10).value).startswith("ещё 1,5 м³ на проверке. ")
    assert after.cell(row=last, column=8).value is None
    # Форма Заказчика цела: значения, формулы, оформление и остальные листы.
    before = load_workbook(BytesIO(source))
    assert result.sheetnames == before.sheetnames
    for name in before.sheetnames:
        for line in before[name].iter_rows():
            for cell in line:
                same = result[name][cell.coordinate]
                assert (same.value, same.number_format) == (cell.value, cell.number_format)
                assert (same.fill.fgColor.rgb, same.font.b) == (cell.fill.fgColor.rgb, cell.font.b)
    assert [str(r) for r in after.merged_cells.ranges] == ["A1:D1"]
    assert after.freeze_panes == "A15" and after.column_dimensions["B"].width == 42.0


def test_export_has_no_difference_for_incomplete_quantity() -> None:
    no_height = vor_fill.Missing(groups=(("masonry", 200.0, None),), height_count=1)
    sheets = [vor_fill.SheetObjects(_with_levels(0, 1), [group(volume=9.0)], [], None, no_height)]
    links = [link("masonry|200|", item("Кладка стен", "м3", 10.0, 17))]
    rows = vor_fill.compare(links, _split_objects(sheets, "done"))
    after = load_workbook(
        BytesIO(vor_fill_export.fill_workbook(form_book(), _form_layout(), rows, []))
    )["Расчет стоимости"]
    assert (after["H17"].value, after["I17"].value) == (9.0, None)
    assert str(after["J17"].value).startswith("неполно")


def test_export_marks_unit_mismatch_and_no_quantor_without_numbers() -> None:
    objects = _objects()
    rows = vor_fill.compare(
        [
            link("masonry|200|", item("Кладка стен", "т", 1.0, 17)),
            link("masonry|100|", item("Двери", "м3", 1.0, 18)),
        ],
        objects,
    )
    after = load_workbook(
        BytesIO(vor_fill_export.fill_workbook(form_book(), _form_layout(), rows, []))
    )["Расчет стоимости"]
    assert after["H17"].value is None and after["H18"].value is None
    assert "Единицы не совпадают" in str(after["J17"].value)
    assert "количества нет" in str(after["J18"].value)


# ------------------------------------------------------------------ API


async def test_fill_api_end_to_end(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    walls_tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, _job, _walls = await _ready_sheet(api, db_session, fake_storage, settings)
        base = f"/api/v1/projects/{project_id}/vor/fill"
        empty = (await api.get(base)).json()
        assert empty["has_vor"] is False and empty["items"] == []
        keys = {o["group_key"] for o in empty["objects"]}
        assert {"masonry|200|", "masonry|100|", "monolith_column|400|", "door||1000x2100"} <= keys
        assert [u["kind"] for u in empty["unavailable"]] == ["finish"]
        no_vor = await api.post(f"{base}/export")
        assert no_vor.status_code == 422

        rows: list[list[object]] = [
            ["Ведомость"],
            ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во"],
            [1, "Кладка стен из газобетона 200 мм", "м2", 12.0],
            [2, "Двери внутренние", "шт", 1],
            [3, "Окраска стен", "м2", 10],
        ]
        document = (await _upload(api, project_id, data=workbook_bytes({"Расчет": rows}))).json()
        items = (
            await api.get(f"/api/v1/projects/{project_id}/cad/vor/{document['id']}/items")
        ).json()["items"]
        by_name = {i["name"]: i["id"] for i in items}
        vor = f"/api/v1/projects/{project_id}/cad/vor"
        for key, name in (
            ("masonry|200|", "Кладка стен из газобетона 200 мм"),
            ("door||1000x2100", "Двери внутренние"),
        ):
            put = await api.put(
                f"{vor}/links/{key.replace('|', '%7C')}", json={"vor_item_ids": [by_name[name]]}
            )
            assert put.status_code == 200, put.text
        # Подсказки для двери и отделки: по словам наименования и единице.
        door_hint = (await api.get(f"{vor}/suggest?group_key=door%7C%7C1000x2100")).json()
        assert [h["item"]["name"] for h in door_hint] == ["Двери внутренние"]
        wall_hint = (await api.get(f"{vor}/suggest?group_key=finish%7Cwalls%7C0123456789")).json()
        assert {h["item"]["name"] for h in wall_hint} == {
            "Окраска стен",
            "Кладка стен из газобетона 200 мм",
        }

        body = (await api.get(base)).json()
        assert body["has_vor"] is True
        statuses = {r["item"]["name"]: r for r in body["items"]}
        assert set(statuses) == {"Кладка стен из газобетона 200 мм", "Двери внутренние"}
        assert statuses["Двери внутренние"]["status"] == "match"
        assert statuses["Двери внутренние"]["quantor_quantity"] == 1.0
        assert statuses["Кладка стен из газобетона 200 мм"]["unit"] == "m2"
        unlinked = {o["group_key"] for o in body["unlinked"]}
        assert "masonry|200|" not in unlinked and "masonry|100|" in unlinked

        exported = await api.post(f"{base}/export")
        assert exported.status_code == 200, exported.text
        info = exported.json()
        assert info["file_name"] == "ВОР_Quantor.xlsx"
        file = await api.get(info["download_url"])
        assert file.status_code == 200
        sheet = load_workbook(BytesIO(file.content))["Расчет"]
        assert sheet.cell(row=2, column=5).value == vor_fill_export.HEADER_QUANTITY
        assert sheet.max_row > 5
        assert (await api.get(f"{base}/files/20200101T000000Z")).status_code == 404
        assert (await api.get(f"{base}/files/bad")).status_code == 422
        # Оригинал в хранилище не менялся.
        original = load_workbook(BytesIO(workbook_bytes({"Расчет": rows})))["Расчет"]
        assert original.max_column == 4


def test_repeated_typical_sheet_keeps_floors_that_cannot_be_checked() -> None:
    """Отметок у этажей нет - повторяется один этаж, остальные этажи типового листа считаются."""
    walls = document([])
    many = cad_vor_collect._Floors(16, "типовой лист: этажи 2-17, ×16")
    left = cad_vor_collect._without_repeated_floor(walls, many)
    assert left.count == 15 and "сложено ×15" in (left.note or "")
    # Какой этаж посчитан на другом листе, неизвестно: этажи остатка не называются.
    named = dataclasses.replace(many, levels=tuple((n, f"{n} этаж") for n in range(2, 18)))
    assert cad_vor_collect._without_repeated_floor(walls, named).levels == ()
    assert (
        cad_vor_collect._without_repeated_floor(walls, cad_vor_collect._Floors(1, None)).count == 0
    )


async def test_removed_document_and_repeated_plan_do_not_enter_volumes(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    walls_tools: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """«Убрать из расчёта» меняет цифру; повторный план этажа не складывается второй раз."""
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        fill = f"/api/v1/projects/{project_id}/vor/fill"
        building_url = f"/api/v1/projects/{project_id}/cad/building3d"
        assert (await api.get(fill)).json()["objects"]
        floor = (await api.get(building_url)).json()["floors"][0]

        real = cad_building3d_assembly.build_building3d

        async def with_duplicate(*args: Any, **kwargs: Any) -> Any:
            built = await real(*args, **kwargs)
            repeated = CadBuilding3dServiceSheetRead.model_validate(
                {
                    **{k: floor[k] for k in ("job_id", "revision_id", "page_index", "view")},
                    "document_id": floor["document_id"],
                    "label": floor["label"],
                    "reason": "superseded",
                    "message": "дубль плана",
                }
            )
            return built.model_copy(update={"service_sheets": [repeated]})

        with monkeypatch.context() as patch:
            patch.setattr(cad_building3d_assembly, "build_building3d", with_duplicate)
            body = (await api.get(fill)).json()
        assert body["objects"] == [] and body["skipped_sheets"] == ["дубль плана"]
        assert any("повторных планов этажа - 1" in w for w in body["warnings"])

        await db_session.execute(
            update(Document)
            .where(Document.project_id == uuid.UUID(project_id))
            .values(include_in_calc_override=False)
        )
        await db_session.commit()
        body = (await api.get(fill)).json()
        assert body["objects"] == []
        assert len(body["skipped_sheets"]) == 1
        assert body["skipped_sheets"][0].endswith("документ убран из расчёта")
        assert any("листов документов вне расчёта - 1" in w for w in body["warnings"])
        building = (await api.get(building_url)).json()
        assert building["floors"] == []
        assert [s["reason"] for s in building["service_sheets"]] == ["not_in_calc"]


async def test_general_plan_adds_only_what_its_parts_do_not_have(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    walls_tools: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Общий план этажа: остаток складывается, посчитанное на планах частей - нет."""
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        fill = f"/api/v1/projects/{project_id}/vor/fill"
        before = {o["group_key"]: o for o in (await api.get(fill)).json()["objects"]}
        assert {"masonry|200|", "masonry|100|", "door||1000x2100"} <= set(before)
        floor = (await api.get(f"/api/v1/projects/{project_id}/cad/building3d")).json()["floors"][0]
        address = {k: floor[k] for k in ("job_id", "revision_id", "page_index", "view", "label")}
        real = cad_building3d_assembly.build_building3d

        def patched(update: dict[str, Any]) -> Callable[..., Any]:
            async def build(*args: Any, **kwargs: Any) -> Any:
                return (await real(*args, **kwargs)).model_copy(update=update)

            return build

        reduced = CadBuilding3dReducedSheetRead.model_validate(
            {**address, "excluded_ids": ["aaaaaaaaaaaa", "door00000001"], "message": "остаток"}
        )
        warning = CadBuilding3dWarningRead(code=CODE_REDUCED, message="остаток")
        with monkeypatch.context() as patch:
            patch.setattr(
                cad_building3d_assembly,
                "build_building3d",
                patched({"reduced_sheets": [reduced], "warnings": [warning]}),
            )
            body = (await api.get(fill)).json()
        after = {o["group_key"]: o for o in body["objects"]}
        assert set(before) - set(after) == {"masonry|200|", "door||1000x2100"}
        for key in after:
            assert after[key]["quantities"] == before[key]["quantities"], key
            assert after[key]["sources"][0]["note"] == cad_vor_collect.OVERVIEW_NOTE
        assert "остаток" in body["warnings"]
        # Параметры конструкций сверены по полному файлу: без вычета всё возвращается.
        assert {o["group_key"]: o for o in (await api.get(fill)).json()["objects"]} == before

        covered = CadBuilding3dServiceSheetRead.model_validate(
            {
                **address,
                "document_id": floor["document_id"],
                "reason": "covered_by_parts",
                "message": "всё на частях",
            }
        )
        with monkeypatch.context() as patch:
            patch.setattr(
                cad_building3d_assembly,
                "build_building3d",
                patched({"service_sheets": [covered]}),
            )
            body = (await api.get(fill)).json()
        assert body["objects"] == [] and body["skipped_sheets"] == ["всё на частях"]
        assert any("посчитанных по планам частей - 1" in w for w in body["warnings"])


async def test_fill_routes_are_closed_without_flag(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
) -> None:
    from tests.test_cad_vor_api import vor_settings

    fake = str(uuid.uuid4())
    async with build_api(make_context(), settings=vor_settings(flag=False)) as api:
        for method, url in (
            ("get", f"/api/v1/projects/{fake}/vor/fill"),
            ("post", f"/api/v1/projects/{fake}/vor/fill/export"),
            ("get", f"/api/v1/projects/{fake}/vor/fill/files/20200101T000000Z"),
        ):
            response = await api.request(method, url)
            assert response.status_code == 403, url
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED", url
