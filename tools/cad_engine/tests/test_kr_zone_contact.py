import json
from math import inf, nan

import pytest
from kr_zone_contact import levels
from shapely import MultiPolygon, Point, Polygon, box
from shapely.affinity import rotate

SLAB = box(0, 0, 10000, 10000)
COLUMN = box(1000, 1000, 1400, 1400)
AREA = 160000
AROUND = box(500, 500, 2000, 2000)
LEFT = box(500, 500, 1200, 2000)
RIGHT = box(1200, 500, 2000, 2000)
BOW = Polygon([(0, 0), (10, 10), (10, 0), (0, 10)])


def run(*zones, profile=COLUMN, slab=SLAB, deck=3000, thickness=200):
    return levels(profile, slab, deck, thickness, zones)


def holed(outer, *holes):
    return Polygon(outer.exterior.coords, [h.exterior.coords for h in holes])


def part(key, area, bottom):
    return {"id": key, "area_mm2": area, "bottom_mm": bottom}


def codes(r):
    return [d["code"] for d in r["details"]]


def refused(r, code):
    assert (r["code"], r["ok"], r["bottom_mm"]) == (code, False, None)
    assert r["details"][0]["code"] == code


@pytest.mark.parametrize(
    ("deck", "thickness", "bottom"),
    [(3000, 200, 2800), (0, 200, -200), (-3300, 250, -3550), (200, 200, 0)],
)
def test_main_contour(deck, thickness, bottom):
    assert run(deck=deck, thickness=thickness) == {
        "code": "level",
        "ok": True,
        "bottom_mm": bottom,
        "parts": [part(None, AREA, bottom)],
        "details": [],
    }


@pytest.mark.parametrize(
    ("top", "mm", "bottom"),
    [(3000, 400, 2600), (2900, 300, 2600), (0, 300, -300), (300, 300, 0)],
)
def test_zone_replaces_slab(top, mm, bottom):
    r = run(("a", AROUND, top, mm))
    assert (r["code"], r["bottom_mm"]) == ("level", bottom)
    assert r["parts"] == [part("a", AREA, bottom)]


def test_equal_bottoms_are_joined():
    r = run(("a", LEFT, 3000, 400), ("b", RIGHT, 2900, 300))
    assert (r["code"], r["bottom_mm"]) == ("level", 2600)
    assert r["parts"] == [part("a", AREA / 2, 2600), part("b", AREA / 2, 2600)]
    r = run(("a", LEFT, 3100, 300))
    assert (r["code"], r["bottom_mm"]) == ("level", 2800)
    assert r["parts"] == [part("a", AREA / 2, 2800), part(None, AREA / 2, 2800)]


@pytest.mark.parametrize(
    "zone", [box(1400, 1000, 2000, 1400), box(1400, 1400, 2000, 2000)]
)
@pytest.mark.parametrize("angle", [0, 30])
def test_touch_is_not_area(zone, angle):
    p, s, z = (rotate(g, angle, origin=(0, 0)) for g in (COLUMN, SLAB, zone))
    r = run(("a", z, None, None), profile=p, slab=s)
    assert (r["code"], r["bottom_mm"]) == ("level", 2800)
    assert [x["id"] for x in r["parts"]] == [None]


def test_rotated_neighbours():
    p, s, a, b = (rotate(g, 30, origin=(0, 0)) for g in (COLUMN, SLAB, LEFT, RIGHT))
    r = run(("a", a, 3000, 400), ("b", b, 2900, 300), profile=p, slab=s)
    assert (r["code"], r["bottom_mm"]) == ("level", 2600)
    assert [x["id"] for x in r["parts"]] == ["a", "b"]


@pytest.mark.parametrize("depth", [200, 1, 1e-6])
def test_step_at_any_depth(depth):
    r = run(("a", box(1400 - depth, 900, 2000, 1500), 3000, 400))
    refused(r, "step")
    assert r["details"] == [{"code": "step", "bottoms_mm": [2600, 2800]}]
    zone, base = r["parts"]
    assert zone["area_mm2"] == pytest.approx(depth * 400, rel=1e-3)
    assert base["area_mm2"] == pytest.approx(AREA - depth * 400)


def test_hole_in_zone_shows_slab():
    zone = holed(AROUND, box(1100, 1100, 1200, 1200))
    r = run(("a", zone, 3000, 400))
    refused(r, "step")
    assert r["parts"] == [part("a", AREA - 10000, 2600), part(None, 10000, 2800)]


def test_slab_hole():
    slab = holed(SLAB, box(1100, 1100, 1200, 1200))
    r = run(slab=slab)
    refused(r, "hole")
    assert r["details"] == [{"code": "hole", "area_mm2": 10000}]
    # Участок поверх отверстия его не закрывает.
    refused(run(("a", AROUND, 3000, 200), slab=slab), "hole")
    r = run(slab=holed(SLAB, COLUMN))
    refused(r, "hole")
    assert r["parts"] == []


def test_island_in_hole():
    slab = MultiPolygon([holed(SLAB, AROUND), box(900, 900, 1500, 1500)])
    assert run(slab=slab)["bottom_mm"] == 2800


@pytest.mark.parametrize(
    ("profile", "slab", "missing"),
    [
        (box(-100, 1000, 300, 1400), SLAB, 40000),
        (box(-1, 1000, 399, 1400), SLAB, 400),
        (box(10000, 1000, 10400, 1400), SLAB, AREA),
        (
            COLUMN,
            MultiPolygon([box(0, 0, 1200, 5000), box(1201, 0, 5000, 5000)]),
            400,
        ),
    ],
)
def test_incomplete_cover(profile, slab, missing):
    r = run(profile=profile, slab=slab)
    refused(r, "uncovered")
    assert r["details"] == [{"code": "uncovered", "area_mm2": missing}]


def test_zone_does_not_extend_slab():
    zone = box(-500, 500, 500, 2000)
    r = run(("a", zone, 3000, 200), profile=box(-100, 1000, 300, 1400))
    refused(r, "uncovered")


def test_conflicting_zones():
    # Низ одинаковый, но верх и толщина в одном месте противоречат друг другу.
    r = run(("a", AROUND, 3000, 400), ("b", LEFT, 2900, 300))
    refused(r, "zone_conflict")
    assert r["details"] == [
        {"code": "zone_conflict", "ids": ["a", "b"], "area_mm2": AREA / 2}
    ]
    r = run(("a", AROUND, 3000, 400), ("b", LEFT, 3000, 300))
    refused(r, "zone_conflict")
    assert codes(r) == ["zone_conflict", "step"]


def test_zones_overlap_without_conflict():
    r = run(("a", AROUND, 3000, 400), ("b", LEFT, 3000, 400))
    assert (r["code"], r["bottom_mm"]) == ("level", 2600)
    # Противоречие вне профиля на его низ не влияет.
    a = box(500, 500, 1200, 3000)
    b = RIGHT.union(box(1000, 2000, 2000, 3000))
    r = run(("a", a, 3000, 400), ("b", b, 2900, 300))
    assert (r["code"], r["bottom_mm"]) == ("level", 2600)


BAD_LEVELS = [
    (None, 200),
    (3000, None),
    (nan, 200),
    (3000, inf),
    (3000, 0),
    (3000, -200),
    (True, 200),
    ("3000", 200),
]


@pytest.mark.parametrize(("top", "mm"), BAD_LEVELS)
def test_unknown_level(top, mm):
    r = run(("a", LEFT, top, mm))
    refused(r, "unknown_level")
    assert r["details"] == [{"code": "unknown_level", "id": "a", "area_mm2": AREA / 2}]
    r = run(deck=top, thickness=mm)
    refused(r, "unknown_level")
    assert r["details"][0]["id"] is None
    # Основной контур закрыт участком целиком, его величины не участвуют.
    assert run(("a", AROUND, 3000, 400), deck=top, thickness=mm)["bottom_mm"] == 2600


def test_all_refusals_are_listed():
    slab = holed(SLAB, box(1100, 1100, 1200, 1200))
    zones = [("a", LEFT, 3000, 400), ("b", RIGHT, None, 300), ("c", LEFT, 3000, 500)]
    r = run(*zones, slab=slab)
    refused(r, "hole")
    assert codes(r) == ["hole", "unknown_level", "zone_conflict", "step"]


@pytest.mark.parametrize("bad", [BOW, Polygon(), Point(0, 0), None])
def test_invalid_geometry(bad):
    refused(run(profile=bad), "invalid_profile")
    refused(run(slab=bad), "invalid_slab")
    # Негодный участок запрещает результат и вдали от профиля.
    r = run(("a", AROUND, 3000, 400), ("b", bad, 3000, 400))
    refused(r, "invalid_zone")
    assert r["details"] == [{"code": "invalid_zone", "id": "b"}]
    assert r["parts"] == []


def test_profile_is_one_polygon():
    refused(run(profile=MultiPolygon([COLUMN])), "invalid_profile")


def test_inputs_kept_and_json_ready():
    zones = [("a", LEFT, 3000, 400), ("b", AROUND, 2900, 300)]
    before = [g.wkb for g in (COLUMN, SLAB, LEFT, AROUND)]
    r = levels(COLUMN, SLAB, 3000, 200, (z for z in zones))
    assert [g.wkb for g in (COLUMN, SLAB, LEFT, AROUND)] == before
    assert json.loads(json.dumps(r)) == r
    assert r == levels(COLUMN, SLAB, 3000, 200, zones)
