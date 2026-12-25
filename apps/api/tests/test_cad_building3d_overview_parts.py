"""Общий план этажа (ADR-0065): незакрытая доля плиты и место части по стенам."""

from __future__ import annotations

import dataclasses
import json
import math
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import cad_vor_collect
from app.contracts.cad_building3d import CadBuilding3dReducedSheetRead, CadBuilding3dWarningRead
from app.contracts.cad_constructions import (
    CadConstructionProps,
    CadSheetLevelsRead,
    WallsDocument,
)
from app.services import cad_building3d as b3d
from app.services import cad_building3d_assembly as assembly
from app.services import cad_building3d_overviews as overviews
from app.services import cad_constructions, vor_fill
from app.services import cad_plan_parts as parts
from app.services import cad_plan_parts_walls as by_walls
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_building3d_overviews import (
    ALL,
    FOREIGN,
    LEFT,
    LEFT_SLAB,
    LEFT_TITLE,
    OVERVIEW_TITLE,
    RIGHT,
    RIGHT_SLAB,
    RIGHT_TITLE,
    WHOLE_SLAB,
    Walls,
    _building,
    counted,
    item_of,
    left,
    overview,
    raw_plan,
    rect,
    right,
)
from tests.test_cad_constructions_api import _ready_sheet, walls_settings
from tests.test_cad_site_cores import wall
from tests.test_cad_vor_api import walls_tools  # noqa: F401


def _plate(*points: tuple[float, float], key: str = "slab") -> parts.Footprint:
    return parts.Footprint(key, "slab", (tuple((round(x), round(y)) for x, y in points),))


def _box(x0: float, y0: float, x1: float, y1: float, key: str = "slab") -> parts.Footprint:
    return _plate((x0, y0), (x1, y0), (x1, y1), (x0, y1), key=key)


# ------------------------------------------------------------------ доля плиты


L_SHAPE = ((0, 0), (30000, 0), (30000, 10000), (10000, 10000), (10000, 20000), (0, 20000))


@pytest.mark.parametrize(
    ("item", "slabs", "expected"),
    [
        (_box(0, 0, 36000, 12000), [_box(0, 0, 18000, 12000)], 0.5),
        # Г-образный контур: из 400 м² закрыто 300.
        (_plate(*L_SHAPE), [_box(0, 0, 20000, 20000)], 0.25),
        # Перекрывающиеся части не вычитаются дважды.
        (
            _box(0, 0, 40000, 10000),
            [_box(0, 0, 20000, 10000), _box(10000, 0, 30000, 10000)],
            0.25,
        ),
        # Косой край и высота не кратна шагу строк.
        (_box(0, 0, 36000, 12030), [_plate((0, 0), (36000, 0), (0, 12030))], 0.5),
        (_box(0, 0, 36000, 12000), [], 1.0),
        (_box(0, 0, 36000, 12000), [_box(0, 0, 36000, 12000)], 0.0),
    ],
)
def test_uncovered_share_of_a_slab(
    item: parts.Footprint, slabs: list[parts.Footprint], expected: float
) -> None:
    share = parts.uncovered_share(item, [slab.rings[0] for slab in slabs])
    assert share == pytest.approx(expected, abs=0.005)


@pytest.mark.parametrize(
    ("width", "excluded", "slab_left"),
    [
        (2900.0, False, {}),
        (18000.0, False, {"slab": 0.5}),
        (33000.0, True, {}),
    ],
)
def test_thresholds_of_the_covered_share(
    width: float, excluded: bool, slab_left: dict[str, float]
) -> None:
    plan = parts.PlanSheet(uuid.uuid4(), False, frozenset({2}), False, (_box(0, 0, 36000, 12000),))
    split = overviews._compare(plan, {1: parts.region_of([_box(0, 0, width, 12000)])})
    assert split.slab_left == slab_left
    assert ("slab" in split.excluded) == excluded
    assert split.shared == []


def test_partly_covered_slab_is_not_shared_any_more() -> None:
    items = [overview(), right()]
    found = assembly.build_stack(items).overviews[0]
    assert found.slab_left == {"slab": 0.5} and found.slab_covered == 50
    assert "slab" not in found.excluded and found.shared == 0 and not found.covered


async def test_building_reports_the_slab_share(monkeypatch: pytest.MonkeyPatch) -> None:
    whole = raw_plan({**LEFT, **RIGHT}, [WHOLE_SLAB], prefix="o")
    body = await _building(
        monkeypatch,
        [(OVERVIEW_TITLE, whole, {}), (RIGHT_TITLE, raw_plan(RIGHT, [RIGHT_SLAB]), {})],
    )
    (reduced,) = body.reduced_sheets
    assert reduced.slab_left == {"slab": 0.5} and "slab" not in reduced.excluded_ids
    assert (
        "Плита общего плана учтена частью: 50 % площади стоит на планах частей" in reduced.message
    )
    assert "двойной счёт" not in reduced.message
    # В 3D плита общего плана остаётся целой.
    floor = next(f for f in body.floors if f.page_index == 11)
    assert max(p[0] for p in floor.outline) - min(p[0] for p in floor.outline) == 36000


def test_accepted_slab_with_manual_thickness_is_reduced_consistently() -> None:
    document = WallsDocument.model_validate(raw_plan(LEFT, []))
    shell = rect(0, 0, 20000, 20000)
    hole = (rect(0, 0, 5000, 2000), 1e7)
    slab = cad_constructions.SlabInput("slab", shell, 4e8, [hole], share=0.5)
    props = {"slab": (CadConstructionProps(thickness_override_mm=250), True)}
    levels = CadSheetLevelsRead(floor_height_mm=None, slab_thickness_mm=None, door_height_mm=None)
    result = cad_constructions.compute_sheet(document, props, levels, None, [slab])
    read = next(c for c in result.constructions if c.id == "slab")
    assert read.accepted and read.area_plan_m2 == 195.0
    assert read.computed.volume_m3 == pytest.approx(48.75)
    (total,) = [t for t in result.totals if t.kind == "floor_slab"]
    assert total.area_m2 == 195.0 and total.volume_m3 == pytest.approx(48.75)
    source = vor_fill.SheetSource("лист", uuid.uuid4(), 0, 0, revision_id=uuid.uuid4())
    objects = vor_fill.build_objects([vor_fill.SheetObjects.from_result(source, result)], [])
    (row,) = [o for o in objects if o.group_key.startswith("floor_slab")]
    values = {q.unit: q.value for q in row.quantities}
    assert values["m2"] == 195.0 and values["m3"] == pytest.approx(48.75)


async def test_vor_takes_only_the_uncovered_part_of_the_slab(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    walls_tools: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        (key,) = [k for k in fake_storage.objects if k.endswith("/walls.json")]
        raw = json.loads(fake_storage.objects[key])
        shell = rect(0, 0, 10000, 10000)
        raw["slab"] = {
            "shell": shell,
            "area_mm2": 1e8,
            "parts": [{"shell": shell, "area_mm2": 1e8}],
        }
        fake_storage.objects[key] = json.dumps(raw).encode("utf-8")
        fill = f"/api/v1/projects/{project_id}/vor/fill"

        async def slab_row() -> dict[str, Any]:
            objects = (await api.get(fill)).json()["objects"]
            return next(o for o in objects if o["group_key"].startswith("floor_slab"))

        def values(row: dict[str, Any]) -> dict[str, float]:
            return {q["unit"]: q["value"] for q in row["quantities"]}

        before = await slab_row()
        floor = (await api.get(f"/api/v1/projects/{project_id}/cad/building3d")).json()["floors"][0]
        address = {k: floor[k] for k in ("job_id", "revision_id", "page_index", "view", "label")}
        reduced = CadBuilding3dReducedSheetRead.model_validate(
            {**address, "excluded_ids": [], "slab_left": {"slab": 0.25}, "message": "частью"}
        )
        warning = CadBuilding3dWarningRead(code=overviews.CODE_REDUCED, message="частью")
        real = assembly.build_building3d

        async def patched(*args: Any, **kwargs: Any) -> Any:
            body = await real(*args, **kwargs)
            return body.model_copy(update={"reduced_sheets": [reduced], "warnings": [warning]})

        monkeypatch.setattr(assembly, "build_building3d", patched)
        after = await slab_row()
        assert values(before)["m2"] == 100.0
        for unit, value in values(after).items():
            assert value == pytest.approx(values(before)[unit] * 0.25), unit
        assert after["sources"][0]["note"] == cad_vor_collect.SLAB_NOTE


# ------------------------------------------------------------------ место по стенам


def noisy(raw: dict[str, Any], amplitude: float = 10.0) -> dict[str, Any]:
    step = 0

    def shake(value: float) -> float:
        nonlocal step
        step += 1
        # Шум без генератора случайных чисел: одинаков в каждом прогоне.
        return value + amplitude * math.sin(12.9898 * step)

    for item in raw["constructions"]:
        item["polygon"]["shell"] = [
            [shake(value) for value in point] for point in item["polygon"]["shell"]
        ]
    return raw


def test_part_without_axes_is_found_by_walls_turned_and_shifted() -> None:
    turn = (90.0, 5000.0, -3000.0)
    raw = noisy(raw_plan(RIGHT, [RIGHT_SLAB], axes=None, turn=turn))
    items = [overview(), left(), item_of(RIGHT_TITLE, 13, raw)]
    stack = assembly.build_stack(items)
    found = stack.overviews[0]
    assert found.by_walls == (2,) and found.unproven == () and found.covered
    assert counted(stack, items) == ALL
    plan, part = items[0].plan, items[2].plan
    assert plan is not None and part is not None
    places = by_walls.wall_places(plan.footprints, part.footprints)
    best = by_walls.choose(places, parts.Region())
    assert best is not None and best.move.rotation_deg == 270.0
    # Обратный перевод: поворот на -90 и тот же сдвиг, повёрнутый назад.
    assert (best.move.dx, best.move.dy) == pytest.approx((3000.0, 5000.0), abs=30.0)


def test_unbuilt_part_is_not_lost_when_the_other_is_found_by_walls() -> None:
    items = [overview(), right(axes=None)]
    stack = assembly.build_stack(items)
    found = stack.overviews[0]
    assert found.by_walls == (1,) and counted(stack, items) == ALL
    assert {"or1", "or2", "or3", "or4"} <= found.excluded
    assert not {"ol1", "ol2", "ol3", "ol4"} & found.excluded


SHIFT = 20000.0
SECOND: Walls = {f"m{key[1:]}": [(x + SHIFT, y) for x, y in ring] for key, ring in LEFT.items()}


def _twins() -> Any:
    """Общий план из двух одинаковых секций."""
    slabs = [LEFT_SLAB, rect(SHIFT, 0, SHIFT + 18000, 12000)]
    return item_of(OVERVIEW_TITLE, 11, raw_plan({**LEFT, **SECOND}, slabs, prefix="o"))


def test_two_identical_sections_leave_the_part_without_a_place() -> None:
    found = assembly.build_stack([_twins(), left(axes=None)]).overviews[0]
    assert not found.excluded and not found.slab_left and found.unproven == (1,)


def test_occupied_section_leaves_the_other_one_to_the_part() -> None:
    second = item_of(RIGHT_TITLE, 13, raw_plan(SECOND, [rect(SHIFT, 0, SHIFT + 18000, 12000)]))
    items = [_twins(), left(axes=None), second]
    found = assembly.build_stack(items).overviews[0]
    assert found.by_walls == (1,) and found.covered and found.unproven == ()


def test_second_sheet_of_an_occupied_section_does_not_go_to_its_twin() -> None:
    """Два листа одной секции: второй не вытесняется в пустого близнеца, тот остаётся в объёмах."""
    items = [_twins(), left(), left(order=14, axes=None)]
    found = assembly.build_stack(items).overviews[0]
    assert found.parts == (1,) and found.by_walls == () and found.unproven == (2,)
    assert not {f"om{n}" for n in range(1, 5)} & found.excluded


def test_part_does_not_reduce_the_plans_of_two_different_sections() -> None:
    def section(name: str, order: int) -> Any:
        item = overview(order)
        return dataclasses.replace(item, floor=item.floor.model_copy(update={"section": name}))

    items = [section("1", 11), section("2", 12), left()]
    aligned = b3d.align_floors(items)
    found = overviews.find_overviews(items, aligned, {})
    assert set(found) == {0, 1}
    assert all(not one.excluded and one.unproven == (2,) for one in found.values())
    # Один общий план: та же часть своё место находит.
    single = [items[0], items[2]]
    found = overviews.find_overviews(single, b3d.align_floors(single), {})
    assert found[0].parts == (1,) and "ol1" in found[0].excluded


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("План 2 этажа в осях 2/А-1/Ж", "2/а-1/ж"),
        ("План в осях 1–5 / А–Г. Маркировочный", "1-5/а-г"),
        ("План в осях 1-5/А-Г Маркировочный М1:100", "1-5/а-г"),
        ("План этажа в осях 1.1-1.12/1.А-1.К (корпус 1)", "1.1-1.12/1.а-1.к"),
        ("План 2 этажа", ""),
        (None, ""),
    ],
)
def test_axes_range_of_a_part_title(title: str | None, expected: str) -> None:
    assert parts.axes_range(title) == expected


def test_symmetric_plan_is_not_placed() -> None:
    """Поворот на 180° даёт тот же рисунок стен: какая сторона где - не известно."""
    half = {"l1": wall(2000, 1000, 12000, 300), "l2": wall(5000, 3000, 9000, 400)}
    mirrored = {
        f"m{key[1:]}": [(18000 - x, 12000 - y) for x, y in ring] for key, ring in half.items()
    }
    walls = {**half, **mirrored}
    # Одна стена в стороне: общий план больше части и сам не симметричен.
    larger = {**walls, "l9": wall(30000, 1000, 5100, 200, 90)}
    whole = item_of(OVERVIEW_TITLE, 11, raw_plan(larger, [WHOLE_SLAB], prefix="o"))
    part = item_of(LEFT_TITLE, 12, raw_plan(walls, [LEFT_SLAB], axes=None))
    found = assembly.build_stack([whole, part]).overviews[0]
    assert not found.excluded and found.unproven == (1,)


def test_detailed_part_is_found_though_most_of_its_walls_are_not_on_the_overview() -> None:
    """На части начерчены перегородки, которых на общем плане нет: место дают общие стены."""
    extra = {f"p{n}": wall(1200 + 700 * n, 3200, 2600 + 37 * n, 100, 90) for n in range(20)}
    raw = raw_plan({**LEFT, **extra}, [LEFT_SLAB], axes=None)
    items = [overview(), right(), item_of(LEFT_TITLE, 12, raw)]
    plan, part = items[0].plan, items[2].plan
    assert plan is not None and part is not None
    whole = parts.region_of(plan.footprints)
    walls = [one for one in part.footprints if one.kind == "wall"]
    lying = sum(parts.wall_share(one, whole) >= 0.9 for one in walls)
    assert lying < 0.7 * len(walls)
    found = assembly.build_stack(items).overviews[0]
    assert found.by_walls == (2,) and found.unproven == ()


def test_packed_footprints_come_back_the_same_and_weigh_little() -> None:
    plan = overview().plan
    assert plan is not None
    packed = parts.pack(plan.footprints)
    assert packed.unpack() == plan.footprints
    points = sum(len(ring) for item in plan.footprints for ring in item.rings)
    assert packed.cost < len(plan.footprints) + points / 10


def test_foreign_plan_is_not_placed() -> None:
    foreign = {
        "l1": wall(500, 500, 10500, 300),
        "l2": wall(1000, 2000, 7800, 300, 90),
        "l3": wall(6000, 4000, 5200, 400),
        "l4": wall(15000, 3000, 4400, 200, 90),
    }
    part = item_of(LEFT_TITLE, 12, raw_plan(foreign, [LEFT_SLAB], axes=None))
    found = assembly.build_stack([overview(), part]).overviews[0]
    assert not found.excluded and not found.slab_left and found.unproven == (1,)


def test_occupied_place_is_not_given_twice() -> None:
    items = [overview(), left(), left(order=14, axes=None)]
    found = assembly.build_stack(items).overviews[0]
    assert found.parts == (1,) and found.by_walls == () and found.unproven == (2,)


@pytest.mark.parametrize(("angle", "found_by_walls"), [(90.0, True), (27.0, False)])
def test_part_of_another_group_without_axes_is_placed_only_at_a_right_angle(
    angle: float, found_by_walls: bool
) -> None:
    """Другая группа, общих осей нет: место дают стены, а они знают только прямые повороты."""
    turned = right(corps="3", axes=None, turn=(angle, 5000.0, -3000.0))
    items = [overview(), left(), turned]
    aligned = b3d.align_floors(items)
    assert aligned[2].group_key != aligned[0].group_key
    found = assembly.build_stack(items).overviews[0]
    assert found.by_walls == ((2,) if found_by_walls else ())
    assert found.unproven == (() if found_by_walls else (2,))
    assert found.covered == found_by_walls


CORPS_TITLE = "Корпус 9. План 2 этажа"


def test_corps_plan_without_axis_range_is_found_by_walls() -> None:
    items = [overview(), left(), right(title=CORPS_TITLE, corps="9", axes=None)]
    found = assembly.build_stack(items).overviews[0]
    assert found.by_walls == (2,) and found.covered and found.unproven == ()
    # Не нашёлся - предупреждения нет: о месте предупреждают только листы «в осях».
    foreign = item_of(CORPS_TITLE, 13, raw_plan(FOREIGN, [RIGHT_SLAB], axes=None, corps="9"))
    found = assembly.build_stack([overview(), left(), foreign]).overviews[0]
    assert found.parts == (1,) and found.unproven == ()


def test_part_takes_the_place_before_a_corps_plan() -> None:
    corps = right(order=12, title=CORPS_TITLE, corps="9", axes=None)
    found = assembly.build_stack([overview(), corps, right(axes=None)]).overviews[0]
    assert found.parts == (2,) and found.by_walls == (2,) and found.unproven == ()


def _forbidden(*_args: object, **_kwargs: object) -> Any:
    raise AssertionError("вызов правилу не нужен")


def test_parts_are_placed_without_the_site_placement(monkeypatch: pytest.MonkeyPatch) -> None:
    lost = item_of(RIGHT_TITLE, 14, raw_plan(FOREIGN, [RIGHT_SLAB], axes=None, corps="4"))
    items = [overview(), left(), right(corps="3", axes=None), lost]
    aligned = b3d.align_floors(items)
    monkeypatch.setattr(b3d, "place_site_report", _forbidden)
    found = overviews.find_overviews(items, aligned, {})[0]
    assert found.parts == (1, 2) and found.unproven == (3,)


def test_without_parts_no_sheets_are_compared(monkeypatch: pytest.MonkeyPatch) -> None:
    items = [overview(), left(title="План 2 этажа"), overview(order=13)]
    aligned = b3d.align_floors(items)
    monkeypatch.setattr(overviews, "_candidate", _forbidden)
    assert overviews.find_overviews(items, aligned, {}) == {}
