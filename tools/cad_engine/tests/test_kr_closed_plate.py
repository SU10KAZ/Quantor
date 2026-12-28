"""Синтетический план с собственной выноской только у части плиты."""

import pytest
from app.contracts.cad_monolith import (
    MonolithElementFile,
    MonolithPagesFile,
    MonolithPlanPlate,
    MonolithPlanRepeat,
    MonolithPlanView,
)
from app.contracts.cad_slab_preview import CadSheetBuildingRead, CadSheetViewRead
from kr_closed_plate import Patch, patches
from shapely import MultiPolygon, Polygon, box

HOST = box(0, 0, 6000, 5000)
ZONE = box(0, 500, 2000, 3500)
HOLE = box(500, 1000, 900, 1400)


def mask(
    key: str, kind: str, *parts: Polygon, **details: object
) -> MonolithElementFile:
    return MonolithElementFile(
        id=key,
        element_class=kind,
        area_m2=sum(p.area for p in parts) / 1e6,
        polygons_pt=[
            [
                [[x / 10, y / 10] for x, y in ring.coords]
                for ring in [p.exterior, *p.interiors]
            ]
            for p in parts
        ],
        details=details,
    )


def zone(*parts: Polygon, **changes: object) -> MonolithElementFile:
    data: dict[str, object] = {
        "host_id": "s1",
        "closed_share": 1.0,
        "mm": 320,
        "top_mm": 0,
        "plate_mm": None,
        "label_pt": [10, 20, 60, 30],
    }
    return mask("z1", "zone", *(parts or (ZONE,)), **(data | changes))


def run(
    *elements: MonolithElementFile,
    host: Polygon = HOST,
    host_id: str = "s1",
    plate: MonolithPlanPlate | None = None,
    plan: MonolithPlanView | None = None,
) -> list[Patch]:
    view = CadSheetViewRead(
        view="7",
        title=None,
        frame="volume",
        common_axes=(2, 2),
        residual_mm=0,
        frame_note=None,
        sheet_accepted=True,
    )
    model = CadSheetBuildingRead.model_construct(views=[view], reference=view.view)
    plan = plan or MonolithPlanView(
        tops_mm=[0],
        plates={host_id: plate or MonolithPlanPlate(reason="zone_labels", zones=[1])},
    )
    doc = MonolithPagesFile.model_validate(
        {
            "generator_version": "synthetic",
            "pages": [
                {
                    "page": 7,
                    "status": "ok",
                    "sheet": {},
                    "scale": {"confirmed": True, "mm_per_pt": 10},
                    "axes": {"x_pt": {"1": 0, "2": 600}, "y_pt": {"А": 0, "Б": 500}},
                    "diagnostics": {"plan_views": {"views": [plan]}},
                    "elements": [mask(host_id, "slab", host), *elements],
                }
            ],
        }
    )
    before = model.model_copy(deep=True), doc.model_copy(deep=True)
    result = patches(model, doc)
    assert (model, doc) == before
    return result


def test_only_labelled_area_with_holes_and_full_depth() -> None:
    part = ZONE.difference(HOLE)
    (item,) = run(
        zone(part),
        mask("h", "slab_hole", HOLE),
        host=HOST.difference(HOLE),
        plate=MonolithPlanPlate(reason="zone_labels", zones=[1], candidate_mm=180),
    )
    assert item.keys() == {"view", "tag", "z0", "z1", "shape", "accepted"}
    assert (item["view"], item["tag"]) == ("7", "7:z1:1")
    assert (item["z0"], item["z1"]) == (-320, 0)
    assert item["accepted"] is False
    expected = box(0, -3500, 2000, -500).difference(box(500, -1400, 900, -1000))
    assert item["shape"].equals(expected)


def test_local_host_name_is_scoped_to_its_view() -> None:
    part = zone().model_copy(update={"id": "2-z1"})
    (item,) = run(part, host_id="2-s1")
    assert item["tag"] == "7:2-z1:1"
    assert run(part, host_id="3-s1") == []


def test_parts_stay_separate_and_edge_is_trimmed_inward() -> None:
    second = box(3000, 0, 4000, 1000)
    (item,) = run(zone(box(-1, 500, 2000, 3500), second))
    expected = MultiPolygon([box(0, -3500, 2000, -500), box(3000, -1000, 4000, 0)])
    assert item["shape"].equals(expected)


@pytest.mark.parametrize(
    "change",
    [
        {"closed_share": 0.9999},
        {"closed_share": True},
        {"closed_share": None},
        {"label_pt": None},
        {"label_pt": [1, True]},
        {"label_pt": [1, 2, 3]},
        {"mm": 0},
        {"mm": True},
        {"mm": 320.0},
        {"top_mm": None},
        {"top_mm": 1},
        {"top_mm": False},
        {"plate_mm": 180},
        {"plate_top_mm": -1},
        {"plate_top_mm": False},
        {"reason": "open_edge"},
        {"error": "conflict"},
        {"outside_grid": True},
        {"host_id": None},
        {"host_id": "s2"},
    ],
)
def test_needs_closed_zone_and_own_evidence(change: dict[str, object]) -> None:
    assert run(zone(**change)) == []


@pytest.mark.parametrize(
    "change",
    [
        {"mm": 200},
        {"reason": "no_label"},
        {"confirmed": False},
        {"top_mm": 5},
        {"zones": [2]},
        {"zones": [1, 1]},
        {"unresolved": [2]},
    ],
)
def test_host_must_be_proved_except_for_thickness(change: dict[str, object]) -> None:
    plate = MonolithPlanPlate(reason="zone_labels", zones=[1]).model_copy(update=change)
    assert run(zone(), plate=plate) == []


def test_ambiguous_or_repeated_plan() -> None:
    plate = MonolithPlanPlate(reason="zone_labels", zones=[1])
    plan = MonolithPlanView(tops_mm=[0], plates={"s1": plate})
    repeat = MonolithPlanRepeat(top_mm=0, sheet="other", area_m2=0.1)
    for change in (
        {"tops_mm": []},
        {"tops_mm": [0, 3000]},
        {"reason": "ambiguous_levels"},
        {"part_note": "unknown"},
        {"note": "conflict"},
        {"plates": {"s1": plate, "s2": plate}},
        {"repeats": {"s1": [repeat]}},
        {"repeats": {"z1": [repeat]}},
    ):
        assert run(zone(), plan=plan.model_copy(update=change)) == []


def test_cutouts_and_ambiguous_masks() -> None:
    assert run(zone(), host=HOST.difference(HOLE)) == []
    assert run(zone(), host=HOST.difference(box(200, 700, 201, 701))) == []
    for kind in ("slab_hole", "slab", "unresolved_zone"):
        assert run(zone(), mask("other", kind, HOLE)) == []
    assert run(zone(), zone()) == []
    assert run(zone().model_copy(update={"element_class": "unresolved_zone"})) == []
    assert run(zone().model_copy(update={"id": "uz1"})) == []


def test_area_and_distance_limits_are_independent() -> None:
    assert run(zone(box(-2, 0, 5000, 1000))) == []
    assert run(zone(box(-1, 0, 400, 1000))) == []
    assert run(zone(HOST)) == []
    assert run(zone().model_copy(update={"area_m2": 7})) == []
    broken = zone()
    broken.polygons_pt[0][0].pop()
    assert run(broken) == []


def test_touch_is_allowed_but_overlap_rejects_both() -> None:
    plate = MonolithPlanPlate(reason="zone_labels", zones=[1, 2])
    for start, count in ((2000, 2), (1999, 0)):
        other = zone(box(start, 500, 4000, 1000), mm=210, label_pt=[250, 80])
        other.id = "z2"
        assert len(run(zone(), other, plate=plate)) == count
        assert len(run(other, zone(), plate=plate)) == count


def test_unique_local_zone_reference():
    item = zone(ZONE)
    del item.details["host_id"]
    assert len(run(item)) == 1
