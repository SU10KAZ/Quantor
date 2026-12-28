import pytest
from kr_local_seat import offset_marks, resolution, split_foot, step_area
from shapely import box


def mark(**extra):
    d = {
        "top_mm": 300,
        "mm": 300,
        "plate_top_mm": 0,
        "plate_mm": 300,
        "label_pt": [1, 2],
        "closed_share": 1,
    }
    return {
        "shape": box(0, 0, 500, 500),
        "kind": "zone",
        "key": "z",
        "view": "v",
        "details": d | extra,
    }


def offset(zone, upper=()):
    p = box(0, 0, 500, 500)
    return offset_marks(p, p, p, 0, 3000, 3300, [zone], upper)


def test_second_view():
    assert offset(mark()) == ["v:z"]
    assert offset(mark(mm=600)) == ["v:z"]
    assert not offset(mark(mm=200))
    assert not offset(mark(), [mark()])
    assert offset(mark(), [mark(top_mm=3700, mm=400, plate_top_mm=3500, plate_mm=200)])


@pytest.mark.parametrize(
    "detail",
    [
        {"label_pt": None},
        {"top_mm": -300},
        {"closed_share": 0.95},
        {"plate_top_mm": 1},
        {"mm": None},
    ],
)
def test_bad_marks(detail):
    assert not offset(mark(**detail))


def test_beam_border():
    beam = {"kind": "beam", "shape": box(-50, 0, 1, 500), "details": {}}
    assert offset(mark(), [beam])
    assert not offset(mark(), [beam | {"shape": box(-50, 0, 2, 500)}])
    assert not offset(mark(), [beam | {"kind": "unresolved_zone"}])


def test_cover():
    p = box(0, 0, 500, 500)
    cap = split_foot(p, p, 1, p, box(-100, 0, 1, 500))
    assert cap.equals(box(1, 0, 500, 500))
    assert split_foot(p, p, 1, p, box(0, 0, 100, 500)) is None
    assert split_foot(p, p, 1, p, box(40, 40, 60, 60)) is None
    assert split_foot(box(10, 0, 510, 500), p, 1, p, box(0, 0, 1, 500)) is None


def test_local_plate():
    host = box(0, 0, 4000, 4000).difference(box(50, 50, 100, 100))
    zone = box(0, 0, 2000, 2000)
    d = mark(top_mm=-650)["details"]

    def build(details, feet, protected=()):
        return step_area(host, zone, details, -950, -650, -300, 0, protected, feet)

    feet = [box(200, 200, 600, 600)]
    net = build(d, feet)
    assert net.area + host.difference(net).area == host.area
    assert not net.intersects(box(60, 60, 90, 90))
    assert build(d, feet, feet) is None
    assert build(d, []) is None
    assert build(d | {"mm": 350}, feet) is None
    assert build(d, [box(0, 0, 200, 200)]) is None


def test_close_only_new_full():
    t = {"old": 1, "now": 2, "opposite": 2, "parts": ["k"]}
    r = {"type": "clearance"}
    assert resolution(r, t, None) == "contact"
    for extra in [{"old": 2}, {"opposite": 0}, {"now": 1}, {"parts": []}]:
        assert resolution(r, t | extra, None) is None


def test_replaced():
    r = {"type": "blocked", "target": 2200, "z0": 0}
    t = {"now": 2, "opposite": 2, "z1": 2200, "parts": ["k"]}
    a = {
        "z0": 0,
        "z1": 2200,
        "target": 2200,
        "profile": "source",
        "accepted": False,
        "failures": [],
        "plate": True,
        "reason": "replaced",
    }
    assert resolution(r, t, a) == "partition"
    assert resolution(r | {"type": "conflict"}, t, a) is None
    assert resolution(r, t, a | {"plate": False}) is None
    assert resolution(r, t, a | {"failures": ["gap"]}) is None


def test_pipeline_two_views():
    from kr_seat_plan import proposals

    meta = {
        "accepted": False,
        "group": "g",
        "revision_id": "R",
        "source_sha256": "a",
        "masks_sha256": "b",
    }
    item = {
        "group": "g",
        "revision": "R",
        "sha": "a",
        "masks": "b",
        "type": "clearance",
        "side": "top",
        "z0": 0,
        "z1": 3000,
        "gid": "w",
        "tag": "2.2:w:1",
        "linked": "roof",
        "view": "2.2",
    }
    body = box(0, 0, 500, 500)
    plate = box(-100, -100, 1000, 1000)
    rows = {
        "w": {
            "tag": item["tag"],
            "view": "2.2",
            "kind": "monolith_wall",
            "z0": 0,
            "z1": 3000,
        },
        "roof": {
            "kind": "floor_slab",
            "gid": "roof",
            "view": "3",
            "z0": 3300,
            "z1": 3500,
        },
        "base": {"kind": "floor_slab", "view": "2.1", "z0": -300, "z1": 0},
    }
    maps = {"2.1": {"z": mark() | {"view": "2.1"}}, "2.2": {}, "3": {}}

    def run():
        return proposals(
            meta, rows, {"w": body, "roof": plate, "base": plate}, maps, {}, [item]
        )

    (patch,) = run()
    assert (
        patch["marks"] == ["2.1:z"]
        and patch["z1"] == 3300
        and patch["accepted"] is False
    )
    maps["2.1"]["z"]["shape"] = box(1, 0, 500, 500)
    assert not run()
    item["revision"] = "different"
    with pytest.raises(ValueError, match="different_revision"):
        run()


def test_move_requires_vacant_old_level():
    row = {"type": "change", "code": "ok", "z0": -5000, "z1": -950, "target": -300}
    s = {"now": 2, "opposite": 2, "parts": ["part"], "tags": ["t"], "z1": -950}
    a = {
        "profile": "source",
        "z0": -5000,
        "z1": -950,
        "target": -300,
        "failures": ["gap_to_target", "target_incomplete"],
        "plate": False,
        "target_share": 0,
        "base_share": 1,
        "top_share": 1,
        "impossible": True,
        "accepted": False,
    }
    w = {
        "detail": mark(top_mm=-650)["details"],
        "tag": "t",
        "basis": "step",
        "accepted": False,
        "z0": -950,
        "z1": -650,
    }
    assert resolution(row, s, a, w) == "step"
    for extra in [
        {"target_share": 0.01},
        {"plate": True},
        {"base_share": 0.999},
        {"impossible": False},
    ]:
        assert resolution(row, s, a | extra, w) is None
