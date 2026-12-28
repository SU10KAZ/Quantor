from types import SimpleNamespace

import pytest
from kr_acceptance import review
from kr_axis_bubbles import groups
from kr_model_checks import proposals, sections, storey_chains
from kr_review_files import changes, openings
from kr_section_pages import SectionBook
from shapely import Polygon, box


def test_disjoint_intervals_and_revision():
    rows = [
        {"kind": "floor_slab", "z0": i - 200, "z1": i, "tag": "a", "gid": str(i)}
        for i in [0, 3000, 6000, 9000]
    ]
    labels = {
        i: [(0.1, 0.8 - i / 15000, 0.15, 0.82 - i / 15000)]
        for i in [0, 3000, 6000, 9000]
    }
    book = SectionBook("x", (SimpleNamespace(page=7, labels=labels),))
    assert all(
        r["candidate"] and not r["accepted"]
        for r in storey_chains(rows, book, "x", set())
    )
    assert not any(r["candidate"] for r in storey_chains(rows, book, "x", {7}))
    assert all(r["code"] == "pair_absent" for r in sections(rows, book, "x", set()))
    with pytest.raises(ValueError):
        sections(rows, book, "y", set())


def test_grid_separate_prefix_and_scale():
    circles = [(x * 20, 0, 5) for x in range(1, 4)] + [
        (0, y * 20, 5) for y in range(1, 4)
    ]
    words = [
        (x - 1, y - 1, x + 1, y + 1, "2." + name)
        for (x, y, _), name in zip(circles, "123АБВ")
    ]
    g = groups(words, circles, 20)["2"]
    assert g["y"]["2.Б"] == -800
    assert not groups(words, circles[:-1], 20)
    assert not groups(words + words, circles, 20)
    assert (
        proposals(g, {"a": g, "b": g}, confirmed_scale=True)["code"]
        == "ambiguous_group"
    )
    assert proposals(g, {"a": g}, confirmed_scale=False)["code"] == "unconfirmed_scale"
    with pytest.raises(ValueError):
        groups(words, circles, float("nan"))


def test_hole_and_group():
    p = Polygon(box(0, 0, 100, 100).exterior, [box(10, 10, 20, 20).exterior])
    out = openings(
        {"beams": [{"gid": "b", "plate": "p", "decision": "preview"}]},
        [{"gid": "p", "kind": "floor_slab"}],
        {"p": p, "b": box(15, 15, 40, 40)},
    )
    assert out["beams"][0]["overlap_mm2"] == 25
    with pytest.raises(ValueError):
        changes(({"group": "a"}, [], {}), ({"group": "b"}, [], {}))


def test_same_names_are_not_a_match():
    a = {
        "source_sha256": "hash",
        "revision_id": "rev",
        "source_views": {"a": {}},
        "group": "g",
        "elements": 3,
        "ifc_sha256": "abc",
        "ledger_sha256": "xyz",
        "clashes": [],
        "faces": [],
        "face_counts": {},
    }
    qa = {"g": {"read": 3, "sha256": "abc", "absent": [], "errors": [], "mismatch": []}}

    def compare(b):
        return review([a], b, ["hash"], ["hash"], qa)

    assert compare([a])["reproduced"] and not compare([a])["accepted"]
    assert not compare([a | {"source_views": {"b": {}}}])["reproduced"]
    assert not compare([a | {"ifc_sha256": "def"}])["reproduced"]
    assert not compare([a | {"ledger_sha256": "other"}])["reproduced"]
    assert compare([])["without_bodies"] == ["hash"]
    with pytest.raises(ValueError):
        compare([a, a])


def test_retry_retains_good_pages():
    from kr_region_retry import plan, recovered

    a = {"page": 1, "status": "ok", "elements": [1], "diagnostics": {}}
    b = {"page": 2, "status": "scale_unconfirmed", "elements": [], "diagnostics": {}}
    d = {
        "source": {"pdf_sha256": "s"},
        "generator_version": "v",
        "params": {},
        "pages": [a, b],
    }
    assert list(plan(d, "s")["pages"]) == [2]
    with pytest.raises(ValueError):
        plan(d, "other")
    assert recovered(d, d | {"pages": [a, a | {"page": 2}]}) == [2]
    with pytest.raises(ValueError):
        recovered(d, d | {"pages": [a | {"elements": []}, b]})


def test_columns_distinct_headers():
    from kr_plan_columns import columns

    assert columns([(0.25, 0.04), (0.75, 0.05)]) == [[0, 0, 0.5, 1], [0.5, 0, 1, 1]]
    assert not columns([(0.25, 0.04), (0.75, 0.3)])
    assert not columns([(0.25, 0.04), (0.35, 0.04)])
    assert not columns([(0.25, 0.04)])
