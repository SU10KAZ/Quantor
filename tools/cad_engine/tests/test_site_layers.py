"""Контроль источников и геометрии отдельной пробы, без частных данных."""

from monolith_site import geometry, parts
from shapely import Polygon, box
from site_contacts_check import Scene, View, check
from site_layers import Patch, _disjoint
from site_pair_masks import _classify_holes, _openings
from site_sections import Line, _rows, paired_depths


def test_section_needs_three_anchors_and_keeps_disagreement() -> None:
    lines: list[Line] = []
    for x, last in [(100, 12), (400, 13)]:
        for floor, z in enumerate([3, 6, 9, last], start=1):
            y = 400 - floor * 50
            lines.extend(
                [
                    (x, y, x + 40, y + 10, f"{floor} этаж"),
                    (x + 50, y - 5, x + 80, y, f"+{z},000"),
                ]
            )
    known = {1: 3000, 2: 6000, 3: 9000}
    assert not _rows(lines, {1: 3000, 2: 6000}, [], [])
    assert not _rows(lines, {**known, 2: 6300}, [], [])
    chains: list[dict[str, int | float]] = []
    dimensions = [(80.0, 345.0, "250"), (70.0, 345.0, "2750")]
    assert _rows(lines, known, dimensions, chains)[4] == {12000, 13000}
    assert len(chains) == 1 and chains[0]["short_mm"] == 250
    lines.append((150, 195, 180, 200, "+11,000"))
    assert _rows(lines, known, [], [])[4] == {13000}


def test_mark_and_depth_must_both_be_in_the_same_paint() -> None:
    words = [(20.0, 20.0, "-1,450"), (32.0, 20.0, "t=350")]
    base = box(0, 0, 40, 40)
    assert paired_depths(words, base, 90) == [(-1450, 350)]
    assert not paired_depths(words, base, 0)
    assert not paired_depths(words, base - box(18, 18, 22, 22), 90)
    assert not paired_depths([*words, (19, 20, "+1,450")], base, 90)


def test_disputed_boundaries_are_not_assigned_twice() -> None:
    def patch(index: int, x: float) -> Patch:
        return {
            "index": index,
            "top_mm": -1400,
            "thickness_mm": 300 + 50 * index,
            "parts_m": parts(box(x, 0, x + 1, 1)),
        }

    left = patch(1, 0)
    valid, held = _disjoint([left, patch(2, 0.9), patch(3, 2)])
    assert held == [1, 2] and [v["index"] for v in valid] == [3]
    valid, held = _disjoint([left, patch(2, 0.9999995)])
    assert not held
    a, b = [geometry(v["parts_m"]) for v in valid]
    assert a.disjoint(b) and a.area < 1 and b.area < 1


def test_repeated_symbol_must_come_from_another_view_without_a_wall() -> None:
    hole = box(1, 1, 3, 3)
    slab: View = {"slabs_m": parts(box(0, 0, 5, 5) - hole), "verticals_m": []}
    wall: View = {"slabs_m": [], "verticals_m": parts(box(0, 0, 1, 1))}
    symbol = Polygon([(1, 1), (2.9, 1), (1.2, 1.2), (1, 2.9)])
    first = {(1, 0): symbol}
    second = {(2, 0): symbol}
    assert not _openings(slab, wall, first, first, 0.01)["repeated"]
    assert _openings(slab, wall, first, second, 0.01)["repeated"] == [0]
    wall["verticals_m"] = parts(hole)
    result = _openings(slab, wall, first, second, 0.01)
    assert not result["repeated"] and result["conflicts"] == [0]


def test_typical_slab_conflicting_views_do_not_majority_vote() -> None:
    slab: View = {
        "slabs_m": parts(box(0, 0, 5, 5) - box(1, 1, 2, 2) - box(3, 3, 4, 4)),
        "verticals_m": [],
    }
    keys = ["1.1/2.1", "1.1/2.2", "1.1/2.3"]
    openings = {
        k: {"symbols": [0], "repeated": [0] if i < 2 else [], "conflicts": []}
        for i, k in enumerate(keys)
    }
    result = _classify_holes(
        {"1.1": slab}, openings, {keys[0]: [], keys[1]: [], keys[2]: [{"hole": 0}]}
    )["1.1"]
    assert result["conflict"] == [0] and result["unresolved"] == [1]
    assert not result["vertical_match"] and not result["opening_candidate"]


def test_unmarked_slab_can_be_a_surface_but_cannot_connect_levels() -> None:
    scene: Scene = {
        "accepted": False,
        "views": {
            "1.1": {
                "slabs_m": parts(box(0, 0, 4, 4)),
                "verticals_m": parts(box(1, 1, 2, 2)),
            },
        },
        "levels": [
            {
                "slab_view": "1.1",
                "vertical_view": "1.1",
                "top_mm": top,
                "thickness_mm": None if top == 3000 else 200,
                "vertical_top_mm": None,
            }
            for top in (0, 3000, 6000)
        ],
    }
    assert check(scene)["links"] == 0
    for i, z in enumerate((2800, 5800)):
        scene["levels"][i]["vertical_top_mm"] = z
        try:
            check(scene)
        except ValueError as exc:
            assert str(exc) in {"surface_only", "invalid_contact_height"}
        else:
            raise AssertionError("inferred_thickness")
        scene["levels"][i]["vertical_top_mm"] = None
