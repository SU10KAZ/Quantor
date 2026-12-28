import pytest
from kr_height_chain import assess
from shapely import MultiPolygon, Polygon, box

P = box(0, 0, 500, 700)
HALF = box(0, 0, 250, 700)
REST = box(250, 0, 500, 700)
WIDE = box(-3000, -3000, 3000, 3000)
CAP = box(-500, -500, 1000, 1200)
ITEM = {
    "type": "change",
    "code": "ok",
    "gid": "w",
    "z0": 0,
    "z1": 1700,
    "target": 2000,
}
BLOCKED = {**ITEM, "type": "blocked", "code": "base_incomplete"}
CUT = {**ITEM, "type": "blocked", "code": "lost_contact", "z1": 2200}
BASE = [("f", -300, 0, WIDE)]
DROP = [("d", 1700, 2000, CAP), ("s", 2000, 2300, WIDE)]
SLAB = [("s", 2000, 2300, WIDE)]


def run(item=ITEM, layers=((0, 1700, P),), below=BASE, above=DROP):
    r = assess(item, list(layers), below, above)
    assert r["accepted"] is False
    assert (r["reason"] is None) == (r["check"] != "ok")
    return r


@pytest.mark.parametrize("item", [ITEM, BLOCKED])
def test_occupied(item):
    r = run(item)
    assert r["reason"] == "occupied"
    assert r["impossible"]
    assert r["base"] == ["f"] and r["top"] == ["d"]
    assert r["base_share"] == r["top_share"] == r["target_share"] == 1
    assert r["occupied_m3"] == pytest.approx(0.5 * 0.7 * 0.3)
    assert r["own_m3"] == 0


@pytest.mark.parametrize("item", [ITEM, BLOCKED])
def test_applied(item):
    r = run(item, [(0, 1700, P), (1700, 2000, P)], above=SLAB)
    assert r["reason"] == "applied"
    assert not r["impossible"]
    assert r["own_m3"] == pytest.approx(0.5 * 0.7 * 0.3)


def test_top_split_between_own_and_drop():
    side = box(250, -500, 1000, 1200)
    layers = [(0, 1700, P), (1700, 2000, HALF)]
    above = [("d", 1700, 2000, side), *SLAB]
    assert run(layers=layers, above=above)["reason"] == "occupied"
    r = run(layers=layers, above=SLAB)
    assert r["check"] == "top_incomplete"
    assert "gap_to_target" in r["failures"]


def test_gap_and_free_top():
    r = run(above=SLAB)
    assert r["reason"] is None
    assert {"top_incomplete", "gap_to_target"} <= set(r["failures"])
    assert r["top_share"] == 0
    thin = [("d", 1700, 1900, CAP), *SLAB]
    assert run(above=thin)["check"] == "gap_to_target"
    assert "target_incomplete" in run(above=DROP[:1])["failures"]


def test_section_conflict():
    """Удлинение невозможно, но подошва плиты не на отметке разреза."""
    r = run(above=[("s", 1700, 2300, WIDE)])
    assert r["reason"] is None and r["impossible"]
    assert "section_conflict" in r["failures"]
    parts = [("s", 1700, 2000, WIDE), ("s", 2000, 2300, WIDE)]
    assert run(above=parts)["failures"] == ["section_conflict"]
    almost = [("s", 1700, 2000, WIDE.buffer(-5, join_style="mitre")), *SLAB]
    assert run(above=almost)["failures"] == ["section_conflict"]


def test_column_above_is_not_a_plate():
    r = run(layers=[(0, 2000, P)], above=[("c", 2000, 5000, P)])
    assert r["failures"] == ["section_conflict"]


def test_reduction():
    r = run(CUT, [(0, 2000, P)], above=SLAB)
    assert r["reason"] == "replaced"
    assert not r["impossible"]
    assert r["occupied_m3"] == pytest.approx(0.5 * 0.7 * 0.2)


def test_reduction_without_material():
    upper = [("c", 2200, 5000, P)]
    r = run(CUT, [(0, 2000, P)], above=upper)
    assert {"top_incomplete", "lost_material"} <= set(r["failures"])
    thin = [("s", 2000, 2100, WIDE), *upper]
    r = run(CUT, [(0, 2000, P)], above=thin)
    assert r["failures"] == ["lost_material"]
    assert [(m["z0"], m["z1"]) for m in r["missing"]] == [(2100, 2200)]


def test_reduction_not_done():
    r = run(CUT, [(0, 2200, P)], above=[("c", 2200, 5000, P)])
    assert r["reason"] is None and "above_target" in r["failures"]


def test_partial_base():
    r = run(BLOCKED, below=[("f", -300, 0, HALF)])
    assert r["failures"] == ["base_incomplete"]
    assert r["base_share"] == 0.5
    pair = [("f", -300, 0, HALF), ("g", -900, 0, REST)]
    assert run(BLOCKED, below=pair)["base"] == ["f", "g"]
    assert run(BLOCKED, below=[("f", -300, -1, WIDE)])["base_share"] == 0


def test_base_inside_foundation():
    deep = [("f", -300, 100, WIDE)]
    r = run(below=deep)
    assert r["check"] == "overlap" and r["overlaps"][0]["gid"] == "f"
    assert run(layers=[(100, 1700, P)], below=deep)["reason"] == "occupied"
    assert "lost_material" in run(layers=[(100, 1700, P)])["failures"]
    assert "base_changed" in run(layers=[(-100, 1700, P)])["failures"]


def test_every_layer():
    layers = [(0, 500, P), (500, 900, HALF), (900, 1700, P)]
    r = run(layers=layers)
    assert {"base_incomplete", "top_incomplete", "lost_material"} <= set(r["failures"])
    beam = ("b", 500, 900, box(250, 0, 4000, 700))
    assert run(layers=layers, below=[*BASE, beam])["reason"] == "occupied"
    low = ("b", 500, 800, box(250, 0, 4000, 700))
    assert "base_incomplete" in run(layers=layers, below=[*BASE, low])["failures"]


def test_source_profile():
    item = {**ITEM, "profile": box(0, 0, 600, 700)}
    r = run(item)
    assert r["failures"] == ["lost_material"] and r["profile"] == "source"
    side = ("n", 0, 1700, box(500, 0, 900, 700))
    assert run(item, below=[*BASE, side])["reason"] == "occupied"
    assert run()["profile"] == "layers"
    assert "outside_profile" in run({**ITEM, "profile": HALF})["failures"]


def test_boundary_precision():
    layers = [(0, 500, P), (500, 900, HALF), (900, 1700, P)]
    near = ("b", 500, 900, box(250.001, 0, 4000, 700))
    assert run(layers=layers, below=[*BASE, near])["reason"] == "occupied"
    far = ("b", 500, 900, box(250.1, 0, 4000, 700))
    assert run(layers=layers, below=[*BASE, far])["reason"] is None
    noisy = [(1e-9, 1700 - 1e-9, P)]
    assert run(layers=noisy)["reason"] == "occupied"


def test_separate_parts():
    pair = MultiPolygon([P, box(1000, 0, 1500, 700)])
    cap = box(-500, -500, 2000, 1200)
    above = [("d", 1700, 2000, cap), *SLAB]
    assert run(layers=[(0, 1700, pair)], above=above)["reason"] == "occupied"
    assert run(layers=[(0, 1700, pair)])["reason"] is None


def test_repeated_layers():
    r = run(layers=[(0, 1700, P), (500, 900, HALF)])
    assert r["failures"] == ["internal_overlap"]


@pytest.mark.parametrize("code", ["ok", "base_incomplete"])
def test_section_dispute_stays(code):
    r = run({**ITEM, "type": "conflict", "code": code})
    assert r["reason"] is None
    assert r["geometry"] == "occupied" and r["failures"] == ["section_dispute"]


@pytest.mark.parametrize(
    "patch",
    [
        {"type": "clearance"},
        {"code": "base_incomplete"},
        {"code": None},
        {"gid": ""},
        {"target": 1700},
        {"target": 0},
        {"target": None},
        {"z0": float("nan")},
        {"type": "blocked", "code": "lost_contact"},
    ],
)
def test_bad_item(patch):
    r = run({**ITEM, **patch})
    assert r["check"] == "invalid_input" and r["detail"]


def test_bad_geometry():
    bow = Polygon([(0, 0), (500, 700), (500, 0), (0, 700)])
    for kw in (
        {"layers": []},
        {"layers": [(0, 1700, bow)]},
        {"layers": [(1700, 0, P)]},
        {"above": [("w", 1700, 2000, CAP), *SLAB]},
        {"below": [("f", -300, 0, Polygon())]},
    ):
        assert run(**kw)["check"] == "invalid_input"
