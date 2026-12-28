"""Синтетические проверки прилегающих фрагментов плиты."""

import pytest
from app.contracts.cad_monolith import (
    MonolithElementFile,
    MonolithPlanPlate,
    MonolithPlanView,
)
from app.services.cad_sheet_axes import Seat, SheetView
from kr_slab_candidates import candidates
from shapely import Polygon, box

HOST = box(0, 0, 500, 500)
PART = box(500, 100, 620, 400)
SEAT = Seat(0, (100, 200))


def _mask(key: str, p: Polygon) -> MonolithElementFile:
    return MonolithElementFile(
        id=key,
        element_class="slab",
        polygons_pt=[[[list(v) for v in r.coords] for r in [p.exterior, *p.interiors]]],
    )


def _view(part: Polygon = PART, host: Polygon = HOST) -> SheetView:
    plan = MonolithPlanView(
        tops_mm=[3000],
        source="label",
        plates={
            "a": MonolithPlanPlate(
                mm=200,
                top_mm=3000,
                source="label",
                labels_mm=[200],
                label_pt=[20, 20, 60, 40],
            ),
            "b": MonolithPlanPlate(reason="no_label", candidate_mm=200),
        },
    )
    return SheetView(
        key="1",
        plan=plan,
        elements=[_mask("a", host), _mask("b", part)],
        vertical_classes={},
        scale=10,
        marks={},
        corners=(),
        upright=0,
    )


def test_profile_with_void_and_evidence():
    v = _view(Polygon(PART.exterior, [box(520, 140, 600, 310).exterior]))
    (a,) = candidates(v, SEAT)
    assert a["shape"].bounds == (5100, -3800, 6300, -800)
    assert len(a["shape"].interiors) == 1
    assert a["shape"].area == 2240000
    assert (a["key"], a["z0"], a["z1"]) == ("b", 2800, 3000)
    assert a["evidence"]["accepted"] is False
    assert a["evidence"]["host"] == "a"


@pytest.mark.parametrize(
    "part",
    [
        box(499, 100, 620, 400),
        box(501, 100, 620, 400),
        box(500, 500, 600, 600),
        box(500, 490, 600, 600),
    ],
)
def test_needs_shared_exterior_without_overlap(part: Polygon):
    assert not candidates(_view(part), SEAT)


def test_cannot_fill_hole():
    host = Polygon(box(0, 0, 800, 600).exterior, [PART.exterior])
    assert not candidates(_view(host=host), SEAT)


@pytest.mark.parametrize(
    ("key", "update"),
    [
        ("a", {"top_mm": 3200}),
        ("a", {"source": "same_fill"}),
        ("a", {"zones": [1]}),
        ("a", {"label_pt": None}),
        ("b", {"candidate_mm": 220}),
        ("b", {"reason": "covered_opening"}),
        ("b", {"confirmed": False}),
    ],
)
def test_unproved(key: str, update: dict[str, object]):
    v = _view()
    v.plan.plates[key] = v.plan.plates[key].model_copy(update=update)
    assert not candidates(v, SEAT)


def test_repeated_levels():
    v = _view()
    v.plan.tops_mm.append(6000)
    assert not candidates(v, SEAT)
