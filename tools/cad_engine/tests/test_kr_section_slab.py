import json

import pytest
from kr_section_slab import slab

# 40 мм/pt: плита 200 мм — это 5 pt, участок 100 pt.
HIT = {"unique": True, "scale": -40, "residual_pt": 0.1}
TIPS = [(3000, 80, 50.1)]
TOP = [100, 50, 200, 50]
BOTTOM = [200, 55, 100, 55]


def run(edges=(TOP, BOTTOM), tips=TIPS, interval=(100, 200), z0=2800, z1=3000, **hit):
    return slab(interval, HIT | hit, z0, z1, tips, edges)


def test_full_faces():
    result = run()
    assert result == {
        "accepted": False,
        "measured_mm": 200.0,
        "top_pt": 50.0,
        "bottom_pt": 55.0,
        "coverage": 1.0,
        "segments": [[100.0, 200.0]],
    }
    assert json.loads(json.dumps(result)) == result
    assert run(scale=40) == result


def test_partial_faces_keep_gaps():
    upper = [[90, 50, 120, 50], [105, 50, 118, 50], [150, 50, 170, 50]]
    result = run([*upper, [105, 55, 165, 55]])
    assert result["segments"] == [[105, 120], [150, 165]]
    assert result["coverage"] == 0.3
    # Каждая грань видна достаточно, но общих 20 pt из 100 мало.
    assert run([*upper, [110, 55, 160, 55]]) is None


def test_faces_must_overlap():
    assert run([[100, 50, 145, 50], [150, 55, 200, 55]]) is None


@pytest.mark.parametrize(
    ("right", "end", "found"),
    [(200, 125, True), (200, 124.9, False), (130, 110, True), (130, 109.9, False)],
)
def test_minimum_extent(right, end, found):
    result = run([TOP, [100, 55, end, 55]], interval=(100, right))
    assert (result is not None) is found


def test_strokes_outside_interval_do_not_count():
    assert run([[0, 50, 110, 50], [0, 55, 110, 55]]) is None


@pytest.mark.parametrize(
    "tips",
    [
        [],
        [(3000, 80, 50.4)],
        [(3010, 80, 50)],
        [(2800, 80, 55)],
        [*TIPS, (3010, 90, 50)],
        [*TIPS, (2700, 90, 55)],
    ],
)
def test_missing_or_conflicting_marks(tips):
    assert run(tips=tips) is None


def test_agreeing_bottom_mark():
    assert run(tips=[*TIPS, (2800, 90, 55), (0, 90, 130)]) == run()


@pytest.mark.parametrize(
    ("y", "measured"), [(55.375, 215), (54.625, 185), (55.4, None), (54.6, None)]
)
def test_thickness_limit(y, measured):
    result = run([TOP, [100, y, 200, y]])
    assert (result and result["measured_mm"]) == measured


def test_ambiguous_faces():
    assert run([TOP, BOTTOM, [100, 55.2, 200, 55.2]]) is None
    assert run([TOP, BOTTOM, [100, 50.2, 200, 50.2]]) is None


def test_top_is_not_chosen_by_thickness():
    # Со второй линией толщина не сходится, но верх у выноски уже неоднозначен.
    assert run([TOP, [100, 49.9, 200, 49.9], [100, 55.3, 200, 55.3]]) is None


def test_two_places_with_same_mark():
    tips = [*TIPS, (3000, 80, 90)]
    copy = [[100, 90, 200, 90], [100, 95, 200, 95]]
    assert run([TOP, BOTTOM, *copy], tips=tips) is None


def test_jitter_inside_one_face():
    result = run([TOP, [100, 55, 150, 55], [150, 55.04, 200, 55.04]])
    assert result["bottom_pt"] == 55.02
    assert result["segments"] == [[100, 200]]


def test_only_horizontal_edges():
    assert run([TOP, [100, 55, 200, 55.2]]) is None
    assert run([TOP, [100, 50, 100, 55]]) is None
    assert run([TOP]) is None


@pytest.mark.parametrize(
    "change",
    [
        {"unique": False},
        {"residual_pt": 0.3},
        {"residual_pt": float("nan")},
        {"scale": 0},
        {"scale": float("nan")},
        {"interval": None},
        {"interval": (200, 100)},
        {"interval": (100, 109)},
        {"z0": 3000},
        {"z0": 3200},
    ],
)
def test_bad_input(change):
    assert run(**change) is None
