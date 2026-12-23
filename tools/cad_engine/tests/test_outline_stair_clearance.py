from dataclasses import replace
from hashlib import sha256
from typing import cast

import pytest
from outline_stair_clearance import (
    Finding,
    Part,
    Review,
    Slab,
    SlabRef,
    Span,
    View,
)
from outline_stair_clearance import (
    inspect_slab as audit,
)
from shapely.geometry import Polygon, box

VIEW = View("a" * 64, 1, 1, "A", 3000)
HOLE = box(2, 2, 5, 6)
SLAB = Polygon(box(0, 0, 10, 10).exterior, [HOLE.exterior])
CUT = Part(VIEW, "opening", "cut", HOLE)
FLIGHT = Part(VIEW, "run", "flight", box(3, 3, 4, 5), (2800, 2900))
OWNER = SlabRef(VIEW, "plate", sha256(SLAB.wkb).hexdigest())
SOURCE = Slab(VIEW, "plate", SLAB)


def inspect_slab(
    view: View, shape: Polygon, parts: tuple[Part, ...], *, slab_z_mm: Span | None = None
) -> Review:
    ref = SlabRef(view, "plate", sha256(shape.wkb).hexdigest())
    return audit(ref, Slab(view, "plate", shape), parts, slab_z_mm=slab_z_mm)


def test_net_slab_no_double_cut_and_no_symbol_promotion() -> None:
    initial = SLAB.wkb
    sign = Part(VIEW, "mark", "sign", HOLE)
    review = inspect_slab(VIEW, SLAB, (CUT, sign, FLIGHT), slab_z_mm=(2700, 3000))
    assert review.accounted == (("opening", 0),)
    assert review.findings == (
        Finding("mark", "void_inside", "ring:0"),
        Finding("run", "void_inside", "ring:0"),
        Finding("run", "slab_outside"),
    )
    assert SLAB.wkb == initial
    assert not inspect_slab(VIEW, SLAB, (sign,)).accounted


def test_duplicate_and_shifted_claims_do_not_hide_void() -> None:
    copy = replace(CUT, key="second", shape=Polygon(list(HOLE.exterior.coords)[::-1]))
    result = inspect_slab(VIEW, SLAB, (CUT, copy))
    assert not result.accounted
    assert [f.code for f in result.findings] == ["duplicate_cut"] * 2
    shifted = replace(CUT, shape=box(2, 2, 5, 6.00001))
    result = inspect_slab(VIEW, SLAB, (shifted, FLIGHT))
    assert not result.accounted
    assert [f.code for f in result.findings][:3] == [
        "unmatched_cut",
        "unlabelled_void",
        "void_inside",
    ]


@pytest.mark.parametrize(
    "other",
    [
        replace(VIEW, snapshot="b" * 64),
        replace(VIEW, building="B"),
        replace(VIEW, page=2),
        replace(VIEW, roi=2),
        replace(VIEW, level_mm=6000),
    ],
)
def test_never_join_by_xy(other: View) -> None:
    with pytest.raises(ValueError, match="foreign_part"):
        inspect_slab(VIEW, SLAB, (CUT, replace(FLIGHT, view=other)))


@pytest.mark.parametrize(
    ("span", "code"),
    [
        ((2900, 3000), "z_touch"),
        ((2899, 3000), "solid_overlap"),
        ((2901, 3000), "z_clear"),
        (None, "z_unknown"),
    ],
)
def test_capital_is_separate_from_flight_and_cut(
    span: tuple[float, float] | None, code: str
) -> None:
    cap = Part(VIEW, "candidate", "capital", box(3, 4, 8, 8), span)
    result = inspect_slab(VIEW, SLAB, (CUT, FLIGHT, cap))
    assert Finding("candidate", code, "run") in result.findings
    assert Finding("candidate", "capital_over_void", "ring:0") in result.findings
    assert result.accounted == (("opening", 0),)


def test_zone_boundary_does_not_limit_landing_or_flight_check() -> None:
    zone = Part(VIEW, "zone", "zone", box(5, 3, 6, 4))
    pad = Part(VIEW, "pad", "landing", box(4, 3, 6, 4), (2701, 3001))
    result = inspect_slab(VIEW, SLAB, (zone, pad), slab_z_mm=(2700, 3000))
    assert Finding("zone", "no_void_overlap") in result.findings
    assert Finding("zone", "void_touch", "ring:0") in result.findings
    assert Finding("pad", "void_partial", "ring:0") in result.findings
    assert Finding("pad", "solid_overlap", "slab") in result.findings


def test_two_openings_never_select_nearest() -> None:
    slab = Polygon(SLAB.exterior, [HOLE.exterior, box(6, 2, 9, 6).exterior])
    zone = Part(VIEW, "zone", "zone", box(3, 3, 7, 4))
    result = inspect_slab(VIEW, slab, (zone,))
    assert Finding("zone", "multiple_voids") in result.findings
    assert not result.accounted


def test_invalid_inputs_are_not_clean_reports() -> None:
    with pytest.raises(ValueError, match="unverified_span"):
        inspect_slab(replace(VIEW, level_mm=None), SLAB, (), slab_z_mm=(0, 1))
    with pytest.raises(ValueError, match="unverified_span"):
        inspect_slab(VIEW, SLAB, (replace(FLIGHT, z_mm=(0, 0)),))
    with pytest.raises(ValueError, match="non_solid"):
        inspect_slab(VIEW, SLAB, (replace(CUT, z_mm=(1, 2)),))
    with pytest.raises(ValueError, match="invalid_polygon"):
        inspect_slab(VIEW, Polygon(), ())
    with pytest.raises(ValueError, match="duplicate_key"):
        inspect_slab(VIEW, SLAB, (CUT, CUT))


@pytest.mark.parametrize(
    "bad",
    [
        (),
        (1,),
        (1, 2, 9),
        (False, True),
        (0, True),
        (0, "1"),
        (1, None),
        ("a", "b"),
        (0, float("inf")),
        (float("nan"), 1),
        (2, 1),
        (0, 10**500),
        [1, 2],
        1,
        True,
        "01",
        {},
    ],
)
def test_wrong_span_always_value_error(bad: object) -> None:
    span = cast(Span, bad)
    with pytest.raises(ValueError, match="unverified_span"):
        audit(OWNER, SOURCE, (), slab_z_mm=span)
    with pytest.raises(ValueError, match="unverified_span"):
        audit(OWNER, SOURCE, (replace(FLIGHT, z_mm=span),))


@pytest.mark.parametrize(
    "bad",
    [
        replace(VIEW, page=True),
        replace(VIEW, roi=True),
        replace(VIEW, level_mm=False),
        replace(VIEW, page=cast(int, 1.0)),
        replace(VIEW, snapshot="other"),
        replace(VIEW, snapshot=cast(str, 42)),
        replace(VIEW, building=cast(str, False)),
        replace(VIEW, level_mm=float("nan")),
        replace(VIEW, building=" "),
    ],
)
def test_check_each_view_before_comparing(bad: View) -> None:
    valid = replace(VIEW, level_mm=0)
    owner, source = replace(OWNER, view=valid), replace(SOURCE, view=valid)
    with pytest.raises(ValueError, match="invalid_view"):
        audit(replace(owner, view=bad), source, ())
    with pytest.raises(ValueError, match="invalid_view"):
        audit(owner, replace(source, view=bad), ())
    with pytest.raises(ValueError, match="invalid_view"):
        audit(owner, source, (replace(CUT, view=bad),))


def test_owner_and_geometry_must_match_independent_reference() -> None:
    for changed in (
        replace(SOURCE, key="another"),
        replace(SOURCE, view=replace(VIEW, page=3)),
        replace(SOURCE, key=cast(str, False)),
    ):
        with pytest.raises(ValueError, match="foreign_slab"):
            audit(OWNER, changed, ())
    with pytest.raises(ValueError, match="slab_geometry_mismatch"):
        audit(OWNER, replace(SOURCE, shape=Polygon(SLAB.exterior)), ())
    with pytest.raises(ValueError, match="foreign_slab"):
        audit(replace(OWNER, wkb_sha256="bad"), SOURCE, ())
    with pytest.raises(ValueError, match="foreign_part"):
        audit(OWNER, SOURCE, (replace(CUT, key=cast(str, [])),))


def test_topological_duplicates_not_coordinate_sequence_or_xy_alone() -> None:
    other = Polygon([(3, 3), (3, 4), (3, 5), (4, 5), (4, 3)])
    zone = Part(VIEW, "area", "zone", FLIGHT.shape)
    repeated = replace(FLIGHT, key="copy", shape=other)
    review = audit(OWNER, SOURCE, (zone, replace(zone, key="z", shape=other), FLIGHT, repeated))
    assert Finding("z", "duplicate_zone", "area") in review.findings
    assert Finding("copy", "duplicate_body", "run") in review.findings
    for span, code in [((2901, 3000), "z_clear"), (None, "same_xy_unknown_z")]:
        r = audit(OWNER, SOURCE, (FLIGHT, replace(repeated, z_mm=span)))
        assert Finding("copy", code, "run") in r.findings
        assert not any(f.code == "duplicate_body" for f in r.findings)


@pytest.mark.parametrize("size", [100, 300, 600])
def test_dense_rejected_sparse_checked(size: int) -> None:
    bodies = tuple(replace(FLIGHT, key=str(i)) for i in range(size))
    with pytest.raises(ValueError, match="check_budget"):
        audit(OWNER, SOURCE, bodies)
    sparse = tuple(replace(p, shape=box(i * 2, 20, i * 2 + 1, 21)) for i, p in enumerate(bodies))
    result = audit(OWNER, SOURCE, sparse)
    assert len(result.kinds) == size
    assert result.review_only and not result.accepted


def test_independent_finding_and_input_limits() -> None:
    with pytest.raises(ValueError, match="finding_budget"):
        audit(OWNER, SOURCE, tuple(replace(FLIGHT, key=str(i)) for i in range(50)))
    with pytest.raises(ValueError, match="item_budget"):
        audit(OWNER, SOURCE, (CUT,) * 4097)


def test_ring_candidates_also_charged_for_signs() -> None:
    outer = box(0, 0, 400, 10)
    slab = Polygon(outer.exterior, [box(3 * i, 1, 3 * i + 1, 2).exterior for i in range(1, 101)])
    signs = tuple(Part(VIEW, str(i), "sign", outer) for i in range(100))
    with pytest.raises(ValueError, match="check_budget"):
        inspect_slab(VIEW, slab, signs)
