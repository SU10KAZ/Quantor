"""Локальная сетка и план без Z нужны только для просмотра."""

from tests.test_cad_sheet_building import (
    PLACED,
    _assemble,
    _axes,
    _close,
    _element,
    _page,
    _plan,
    _reference,
)

_OTHER = _axes({"1/2": 100.0, "2/2": 200.0, "3/2": 300.0}, {"А/2": 300.0, "Б/2": 200.0})


def test_independent_axes_do_not_change_primary_bodies_or_totals() -> None:
    main = _assemble(_reference())
    preview = _assemble(
        _reference(),
        _page(2, axes=_OTHER, plan=_plan(title="План. Корпус 2")),
        _page(3, axes=_OTHER, plan=_plan(title="Кровля. Корпус 2", note="title_differs")),
        approved={2},
    )
    assert preview.floors == main.floors
    assert preview.shapes_m == main.shapes_m
    assert preview.split == main.split
    assert preview.verticals_m == main.verticals_m
    assert preview.slabs_m3 == main.slabs_m3
    assert preview.verticals_m3 == main.verticals_m3
    assert preview.views_seated == 1
    assert set(preview.excluded) == {"2", "3"}
    (group,) = preview.local_previews
    assert group.reference == "2"
    assert [v.sheet_accepted for v in group.views] == [True, False]
    assert "расходится" in (group.views[1].frame_note or "")
    assert [f.view for f in group.floors] == ["2", "3"]
    _close(group.shapes_m["2:s1"][0][0], PLACED)
    _close(group.shapes_m["3:s1"][0][0], PLACED)
    assert not preview.plan_previews


def test_separate_preview_per_signed_building_and_section_even_with_same_axes() -> None:
    result = _assemble(
        _reference(),
        _page(2, axes=_OTHER, plan=_plan(title="Корпус 2. Секция 1")),
        _page(3, axes=_OTHER, plan=_plan(title="Корпус 2. Секция 2")),
        _page(4, axes=_OTHER, plan=_plan(title="Корпус 3. Секция 1")),
    )
    assert [[v.view for v in g.views] for g in result.local_previews] == [["2"], ["3"], ["4"]]


def test_basement_without_level_stays_on_its_own_plan() -> None:
    underground = _plan(
        title="План −2-го этажа", floors=[-2], tops_mm=[], plates={}, reason="no_level"
    )
    result = _assemble(
        _reference(),
        _page(2, axes=_OTHER, plan=underground),
        _page(3, axes=None, plan=underground),
        _page(4, axes=_OTHER, plan=underground),
        _page(
            5,
            axes=_OTHER,
            plan=underground,
            elements=[_element("s1", "slab", reason="slab_unconfirmed")],
        ),
        masked={1, 2, 3, 5},
    )
    assert not result.local_previews
    assert [f.view for f in result.floors] == ["1"]
    (plan,) = result.plan_previews
    assert (plan.view, plan.floor) == ("2", -2)
    _close(plan.outlines_m[0][0])
    assert "без отметки" in result.excluded["2"][0]
