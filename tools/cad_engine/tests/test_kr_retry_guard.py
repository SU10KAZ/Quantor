"""Допуск повтора листа: прежние доказанные места целы, новое — с проверенной шкалой."""

import json
from copy import deepcopy

import pytest
from kr_retry_guard import assess

BOUNDS = {1: [0.0, 0.0, 0.5, 1.0], 2: [0.5, 0.0, 1.0, 1.0]}


def rect(x, y, u, v):
    return [[x, y], [u, y], [u, v], [x, v], [x, y]]


def el(name, cls, *rings, roi=1, **details):
    return {
        "id": name,
        "class": cls,
        "polygons_pt": [list(rings)],
        "details": {"roi": roi, **details},
    }


def scale(k=35.0, **changes):
    return {
        "status": "confirmed",
        "mm_per_pt": k,
        "source": "axis_grid",
        "engine_status": "dimension_checks_passed",
        **changes,
    }


def page(*elements, scales=None, status="ok", **diagnostics):
    scales = {"1": scale()} if scales is None else scales
    return {
        "page": 7,
        "status": status,
        "scale": None,
        "elements": list(elements),
        "diagnostics": {
            "rotation": 0,
            "page_size_pt": [200.0, 100.0],
            "region_candidates": [
                {"roi": int(roi), "bounds_norm": BOUNDS[int(roi)]}
                for roi in dict.fromkeys(key.partition(".")[0] for key in scales)
            ],
            "view_scales": scales,
            **diagnostics,
        },
    }


COLUMN = el("c", "column", rect(10, 10, 14, 14))
WALL = el("w", "wall", rect(20, 10, 40, 12))
SLAB = el("s", "slab", rect(5, 5, 90, 90), rect(50, 50, 60, 60))
HOLE = el("h", "slab_hole", rect(50, 50, 60, 60))
OLD = (COLUMN, WALL, SLAB, HOLE)
EXTRA = el("2-s", "slab", rect(110, 10, 180, 90), roi=2)
BOTH = {"1": scale(), "2": scale()}


def code(before, after):
    result = assess(before, after)
    assert result["evidence"]["accepted"] is False
    json.dumps(result, allow_nan=False)
    return result["ok"], result["code"]


def test_new_plate_in_known_view():
    before, after = page(COLUMN, WALL), page(*OLD)
    source = deepcopy((before, after))
    result = assess(before, after)
    assert (result["ok"], result["code"]) == (True, "new_plate")
    assert result["evidence"]["new_plates"] == ["s"]
    assert result["evidence"]["new_views"] == []
    assert (before, after) == source


def test_new_view():
    result = assess(page(*OLD), page(*OLD, EXTRA, scales=BOTH))
    assert (result["ok"], result["code"]) == (True, "new_view")
    assert result["evidence"]["new_views"] == ["2"]


def test_nothing_new():
    assert code(page(*OLD), page(*OLD)) == (False, "no_gain")


def test_ids_view_numbers_and_split_do_not_matter():
    def move(element, name, *rings):
        item = el(name, element["class"], *(rings or element["polygons_pt"][0]), roi=2)
        return item

    after = page(
        move(COLUMN, "x"),
        move(WALL, "a", rect(20, 10, 30, 12)),
        move(WALL, "b", rect(30, 10, 40, 12)),
        move(SLAB, "y"),
        move(HOLE, "z"),
        {**EXTRA, "details": {"roi": 1}},
        scales=BOTH,
        region_candidates=[
            {"roi": 1, "bounds_norm": BOUNDS[2]},
            {"roi": 2, "bounds_norm": BOUNDS[1]},
        ],
    )
    result = assess(page(*OLD), after)
    assert (result["ok"], result["evidence"].get("new_views")) == (True, ["1"])


@pytest.mark.parametrize(
    ("kept", "expected"),
    [
        ((WALL, SLAB, HOLE), "mask_lost"),
        # Тот же id и та же площадь на другом месте.
        ((el("c", "column", rect(14, 10, 18, 14)), WALL, SLAB, HOLE), "mask_lost"),
        ((el("c", "wall", rect(10, 10, 14, 14)), WALL, SLAB, HOLE), "mask_lost"),
        ((el("c", "vertical", rect(10, 10, 14, 14)), WALL, SLAB, HOLE), "mask_lost"),
        ((COLUMN, el("w", "wall", rect(20, 10, 39, 12)), SLAB, HOLE), "mask_lost"),
        (
            (COLUMN | {"details": {"roi": 1, "outside_grid": True}}, WALL, SLAB, HOLE),
            "mask_lost",
        ),
        ((COLUMN, WALL, HOLE), "mask_lost"),
        ((COLUMN, WALL, el("s", "slab", rect(5, 5, 90, 90))), "opening_lost"),
        (
            (COLUMN, WALL, el("s", "slab", rect(5, 5, 90, 90), rect(50, 50, 55, 60))),
            "opening_lost",
        ),
    ],
)
def test_loss_is_not_paid_by_new_view(kept, expected):
    after = page(*kept, EXTRA, scales=BOTH)
    assert code(page(*OLD), after) == (False, expected)


def test_inner_ring_without_own_hole_mask_is_protected():
    before = page(COLUMN, SLAB)
    solid = el("s", "slab", rect(5, 5, 90, 90))
    after = page(COLUMN, solid, EXTRA, scales=BOTH)
    assert code(before, after) == (False, "opening_lost")
    # Кольцо плиты осталось: проём на месте и без отдельной маски.
    assert code(page(*OLD), page(COLUMN, WALL, SLAB, EXTRA, scales=BOTH))[0]


def test_ring_under_column_is_not_an_opening():
    pocket = el("s", "slab", rect(5, 5, 90, 90), rect(10, 10, 14, 14))
    solid = el("s", "slab", rect(5, 5, 90, 90))
    after = page(COLUMN, solid, EXTRA, scales=BOTH)
    assert code(page(COLUMN, pocket), after) == (True, "new_view")


def test_class_refinement_and_coordinate_rounding():
    before = page(el("v", "vertical", rect(10, 10, 14, 14)))
    after = page(el("c", "column", rect(10.02, 10, 14, 13.98)), SLAB)
    assert code(before, after) == (True, "new_plate")


@pytest.mark.parametrize(
    "before",
    [
        page(COLUMN, WALL, status="no_plan"),
        page(COLUMN, WALL, status="scale_unconfirmed"),
        page(COLUMN, WALL, scales={"1": {"status": "unconfirmed"}}),
        page(COLUMN, WALL, scales={"1.a": scale(), "1.b": {"confirmed": False}}),
        page(COLUMN, WALL, view_skipped={"1": "scale_conflict"}),
        page(COLUMN, WALL, scales={}),
        page(status="no_plan", page_size_pt=[], rotation=0),
    ],
)
def test_unproven_masks_are_not_a_baseline(before):
    result = assess(before, page(SLAB))
    assert (result["ok"], result["code"]) == (True, "new_view")
    assert result["evidence"]["before"] == {}
    assert result["evidence"]["unproven_before"] == len(before["elements"])


def test_sheet_scale_without_views():
    def whole(*elements):
        return page(*elements, scales={}) | {"scale": scale()}

    assert code(whole(COLUMN), whole(COLUMN, SLAB)) == (True, "new_plate")
    assert code(whole(COLUMN, SLAB), whole(SLAB)) == (False, "mask_lost")
    # Прежний вид занимал весь лист: новое место рядом не доказано.
    column = el("n", "column", rect(110, 10, 114, 14), roi=2)
    after = page(COLUMN, column, scales=BOTH)
    assert code(whole(COLUMN), after) == (False, "no_gain")


@pytest.mark.parametrize(
    ("scales", "expected"),
    [
        ({}, "scale_unverified"),
        ({"1": {"status": "unconfirmed"}}, "scale_unverified"),
        ({"1": scale(None)}, "scale_ambiguous"),
        ({"1": scale(0)}, "scale_ambiguous"),
        ({"1": scale(float("nan"))}, "scale_ambiguous"),
        ({"1": scale(source="printed")}, "scale_ambiguous"),
        ({"1": scale(source=["axis_grid"])}, "scale_ambiguous"),
        ({"1": scale(engine_status="conflict")}, "scale_ambiguous"),
        ({"1.a": scale(35), "1.b": scale(70)}, "scale_ambiguous"),
        ({"1": scale(confirmed="yes")}, "bad_scale"),
        ({"1": "confirmed"}, "bad_scale"),
    ],
)
def test_candidate_needs_verified_scale(scales, expected):
    assert code(page(status="no_plan"), page(SLAB, scales=scales)) == (False, expected)


def test_failed_recheck_of_scale():
    after = page(SLAB, protected_scale_rejection="scale_conflict")
    assert code(page(status="no_plan"), after) == (False, "scale_ambiguous")


def test_scale_changed_for_same_place():
    after = page(COLUMN, SLAB, scales={"1": scale(70.0)})
    assert code(page(COLUMN), after) == (False, "scale_changed")
    assert code(page(COLUMN), page(COLUMN, SLAB, scales={"1": scale(35.1)}))[0]


def test_same_place_in_two_views():
    twin = el("2-c", "wall", rect(12, 10, 16, 14), roi=2)
    after = page(*OLD, twin, EXTRA, scales=BOTH)
    assert code(page(*OLD), after) == (False, "duplicate_masks")
    beams = [el(str(n), "beam", rect(20, 20, 40, 22), roi=n) for n in (1, 2)]
    after = page(SLAB, *beams, scales=BOTH)
    assert code(page(status="no_plan"), after) == (False, "duplicate_masks")
    # Общая граница — не повтор.
    side = el("2-w", "wall", rect(40, 10, 45, 12), roi=2)
    assert code(page(status="no_plan"), page(*OLD, side, scales=BOTH))[0]


def test_opening_filled_by_plate():
    solid = el("s", "slab", rect(5, 5, 90, 90))
    assert code(page(COLUMN), page(COLUMN, solid, HOLE)) == (False, "opening_conflict")


@pytest.mark.parametrize(
    ("extra", "diagnostics"),
    [
        ((), {"plan_views": {"views": [{"plates": {"s": {"confirmed": False}}}]}}),
        ((el("far", "column", rect(94, 10, 96, 12)),), {}),
        ((el("r", "review", rect(90, 5, 95, 90), reason="slab_unconfirmed"),), {}),
    ],
)
def test_partial_plate_is_not_a_gain(extra, diagnostics):
    result = assess(page(COLUMN), page(COLUMN, SLAB, *extra, **diagnostics))
    assert (result["ok"], result["code"]) == (False, "no_gain")
    assert result["evidence"]["held_plates"] == ["s"]


def test_grown_plate_is_not_new():
    before = page(COLUMN, el("s", "slab", rect(5, 5, 30, 30)))
    after = page(COLUMN, el("n", "slab", rect(5, 5, 90, 90)))
    assert code(before, after) == (False, "no_gain")


@pytest.mark.parametrize(
    "polygons",
    [
        None,
        [],
        [[]],
        [[[]]],
        [[rect(0, 0, 1, 1)[:-1]]],
        [[rect(0, 0, 0, 1)]],
        [[[[0, 0], [2, 2], [2, 0], [0, 2], [0, 0]]]],
        [[rect(0, 0, 5, 5), rect(4, 4, 8, 8)]],
        [[rect(0, 0, 5, 5)], [rect(0, 0, 5, 5)]],
        [[[[0, 0], [1, float("nan")], [1, 1], [0, 0]]]],
        [[[[0, 0], [1, 10**400], [1, 1], [0, 0]]]],
        [[[[0, 0], [True, 0], [1, 1], [0, 0]]]],
        [[[[0, 0], ["1", 0], [1, 1], [0, 0]]]],
        [[[[0, 0], [1, 0, 0], [1, 1], [0, 0]]]],
        "polygon",
    ],
)
def test_bad_geometry_is_refused_on_both_sides(polygons):
    broken = COLUMN | {"polygons_pt": polygons}
    good = page(*OLD, EXTRA, scales=BOTH)
    assert code(page(broken), good) == (False, "bad_geometry")
    assert code(page(status="no_plan"), page(broken)) == (False, "bad_geometry")


@pytest.mark.parametrize(
    ("after", "expected"),
    [
        (None, "bad_page"),
        ({}, "bad_page"),
        (page(SLAB) | {"page": True}, "bad_page"),
        (page(SLAB) | {"page": 8}, "different_page"),
        (page(SLAB) | {"elements": None}, "bad_page"),
        (page(SLAB) | {"diagnostics": []}, "bad_page"),
        (page(SLAB, page_size_pt=[]), "bad_page"),
        (page(SLAB, rotation=90), "different_page_geometry"),
        (page(SLAB, page_size_pt=[100.0, 200.0]), "different_page_geometry"),
        (page(SLAB, status="no_plan"), "after_not_ok"),
        (page(), "no_masks"),
        (page("slab"), "bad_element"),
        (page(SLAB | {"class": None}), "bad_element"),
        (page(SLAB | {"details": 1}), "bad_element"),
        (page(SLAB, SLAB), "duplicate_id"),
        (page(el("x", "roof", rect(0, 0, 1, 1))), "unknown_class"),
        (page(EXTRA), "scale_unverified"),
        (page(SLAB | {"details": {}}, scales=BOTH), "view_ambiguous"),
        (page(SLAB, region_candidates=[{"roi": 1}]), "bad_views"),
        (page(SLAB, plan_views={"views": 1}), "bad_page"),
    ],
)
def test_bad_candidate(after, expected):
    assert code(page(status="no_plan"), after) == (False, expected)


def test_empty_before():
    assert code({}, page(SLAB)) == (False, "bad_page")
    assert code(None, page(SLAB)) == (False, "bad_page")
    assert code(page(), page(SLAB)) == (True, "new_view")
