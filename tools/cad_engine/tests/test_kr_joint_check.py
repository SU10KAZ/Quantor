import json

import pytest
from kr_joint_check import joint
from shapely import MultiPolygon, Point, Polygon, box
from shapely.affinity import rotate

PLATE = box(0, 0, 1000, 1000)
HOLED = Polygon(PLATE.exterior.coords, [box(400, 400, 600, 600).exterior.coords])
COLUMN = box(1100, 100, 1300, 300)


def tongue(end):
    """Плита с языком шириной 3 мм от края до x=end."""
    return Polygon(
        [
            (0, 0),
            (1000, 0),
            (1000, 200),
            (end, 200),
            (end, 203),
            (1000, 203),
            (1000, 1000),
            (0, 1000),
        ]
    )


@pytest.mark.parametrize("role", ["inset", "zone"])
@pytest.mark.parametrize(
    ("profile", "obstacle", "code", "side", "distance"),
    [
        (box(1100, 0, 1300, 200), PLATE, "apart", "outside", 100),
        (box(1001, 0, 1300, 200), PLATE, "near", "outside", 1),
        (box(1000, 100, 1200, 300), PLATE, "edge_touch", "outside", 0),
        (box(1000, 1000, 1200, 1200), PLATE, "point_touch", "outside", 0),
        (box(450, 450, 550, 550), HOLED, "in_hole", "hole", 50),
        (box(401, 450, 550, 550), HOLED, "near", "hole", 1),
        (box(400, 450, 500, 550), HOLED, "hole_touch", "hole", 0),
        (box(400, 400, 600, 600), HOLED, "hole_touch", "hole", 0),
        (HOLED, box(400, 400, 600, 600), "edge_touch", "around", 0),
        (
            MultiPolygon([box(450, 450, 550, 550), box(1100, 0, 1200, 100)]),
            HOLED,
            "apart",
            "mixed",
            50,
        ),
    ],
)
def test_no_overlap_is_clear(role, profile, obstacle, code, side, distance):
    r = joint(profile, obstacle, role=role)
    assert (r["code"], r["clear"], r["overlap_mm2"]) == (code, True, 0)
    assert r["distance_mm"] == distance
    assert r["evidence"]["side"] == side


def test_contact_length():
    def length(profile, obstacle):
        return joint(profile, obstacle, role="inset")["evidence"]["contact_mm"]

    assert length(box(1000, 100, 1200, 300), PLATE) == 200
    assert length(box(400, 400, 600, 600), HOLED) == 800


def test_gap_depends_on_role():
    p = box(403, 450, 550, 550)
    assert joint(p, HOLED, role="inset")["code"] == "near"
    assert joint(p, HOLED, role="zone")["code"] == "in_hole"


@pytest.mark.parametrize(
    ("depth", "inset", "zone"),
    [
        (1, "micro_overlap", "micro_overlap"),
        (2, "micro_overlap", "micro_overlap"),
        (3, "micro_overlap", "overlap"),
        (5, "micro_overlap", "overlap"),
        (6, "overlap", "overlap"),
    ],
)
def test_depth_limit(depth, inset, zone):
    p = box(1000 - depth, 100, 1200, 300)
    for role, code in (("inset", inset), ("zone", zone)):
        r = joint(p, PLATE, role=role)
        assert (r["code"], r["clear"]) == (code, False)
        assert r["overlap_mm2"] == depth * 200
        for key in ("profile_depth_mm", "obstacle_depth_mm"):
            assert r["evidence"][key] == pytest.approx(depth, abs=0.02)
        if code == "micro_overlap":
            assert r["evidence"]["shift_mm"] == [depth, 0]


def test_long_wall_area_does_not_decide():
    plate = box(0, 0, 10000, 40000)
    graze = joint(box(9999, 0, 10199, 40000), plate, role="zone")
    assert graze["code"] == "micro_overlap" and graze["overlap_mm2"] == 40000
    # Конец стены: доля меньше, но заход 100 мм.
    end = joint(box(9900, 500, 29900, 700), plate, role="inset")
    assert end["code"] == "overlap" and end["overlap_mm2"] == 20000
    assert end["evidence"]["profile_share"] < 0.01
    # Тонкая стена на всю длину плиты: до её граней 100 мм, хотя доля плиты мала.
    across = joint(box(-500, 500, 10500, 700), plate, role="inset")
    assert across["code"] == "overlap" and across["evidence"]["cuts_obstacle"]
    assert across["evidence"]["profile_depth_mm"] == pytest.approx(100, abs=0.02)


def test_one_deep_place_among_micro():
    # Вдоль стены заход 1 мм, в одном месте выступ плиты 30 мм.
    plate = PLATE.union(box(1000, 500, 1030, 510))
    r = joint(box(999, 0, 1199, 1000), plate, role="inset")
    assert r["code"] == "overlap"


def test_rotated_micro_overlap():
    p, q = (rotate(g, 30, origin=(0, 0)) for g in (box(997, 100, 1197, 300), PLATE))
    r = joint(p, q, role="inset")
    assert r["code"] == "micro_overlap"
    assert r["overlap_mm2"] == pytest.approx(600, abs=1e-3)
    assert r["evidence"]["profile_depth_mm"] == pytest.approx(3, abs=0.02)


def test_hole_corner_and_tight_hole():
    corner = joint(box(398, 399, 500, 500), HOLED, role="inset")
    assert corner["code"] == "micro_overlap"
    assert corner["overlap_mm2"] == 302
    assert corner["evidence"]["shift_mm"] == [2, 1]
    tight = joint(box(399, 450, 601, 550), HOLED, role="inset")
    assert tight["code"] == "micro_tight" and not tight["clear"]
    assert tight["evidence"]["shift_mm"] is None
    assert len(tight["evidence"]["parts"]) == 2


@pytest.mark.parametrize(("end", "cuts"), [(1150, False), (1400, True)])
def test_thin_tongue_is_real_overlap(end, cuts):
    r = joint(COLUMN, tongue(end), role="inset")
    assert r["code"] == "overlap"
    assert r["evidence"]["profile_share"] < 0.02
    assert r["evidence"]["cuts_profile"] is cuts


def test_islands():
    middle = MultiPolygon([PLATE, box(1150, 150, 1160, 160)])
    r = joint(COLUMN, middle, role="inset")
    assert r["code"] == "overlap" and r["evidence"]["islands_inside"] == 1
    # Остров у грани мельче допуска: глубина мала, но это не край плиты.
    edge = MultiPolygon([PLATE, box(1100, 150, 1104, 154)])
    r = joint(COLUMN, edge, role="inset")
    assert (r["code"], r["evidence"]["reason"]) == ("ambiguous", "thin_part")
    # Остров внутри выреза касается колонны, пересечения нет.
    inner = MultiPolygon([HOLED, box(550, 450, 580, 550)])
    r = joint(box(450, 450, 550, 550), inner, role="inset")
    assert (r["code"], r["clear"]) == ("hole_touch", True)


def test_inclusion():
    p = box(100, 100, 300, 300)
    assert joint(p, PLATE, role="zone")["code"] == "inside"
    assert joint(PLATE, p, role="zone")["code"] == "contains"
    assert joint(PLATE, PLATE, role="zone")["code"] == "inside"
    r = joint(box(-1, 100, 199, 300), PLATE, role="zone")
    assert (r["code"], r["evidence"]["reason"]) == ("ambiguous", "almost_inside")


def test_profile_wider_than_hole():
    r = joint(box(300, 300, 700, 700), HOLED, role="inset")
    assert r["code"] == "overlap" and r["evidence"]["holes_met"] == 1
    assert r["overlap_mm2"] == 400**2 - 200**2


def test_micro_strip_cuts_neck():
    profile = Polygon(
        [
            (0, 0),
            (300, 0),
            (300, 100),
            (200, 100),
            (200, 4),
            (100, 4),
            (100, 100),
            (0, 100),
        ]
    )
    r = joint(profile, box(-50, -200, 350, 4), role="inset")
    assert (r["code"], r["evidence"]["reason"]) == ("ambiguous", "cut")


def test_inputs_kept_and_json_ready():
    p, q = box(399, 450, 601, 550), HOLED
    before = p.wkb, q.wkb
    r = joint(p, q, role="inset")
    assert (p.wkb, q.wkb) == before
    assert json.loads(json.dumps(r)) == r


def test_invalid_input():
    bow = Polygon([(0, 0), (10, 10), (10, 0), (0, 10)])
    for bad in (bow, Polygon(), Point(0, 0), None):
        with pytest.raises(ValueError, match="invalid_profile"):
            joint(bad, PLATE, role="inset")
        with pytest.raises(ValueError, match="invalid_obstacle"):
            joint(PLATE, bad, role="zone")
    with pytest.raises(ValueError, match="invalid_role"):
        joint(PLATE, PLATE, role="slab")
