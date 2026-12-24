"""Общий план этажа и планы его частей «в осях»: каждый участок складывается один раз."""

from __future__ import annotations

import dataclasses
import json
import uuid
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_building3d import CadBuilding3dRead
from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_floor3d import WallsFloorExtras
from app.services import (
    cad_axis_coordination_jobs,
    cad_building3d_grid,
    cad_constructions,
    cad_plan_parts,
    cad_project_levels,
    cad_site_pins,
)
from app.services import cad_building3d as b3d
from app.services import cad_building3d_assembly as assembly
from app.services import cad_building3d_overviews as overviews
from tests.conftest import FakeObjectStorage
from tests.test_cad_building3d import FRAME, axes_block, sheet
from tests.test_cad_floor3d import BASE, heights, raw_document
from tests.test_cad_site_cores import moved, wall

DOCUMENT = uuid.uuid4()
OVERVIEW_TITLE = "Стилобат. План 2 этажа"
LEFT_TITLE = "Стилобат. План 2 этажа в осях 1-4"
RIGHT_TITLE = "Стилобат. План 2 этажа в осях 4-7"
GRID_X = {str(i + 1): 6000.0 * i for i in range(7)}
GRID_Y = {"А": 0.0, "Б": 6000.0, "В": 12000.0}

Walls = dict[str, list[tuple[float, float]]]

# Левая половина этажа (x 0-18 м) и правая (18-36 м): стены разные, участки не пересекаются.
LEFT: Walls = {
    "l1": wall(500, 500, 12000, 300),
    "l2": wall(1000, 2000, 9000, 300, 90),
    "l3": wall(6000, 4000, 7000, 400),
    "l4": wall(15000, 3000, 6000, 200, 90),
}
RIGHT: Walls = {
    "r1": wall(20000, 700, 9000, 300),
    "r2": wall(24000, 2500, 8000, 300, 90),
    "r3": wall(26000, 6000, 8000, 400),
    "r4": wall(34000, 1000, 9000, 200, 90),
}


def rect(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


LEFT_SLAB = rect(0, 0, 18000, 12000)
RIGHT_SLAB = rect(18000, 0, 36000, 12000)
WHOLE_SLAB = rect(0, 0, 36000, 12000)


def raw_plan(
    walls: Walls,
    slabs: list[list[list[float]]],
    *,
    prefix: str = "",
    floors: tuple[int, ...] = (2,),
    corps: str | None = None,
    elevation: int | None = BASE,
    axes: tuple[dict[str, float], dict[str, float]] | None = (GRID_X, GRID_Y),
    turn: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict[str, Any]:
    """walls.json листа; `turn` - поворот и сдвиг чертежа на листе (оси задаются отдельно)."""
    title = {"corps": corps, "section": None, "floors": list(floors), "text": None, "kind": "floor"}
    raw = raw_document(title=title, floor_elevation_mm=elevation)
    raw["heights"] = heights(title=title, floor_elevation_mm=elevation)
    template = raw["constructions"][0]
    raw["constructions"] = [
        {
            **template,
            "id": f"{prefix}{key}",
            "kind": "monolith_wall" if key.endswith(("1", "2", "3")) else "masonry",
            "polygon": {"shell": [list(p) for p in moved([ring], *turn)[0]], "holes": []},
        }
        for key, ring in walls.items()
    ]
    first = next(iter(walls))
    raw["openings"] = [
        {
            **raw["openings"][0],
            "id": f"{prefix}door-{first}",
            "host_id": f"{prefix}{first}",
            "adjacent_ids": [f"{prefix}{first}"],
            "center": list(moved([walls[first]], *turn)[0][0]),
        }
    ]
    if axes is not None:
        raw["axes"] = axes_block(*axes)
    rings = [[list(p) for p in moved([[(x, y) for x, y in s]], *turn)[0]] for s in slabs]
    if rings:
        raw["slab"] = {
            "shell": rings[0],
            "area_mm2": 1.0,
            "parts": [{"shell": ring, "area_mm2": 1.0} for ring in rings],
        }
    return raw


def ref(title: str | None, order: int, **patch: Any) -> b3d.SheetRef:
    return dataclasses.replace(
        sheet(order=(0.0, 0.0, order, 1)),
        **{
            "document_id": DOCUMENT,
            "stamp_title": title,
            "label": f"АР3 · лист {order}",
            "passport_kind": "floor_plan",
            "plan_parts": True,
            **patch,
        },
    )


def item_of(title: str | None, order: int, raw: dict[str, Any], **patch: Any) -> b3d.BuiltFloor:
    source = ref(title, order, **patch)
    loaded = b3d._sheet_floor(source, raw, FRAME, None, True)
    assert loaded.floor is not None
    return b3d.BuiltFloor(
        loaded.floor,
        source.order,
        loaded.axes,
        loaded.cores,
        loaded.typical,
        plan=overviews.plan_sheet(
            source, assembly._sheet_floors(source, loaded), loaded.footprints
        ),
    )


def overview(order: int = 11, slabs: list[list[list[float]]] | None = None, **raw: Any) -> Any:
    return item_of(
        OVERVIEW_TITLE,
        order,
        raw_plan({**LEFT, **RIGHT}, [WHOLE_SLAB] if slabs is None else slabs, prefix="o", **raw),
    )


def left(order: int = 12, title: str | None = LEFT_TITLE, **raw: Any) -> b3d.BuiltFloor:
    return item_of(title, order, raw_plan(LEFT, [LEFT_SLAB], **raw))


def right(order: int = 13, title: str | None = RIGHT_TITLE, **raw: Any) -> b3d.BuiltFloor:
    return item_of(title, order, raw_plan(RIGHT, [RIGHT_SLAB], **raw))


def counted(stack: assembly.Stack, items: list[b3d.BuiltFloor]) -> list[str]:
    """Стены, которые складываются, без приставки листа: повтор значил бы двойной счёт."""
    result: list[str] = []
    for index in stack.kept:
        found = stack.overviews.get(index)
        gone = found.excluded if found is not None else frozenset()
        plan = items[index].plan
        assert plan is not None
        result += [
            f.id.removeprefix("o") for f in plan.footprints if f.kind == "wall" and f.id not in gone
        ]
    return sorted(result)


ALL = sorted([*LEFT, *RIGHT])


# ------------------------------------------------------------------ правило


def test_overview_covered_by_all_its_parts_leaves_the_building() -> None:
    items = [overview(), left(), right()]
    stack = assembly.build_stack(items)
    assert stack.overviews[0].covered and stack.overviews[0].parts == (1, 2)
    assert stack.kept == [1, 2] and len(stack.floors) == 2
    assert counted(stack, items) == ALL


def test_parts_stay_on_their_places_after_the_overview_is_dropped() -> None:
    """Части не перекрывают друг друга: совмещены они через общий план и без него не расходятся."""
    items = [overview(), left(), right()]
    stack = assembly.build_stack(items)
    before = assembly.build_stack([dataclasses.replace(item, plan=None) for item in items])
    assert len(stack.groups) == 1
    assert [(f.group_key, f.offset_mm, f.alignment) for f in stack.real] == [
        (f.group_key, f.offset_mm, f.alignment) for f in before.real[1:]
    ]
    assert all(f.alignment == "axes" for f in stack.real)


@pytest.mark.parametrize("slabs", [[WHOLE_SLAB], [LEFT_SLAB, RIGHT_SLAB]])
def test_region_of_a_missing_part_stays_on_the_overview(slabs: list[list[list[float]]]) -> None:
    """Лист левой части не построен: её стены складываются с общего плана, правые - с части."""
    items = [overview(slabs=slabs), right()]
    stack = assembly.build_stack(items)
    found = stack.overviews[0]
    assert stack.kept == [0, 1] and counted(stack, items) == ALL
    assert {"or1", "or2", "or3", "or4"} <= found.excluded and not found.covered
    floor = stack.real[0]
    assert sorted(w.id for w in floor.walls or []) == ["ol1", "ol2", "ol3", "ol4"]
    if len(slabs) == 2:
        # Плита из частей делится по частям, в 3D остаётся левая.
        assert found.shared == 0 and len(found.excluded & {"slab", "slab-2"}) == 1
        assert max(p[0] for p in floor.outline) - min(p[0] for p in floor.outline) == 18000
    else:
        # Одну плиту на весь этаж не разрезать: она остаётся целиком и названа.
        assert found.shared == 1 and "slab" not in found.excluded


def test_opening_follows_its_wall() -> None:
    """Дверь стены, посчитанной на части, с общего плана не складывается; остальные остаются."""
    only_left = assembly.build_stack([overview(), left()]).overviews[0]
    assert "odoor-l1" in only_left.excluded
    only_right = assembly.build_stack([overview(), right()]).overviews[0]
    assert "odoor-l1" not in only_right.excluded


def test_wall_crossing_the_border_of_a_missing_part_stays_whole_and_is_reported() -> None:
    long = {**RIGHT, "l9": wall(10000, 11000, 16000, 300)}
    whole = item_of(
        OVERVIEW_TITLE, 11, raw_plan({**LEFT, **long}, [LEFT_SLAB, RIGHT_SLAB], prefix="o")
    )
    piece = item_of(
        RIGHT_TITLE,
        13,
        raw_plan({**RIGHT, "r9": wall(18000, 11000, 8000, 300)}, [RIGHT_SLAB]),
    )
    found = assembly.build_stack([whole, piece]).overviews[0]
    assert "ol9" not in found.excluded and found.shared == 1


@pytest.mark.parametrize("patch", [{"floors": (3,)}, {"floors": ()}])
def test_parts_of_another_floor_do_not_replace_the_overview(patch: dict[str, Any]) -> None:
    """Стены идут по этажам друг над другом: совпадение в плане не делает этаж тем же."""
    items = [
        overview(),
        left(elevation=BASE + 3300, **patch),
        right(elevation=BASE + 3300, **patch),
    ]
    stack = assembly.build_stack(items)
    assert stack.overviews == {} and stack.kept == [0, 1, 2]


def test_floor_number_is_stronger_than_a_diverging_elevation() -> None:
    items = [overview(), left(elevation=BASE + 1950), right(elevation=BASE + 2250)]
    assert assembly.build_stack(items).kept == [1, 2]


def test_parts_of_another_corps_or_document_do_not_replace_the_overview() -> None:
    corps = overview(corps="7")
    stack = assembly.build_stack([corps, left(corps="8"), right(corps="8")])
    assert stack.overviews == {} and stack.kept == [0, 1, 2]
    foreign = item_of(LEFT_TITLE, 12, raw_plan(LEFT, []), document_id=uuid.uuid4())
    stack = assembly.build_stack([overview(), foreign])
    assert stack.overviews == {}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, set()),
        ("7", {"7"}),
        ("1, 2", {"1", "2"}),
        ("12-14", {"12", "13", "14"}),
        ("А", {"а"}),
    ],
)
def test_corps_list_is_read_as_a_set(value: str | None, expected: set[str]) -> None:
    assert overviews._names(value) == expected


def test_corps_plan_next_to_a_general_plan_counts_its_part_too() -> None:
    """План корпуса без «в осях» рядом с частями: его стены общий план тоже не повторяет."""
    items = [overview(), left(), right(title="Корпус 9. План 2 этажа", corps="9")]
    stack = assembly.build_stack(items)
    assert stack.overviews[0].covered and stack.kept == [1, 2]


def test_part_turned_on_its_sheet_is_found_by_place_on_site() -> None:
    """Часть начерчена под углом, общих осей нет: место - по постановке на объект."""
    turned = right(corps="3", axes=None, turn=(27.0, 5000.0, -3000.0))
    items = [overview(), left(), turned]
    aligned = b3d.align_floors(items)
    back = cad_plan_parts.Move(0.0, 0.0, 0.0).into(cad_plan_parts.Move(27.0, 5000.0, -3000.0))
    floors = list(aligned)
    floors[2] = b3d._rotated(items[2].floor, back.rotation_deg, back.dx, back.dy).model_copy(
        update={"alignment": "reference"}
    )
    groups = frozenset(f.group_key for f in floors)
    found = overviews.find_overviews(items, aligned, {}, lambda: (floors, groups))
    assert found[0].covered and found[0].unproven == ()


# ------------------------------------------------------------------ место не доказано


def test_part_without_a_known_place_changes_nothing_but_is_named() -> None:
    items = [overview(), left(axes=None), right(axes=None)]
    stack = assembly.build_stack(items)
    found = stack.overviews[0]
    assert stack.kept == [0, 1, 2] and not found.excluded and found.unproven == (1, 2)


def test_wrong_place_is_rejected_by_walls() -> None:
    """Оси прочитаны со сдвигом на пролёт: стены листов не совпадают - вычитать нечего."""
    shifted = {label: value - 6000.0 for label, value in GRID_X.items()}
    items = [overview(), left(axes=(shifted, GRID_Y))]
    found = assembly.build_stack(items).overviews[0]
    assert not found.excluded and found.unproven == (1,)


@pytest.mark.parametrize(
    ("walls", "left_found"),
    [
        ({"l9": wall(500, 500, 400, 300)}, True),
        # Единственная стена общего плана стоит там, где на части стен нет: место не принято.
        ({"l9": wall(12000, 9000, 400, 300)}, False),
    ],
)
def test_overview_with_hardly_any_walls_is_placed_by_axes_and_slabs(
    walls: Walls, left_found: bool
) -> None:
    """На общем плане почти одна плита: место части дают общие оси и согласие плит."""
    items = [
        item_of(OVERVIEW_TITLE, 11, raw_plan(walls, [LEFT_SLAB, RIGHT_SLAB], prefix="o")),
        left(),
        right(),
    ]
    found = assembly.build_stack(items).overviews[0]
    assert found.parts == ((1, 2) if left_found else (2,))
    assert found.unproven == (() if left_found else (1,))
    assert found.covered == left_found and len(found.excluded) >= 1
    # Без общих осей или с плитой мимо общего плана места по-прежнему нет.
    for part in (
        left(axes=None),
        item_of(LEFT_TITLE, 12, raw_plan(LEFT, [rect(-9000, 0, 9000, 12000)])),
    ):
        found = assembly.build_stack([items[0], part]).overviews[0]
        assert not found.excluded and found.unproven == (1,)


# ------------------------------------------------------------------ прежние правила


def test_part_dropped_as_a_duplicate_returns_only_with_its_whole_region() -> None:
    """Прежнее правило сняло часть как дубль общего плана: участок всё равно считается один раз."""
    items = [overview(slabs=[LEFT_SLAB, RIGHT_SLAB]), right()]
    aligned = b3d.align_floors(items)
    dropped = {1: 0}
    found = overviews.find_overviews(items, aligned, dropped, lambda: (aligned, frozenset()))
    assert found[0].parts == (1,) and "or1" in found[0].excluded
    whole = [overview(), right()]
    aligned = b3d.align_floors(whole)
    # Одна плита на весь этаж осталась бы и на общем плане: часть остаётся снятой, вычета нет.
    assert overviews.find_overviews(whole, aligned, dropped, lambda: (aligned, frozenset())) == {}


def test_sheets_without_axis_range_titles_keep_the_previous_result() -> None:
    plain = [
        dataclasses.replace(item, plan=None)
        for item in (overview(), left(title="План"), right(title="План"))
    ]
    titled = [overview(), left(title="План"), right(title="План")]
    first, second = assembly.build_stack(plain), assembly.build_stack(titled)
    assert first.overviews == second.overviews == {}
    assert (first.kept, first.superseded) == (second.kept, second.superseded)
    assert first.floors == [
        f.model_copy(update={"job_id": g.job_id, "revision_id": g.revision_id})
        for f, g in zip(second.floors, first.floors, strict=True)
    ]


def test_only_sheets_of_the_same_document_and_floor_get_footprints() -> None:
    def named(title: str | None, floor: int | None, **patch: Any) -> b3d.SheetRef:
        return ref(title, 1, plan_parts=False, passport_floor_from=floor, **patch)

    refs = [
        named(LEFT_TITLE, 2),
        named(OVERVIEW_TITLE, 2),
        named(OVERVIEW_TITLE, None),
        named("Стилобат. План 5 этажа", 5),
        named(OVERVIEW_TITLE, 2, document_id=uuid.uuid4()),
        named(RIGHT_TITLE, 2, walls_key=None),
    ]
    marked = overviews.mark_plan_sheets(refs)
    assert [s.plan_parts for s in marked] == [True, True, True, False, False, False]
    assert overviews.mark_plan_sheets(refs[1:5]) == refs[1:5]
    assert overviews.unbuilt_parts(refs, refs[1]) == [refs[5]]


# ------------------------------------------------------------------ расчёт листа


def test_sheet_totals_without_items_counted_elsewhere() -> None:
    raw = raw_plan({**LEFT, **RIGHT}, [])
    document = WallsDocument.model_validate(raw)
    rest = cad_constructions.without_items(document, frozenset({"l1", "door-l1"}))
    assert [c.id for c in rest.constructions] == ["l2", "l3", "l4", *RIGHT]
    assert rest.openings == [] and len(document.openings) == 1


def test_footprints_use_the_same_addresses_as_the_sheet_calculation() -> None:
    raw = raw_plan(LEFT, [LEFT_SLAB, WHOLE_SLAB])
    raw["slab"]["shell"] = WHOLE_SLAB
    prints = cad_plan_parts.footprints(
        WallsDocument.model_validate(raw), WallsFloorExtras.model_validate(raw)
    )
    assert {f.id for f in prints if f.kind == "slab"} == {"slab", "slab-1"}
    main = next(f for f in prints if f.id == "slab")
    assert max(x for x, _ in main.rings[0]) == 36000


# ------------------------------------------------------------------ ответ «Здания»


async def _nothing(*_args: object, **_kwargs: object) -> Any:
    return None


async def _building(
    monkeypatch: pytest.MonkeyPatch,
    plans: list[tuple[str, dict[str, Any] | None, dict[str, Any]]],
    *,
    all_sections: bool = False,
) -> CadBuilding3dRead:
    b3d.floor_cache.clear()
    storage = FakeObjectStorage()
    refs: list[b3d.SheetRef] = []
    for number, (title, raw, patch) in enumerate(plans, start=11):
        key = None if raw is None else f"walls-{number}"
        if raw is not None and key is not None:
            await storage.put_bytes(
                key, json.dumps(raw).encode("utf-8"), content_type="application/json"
            )
        refs.append(
            ref(title, number, plan_parts=False, walls_key=key, passport_floor_from=2, **patch)
        )

    async def collect(
        *_args: object, **_kwargs: object
    ) -> tuple[list[b3d.SheetRef], list[Any], None]:
        return refs, [], None

    async def frame(*_args: object, **_kwargs: object) -> tuple[Any, bool]:
        return FRAME, True

    monkeypatch.setattr(b3d, "collect_sheets", collect)
    monkeypatch.setattr(b3d, "_read_frame", frame)
    monkeypatch.setattr(assembly, "collect_missing_plans", AsyncMock(return_value=[]))
    monkeypatch.setattr(cad_site_pins, "active_site_pins", AsyncMock(return_value=[]))
    monkeypatch.setattr(cad_project_levels, "load_project_levels", AsyncMock(return_value={}))
    monkeypatch.setattr(cad_axis_coordination_jobs, "load_hints", AsyncMock(return_value={}))
    monkeypatch.setattr(cad_building3d_grid, "load_model_reference", _nothing)
    body = await assembly.build_building3d(
        cast(AsyncSession, object()),
        storage,
        workspace_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        all_sections=all_sections,
    )
    b3d.floor_cache.clear()
    return body


WHOLE = raw_plan({**LEFT, **RIGHT}, [LEFT_SLAB, RIGHT_SLAB], prefix="o")
LEFT_RAW = raw_plan(LEFT, [LEFT_SLAB])
RIGHT_RAW = raw_plan(RIGHT, [RIGHT_SLAB])


async def test_covered_overview_is_a_service_sheet(monkeypatch: pytest.MonkeyPatch) -> None:
    plans = [(OVERVIEW_TITLE, WHOLE, {}), (LEFT_TITLE, LEFT_RAW, {}), (RIGHT_TITLE, RIGHT_RAW, {})]
    body = await _building(monkeypatch, plans)
    assert [(s.reason, s.page_index) for s in body.service_sheets] == [("covered_by_parts", 11)]
    assert "АР3 · лист 12; АР3 · лист 13" in body.service_sheets[0].message
    assert len(body.floors) == 2 and body.reduced_sheets == []
    # Контексту объекта нужны привязки всех листов: общий план там остаётся.
    assert len((await _building(monkeypatch, plans, all_sections=True)).floors) == 3


async def test_overview_with_an_unbuilt_part_is_counted_by_its_remainder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = await _building(
        monkeypatch,
        [(OVERVIEW_TITLE, WHOLE, {}), (LEFT_TITLE, None, {}), (RIGHT_TITLE, RIGHT_RAW, {})],
    )
    (reduced,) = body.reduced_sheets
    assert reduced.page_index == 11 and {"or1", "or2", "or3", "or4"} <= set(reduced.excluded_ids)
    (warning,) = [w for w in body.warnings if w.code == overviews.CODE_REDUCED]
    assert warning.message == reduced.message
    assert "Планы частей без конструкций: АР3 · лист 12" in reduced.message
    assert "двойной счёт" not in reduced.message


async def test_part_calculated_without_constructions_is_unbuilt_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Расчёт части прошёл, но стен не нашёл: её участок остаётся на общем плане, лист назван."""
    empty = {**raw_plan(LEFT, []), "constructions": [], "openings": []}
    body = await _building(
        monkeypatch,
        [(OVERVIEW_TITLE, WHOLE, {}), (LEFT_TITLE, empty, {}), (RIGHT_TITLE, RIGHT_RAW, {})],
    )
    (reduced,) = body.reduced_sheets
    assert not {"ol1", "ol2", "ol3", "ol4"} & set(reduced.excluded_ids)
    assert "or1" in reduced.excluded_ids
    assert "Планы частей без конструкций: АР3 · лист 12" in reduced.message


async def test_human_decision_is_stronger_than_the_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    # Документ без раздела, включённый человеком, складывается всегда: не убрано, но помечено.
    forced: dict[str, Any] = {"section": "other", "include_override": True}
    body = await _building(
        monkeypatch,
        [
            (OVERVIEW_TITLE, WHOLE, forced),
            (LEFT_TITLE, LEFT_RAW, forced),
            (RIGHT_TITLE, RIGHT_RAW, forced),
        ],
    )
    assert body.reduced_sheets == [] and "covered_by_parts" not in {
        s.reason for s in body.service_sheets
    }
    assert overviews.CODE_FORCED in {w.code for w in body.warnings}
    # Убранный из расчёта документ не складывается и общий план другого документа не вытесняет.
    removed = {"include_override": False, "document_id": uuid.uuid4()}
    body = await _building(
        monkeypatch, [(OVERVIEW_TITLE, WHOLE, {}), (LEFT_TITLE, LEFT_RAW, removed)]
    )
    assert [s.reason for s in body.service_sheets] == ["not_in_calc"]
    assert len(body.floors) == 1 and body.reduced_sheets == []


async def test_returned_ar_document_does_not_double_the_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """«Убрать» и снова «В расчёт» пишет `True`: у опознанного раздела это не второй счёт этажа."""
    returned: dict[str, Any] = {"include_override": True}
    body = await _building(
        monkeypatch,
        [
            (OVERVIEW_TITLE, WHOLE, returned),
            (LEFT_TITLE, LEFT_RAW, returned),
            (RIGHT_TITLE, RIGHT_RAW, returned),
        ],
    )
    assert [s.reason for s in body.service_sheets] == ["covered_by_parts"]
