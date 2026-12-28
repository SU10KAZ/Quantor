from copy import deepcopy

import pytest
from kr_discipline_link import link

X = {"1": 0, "2": 6000, "3": 13000}
Y = {"А": 0, "Б": 5000, "В": 11000}
GRID = {"x": X, "y": Y}
SHIFTED = {"x": {k: v + 1000 for k, v in X.items()}, "y": Y}
OTHER = {"x": X | {"3": 14000}, "y": Y}
PREFIXED = {side: {"2." + k: v for k, v in GRID[side].items()} for side in GRID}
SOURCE = {
    "project": "p",
    "grid": GRID,
    "confirmed_scale": True,
    "level_mm": 3000,
    "confirmed_level": True,
}


def group(name="a", grid=GRID, levels=(0, 3000), project="p"):
    return {
        "project": project,
        "group": name,
        "grid": grid,
        "levels_mm": list(levels),
    }


def refused(result, code, name=None):
    assert result["code"] == code
    assert result["group"] == name
    assert result["linked"] is False and result["accepted"] is False


def test_single_grid_and_level_stay_a_proposal():
    targets = [group("b", OTHER), group("a", SHIFTED), group("c", PREFIXED)]
    before = deepcopy(targets)
    result = link(SOURCE, targets)
    assert result["linked"] is True and result["accepted"] is False
    assert (result["code"], result["group"], result["level_mm"]) == (
        "candidate",
        "a",
        3000,
    )
    assert result["evidence"]["matches"] == ["a"]
    assert result["evidence"]["checks"].keys() == {"a", "b", "c"}
    assert targets == before
    assert link(SOURCE, targets[::-1]) == result


def test_level_does_not_choose_between_groups():
    result = link(SOURCE, [group("a"), group("b", SHIFTED, [9000])])
    refused(result, "ambiguous_group")
    assert result["evidence"]["matches"] == ["a", "b"]


@pytest.mark.parametrize("grid", [OTHER, PREFIXED])
def test_level_alone_is_not_a_match(grid):
    refused(link(SOURCE, [group(grid=grid)]), "no_fit")


@pytest.mark.parametrize(
    "grid",
    [
        None,
        {"x": {}, "y": {}},
        {"x": X, "y": {"А": 0, "Б": 5000}},
        {"x": X, "y": {"А": 0, "Б": 0, "В": 11000}},
        {"x": X, "y": Y | {"1": 20000}},
        {"x": X | {"3": float("nan")}, "y": Y},
    ],
)
def test_unreadable_grid(grid):
    # Непроверенная группа мешает выбору, даже если другая подошла.
    refused(link(SOURCE, [group("a"), group("b", grid)]), "incomplete_search")
    refused(link(SOURCE, [group("b", grid)]), "incomplete_search")
    refused(link(SOURCE | {"grid": grid}, [group()]), "incomplete_source_grid")


def test_group_with_few_common_marks_is_not_excluded():
    partial = {"x": {"1": 0, "2": 6000, "9": 20000}, "y": Y}
    refused(link(SOURCE, [group("a"), group("b", partial)]), "incomplete_search")


def test_group_with_conflicting_order_is_not_excluded():
    near = {"x": {"1": 0, "2": 8, "3": 13000}, "y": Y}
    swapped = {"x": {"1": 8, "2": 0, "3": 13000}, "y": Y}
    result = link(SOURCE | {"grid": near}, [group("a", near), group("b", swapped)])
    refused(result, "incomplete_search")
    assert result["evidence"]["checks"]["b"]["code"] == "order_conflict"


@pytest.mark.parametrize("value", [False, None, 1])
def test_scale_needs_explicit_confirmation(value):
    result = link(SOURCE | {"confirmed_scale": value}, [group()])
    refused(result, "unconfirmed_scale")
    assert result["evidence"]["checks"] == {}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"level_mm": None}, "no_level"),
        ({"level_mm": 3000.0}, "invalid_level"),
        ({"level_mm": True}, "invalid_level"),
        ({"confirmed_level": False}, "unconfirmed_level"),
        ({"confirmed_level": 1}, "unconfirmed_level"),
    ],
)
def test_source_level(change, code):
    result = link(SOURCE | change, [group()])
    refused(result, code, "a")
    assert result["level_mm"] is None


@pytest.mark.parametrize(
    ("levels", "code"),
    [
        ([], "no_group_levels"),
        ([0, 3000.0], "invalid_group_levels"),
        ([0, 3001], "level_absent"),
    ],
)
def test_group_levels(levels, code):
    result = link(SOURCE, [group(levels=levels)])
    refused(result, code, "a")
    assert result["level_mm"] == 3000


def test_zero_level_is_a_level():
    assert link(SOURCE | {"level_mm": 0}, [group()])["linked"] is True


@pytest.mark.parametrize(
    ("change", "targets", "code"),
    [
        ({"project": None}, [group()], "no_project"),
        ({"project": " "}, [group(project=" ")], "no_project"),
        ({}, [], "no_targets"),
        ({}, [group(project="q")], "other_project"),
        ({}, [group("a"), group("b", project="q")], "other_project"),
        ({}, [group(None)], "invalid_group"),
        ({}, [group("a"), group("a", OTHER)], "duplicate_group"),
    ],
)
def test_input_refusals(change, targets, code):
    result = link(SOURCE | change, targets)
    refused(result, code)
    assert result["evidence"] is None
