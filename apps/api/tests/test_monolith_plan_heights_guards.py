"""Отказы и происхождение высот на синтетических планах."""

from types import ModuleType

import pytest

from tests import test_monolith_plan_heights_isolation as masks


@pytest.fixture(scope="module")
def engine() -> ModuleType:
    pytest.importorskip("shapely")
    # Та же изоляция чтения PDF и генератора, что и в проверках отказов листа.
    masks.TestPlanHeights.setUpClass()
    return masks.TestPlanHeights.engine


def _wall(
    engine: ModuleType,
    left: str,
    right: str,
    left_end: int,
    right_start: int,
    *,
    left_mm: int | None = 200,
) -> list[masks.Row]:
    low = masks._page(1, 0, column=(110, 150, 210, 152))
    high = masks._page(2, 2800, slab=False)
    high["elements"].extend(
        [
            masks._element(left, "slab", (100, 100, left_end, 300)),
            masks._element(right, "slab", (right_start, 100, 300, 300)),
        ]
    )
    masks._view(high)["plates"] = {
        left: {"mm": left_mm, "top_mm": 2800},
        right: {"mm": 400, "top_mm": 2800},
    }
    engine.add_heights([low, high])
    return masks._rows(low)


def test_a6_narrow_overlap_is_disputed_regardless_of_keys(engine: ModuleType) -> None:
    # Нахлёст 200 мм на стене длиной 10 м меньше порога отсечения кромки.
    rows = _wall(engine, "a", "b", 162, 160)
    assert rows == _wall(engine, "z", "y", 162, 160)
    assert rows == [
        {"share": 0.02, "reason": "ambiguous_levels"},
        {"share": 0.5, "height_mm": 2600, "above": "2"},
        {"share": 0.48, "height_mm": 2400, "above": "2"},
    ]


def test_a6_overlap_at_wall_end_still_has_two_supports(engine: ModuleType) -> None:
    rows = _wall(engine, "a", "b", 210, 208)
    assert rows == _wall(engine, "z", "y", 210, 208)
    assert rows == [
        {"share": 0.02, "reason": "ambiguous_levels"},
        {"share": 0.98, "height_mm": 2600, "above": "2"},
    ]


def test_adjacent_plates_share_only_a_boundary(engine: ModuleType) -> None:
    rows = _wall(engine, "a", "b", 160, 160)
    assert rows == _wall(engine, "z", "y", 160, 160)
    assert rows == [
        {"share": 0.5, "height_mm": 2600, "above": "2"},
        {"share": 0.5, "height_mm": 2400, "above": "2"},
    ]


def test_single_plate_still_ignores_edge_noise(engine: ModuleType) -> None:
    low = masks._page(1, 0, column=(110, 150, 210, 152))
    high = masks._page(2, 3000)
    high["elements"][-1] = masks._element("s", "slab", (100, 100, 209, 300))
    engine.add_heights([low, high])
    assert masks._rows(low) == [{"height_mm": 2800, "above": "2"}]


def test_edge_alone_does_not_prove_a_height(engine: ModuleType) -> None:
    low = masks._page(1, 0, column=(110, 150, 210, 152))
    high = masks._page(2, 3000)
    high["elements"][-1] = masks._element("s", "slab", (208, 100, 300, 300))
    engine.add_heights([low, high])
    assert masks._rows(low) == [{"reason": "no_plate_above"}]


def test_edge_cannot_supply_missing_thickness(engine: ModuleType) -> None:
    assert _wall(engine, "a", "b", 210, 208, left_mm=None) == [
        {"reason": "above_thickness_unknown", "above": "2"}
    ]


def test_pack_with_a_plate_elsewhere_has_no_local_thickness(engine: ModuleType) -> None:
    pack = masks._page(1, 0)
    masks._view(pack)["tops_mm"].append(3000)
    pack["elements"][-1] = masks._element("s", "slab", (200, 100, 400, 300))
    engine.add_heights([pack, masks._page(2, 6000)])
    assert masks._rows(pack) == [{"reason": "above_thickness_unknown", "above": "1"}]


@pytest.mark.parametrize("mm", [None, 200])
def test_same_fill_provenance_survives_unknown_thickness(
    engine: ModuleType, mm: int | None
) -> None:
    low, high = masks._page(1, 0), masks._page(2, 3000, mm)
    masks._view(high)["plates"]["s"]["source"] = "same_fill"
    engine.add_heights([low, high])
    result = {"reason": "above_thickness_unknown"} if mm is None else {"height_mm": 2800}
    assert masks._rows(low) == [{"above": "2", "above_same_fill": True, **result}]


@pytest.mark.parametrize("candidate", [None, 200])
def test_pack_keeps_same_fill_on_refusal(engine: ModuleType, candidate: int | None) -> None:
    pack = masks._page(1, 0, None)
    view = masks._view(pack)
    view["tops_mm"].append(3000)
    view["plates"]["s"].update(source="same_fill", candidate_mm=candidate)
    engine.add_heights([pack, masks._page(2, 6000)])
    refusal: masks.Row = {
        "reason": "above_thickness_unknown",
        "above": "1",
        "above_same_fill": True,
    }
    if candidate is not None:
        refusal["candidate_mm"] = 5600
    assert masks._rows(pack) == [refusal]


@pytest.mark.parametrize("pack", [True, False])
def test_disputed_tops_take_priority_over_unknown_thickness(engine: ModuleType, pack: bool) -> None:
    low = masks._page(1, 0, None)
    if pack:
        masks._view(low)["tops_mm"].append(3000)
    (group,) = engine._groups([low, masks._page(2, 6000, None)], lambda _: None)
    group.nodes[0].view["tops_disputed"] = True
    engine._fill_heights([group])
    (row,) = masks._rows(low)
    assert row["reason"] == "ambiguous_levels"
    assert "height_mm" not in row and "candidate_mm" not in row


@pytest.mark.parametrize(
    ("level", "blocks"), [(500, False), (501, True), (2749, True), (2750, False)]
)
def test_b4_obstacle_between_start_and_soffit(engine: ModuleType, level: int, blocks: bool) -> None:
    low, obstacle, high = masks._page(1, 0), masks._page(2, level), masks._page(3, 3000)
    obstacle["diagnostics"]["plan_views"]["failed"] = "ValueError"
    engine.add_heights([low, obstacle, high])
    if blocks:
        assert masks._rows(low) == [{"reason": "sheet_unread", "above": "2", "candidate_mm": 2800}]
    else:
        assert masks._rows(low) == [{"height_mm": 2800, "above": "3"}]
