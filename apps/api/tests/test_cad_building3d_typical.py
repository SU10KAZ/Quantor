"""Типовой лист АР с одной отметкой: разность отметок этажей из КР и от соседних планов."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from app.contracts.cad_building3d import CadBuilding3dFloorRead
from app.services import cad_building3d as b3d
from app.services.cad_building3d_assembly import expand_typical
from app.services.cad_building3d_typical import anchored, floor_deltas, needed


def test_deltas_come_from_kr_and_keep_a_taller_last_floor() -> None:
    tops = {29: 90200, 30: 93650}
    assert floor_deltas([29, 30], 90200, tops, {29: 90200}) == {30: 3450}
    # чистый пол выше плиты на пирог: разность та же
    assert floor_deltas([29, 30], 90300, tops, {29: 90300}) == {30: 3450}


def test_kr_of_another_level_is_not_used() -> None:
    assert floor_deltas([29, 30], 95000, {29: 90200, 30: 93650}, {29: 95000}) == {}


def test_even_steps_to_the_next_plan_need_the_same_step_elsewhere() -> None:
    marks = {21: 67850, 22: 71150, 32: 104150}
    assert floor_deltas(list(range(22, 32)), 71150, {}, marks) == {
        f: 3300 * (f - 22) for f in range(23, 32)
    }
    # 32-37 этажи под высоким 38: средний шаг 3410 у корпуса не встречается
    assert floor_deltas(list(range(32, 38)), 104150, {}, {31: 100850, 32: 104150, 38: 124610}) == {}
    assert floor_deltas(list(range(22, 32)), 71150, {}, {22: 71150, 32: 104150}) == {}


def test_every_second_floor() -> None:
    tops = {f: 5150 + 3150 * (f - 2) for f in range(2, 17)}
    assert floor_deltas([2, 4, 6], 5150, tops, {2: 5150, 3: 8300}) == {4: 6300, 6: 12600}
    # часть этажей в КР не прочитана: ровный шаг до следующего плана
    marks = {2: 5150, 3: 8300, 17: 52400}
    assert floor_deltas([3, 5, 7], 8300, {3: 8300, 5: 14600}, marks) == {5: 6300, 7: 12600}


def _sheet(base_z_mm: int, floors: tuple[str, ...], *, marked: bool) -> b3d._SheetFloor:
    floor = CadBuilding3dFloorRead.model_construct(
        corps="5", section=None, label="К5", base_z_mm=base_z_mm, elevation_known=True
    )
    return b3d._SheetFloor(
        floor=floor, warnings=(), axes=b3d.NO_AXES, title_floors=floors, title_marked=marked
    )


def _lift(floor: CadBuilding3dFloorRead, dz: int) -> CadBuilding3dFloorRead:
    return floor.model_copy(update={"base_z_mm": floor.base_z_mm + dz})


def test_stair_landing_mark_is_replaced_by_kr() -> None:
    """Знак площадки +6,650 на листе 3 этажа: отметка - из КР, с предупреждением."""
    tops = {("5", 3): 8300}
    (moved,) = anchored([_sheet(6650, ("3", "5"), marked=False)], tops, _lift)
    assert moved.floor is not None and moved.floor.base_z_mm == 8300
    assert [w.code for w in moved.warnings] == ["floor_elevation_project"]
    assert "+8.300" in moved.warnings[0].message and "+6.650" in moved.warnings[0].message
    # отметка заголовка и отметка в пределах пирога пола не меняются
    for sheet in (_sheet(6650, ("3",), marked=True), _sheet(8400, ("3",), marked=False)):
        assert anchored([sheet], tops, _lift) == [sheet]


def test_kr_is_read_only_when_a_sheet_needs_it() -> None:
    assert not needed([_sheet(8300, ("3",), marked=True)])
    assert needed([_sheet(8300, ("3",), marked=False)])
    assert needed([_sheet(8300, ("3", "5"), marked=True)])
    assert not needed([cast(Any, SimpleNamespace(floor=None, title_floors=("3",)))])


def test_typical_copy_lifts_the_clean_floor_with_the_slab() -> None:
    floor = CadBuilding3dFloorRead.model_construct(
        label="2–4 эт.",
        group_key="5",
        elevation_known=True,
        base_z_mm=3200,
        floor_z_mm=3300,
        walls=None,
        windows=None,
        levels=[],
    )
    item = SimpleNamespace(typical=SimpleNamespace(own="2 эт.", others=[("3 эт.", 3300)]))
    real, ((copy, _),) = expand_typical([cast(Any, item)], [floor])
    assert (real[0].base_z_mm, real[0].floor_z_mm) == (3200, 3300)
    assert (copy.base_z_mm, copy.floor_z_mm) == (6500, 6600)
