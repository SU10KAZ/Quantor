"""Привязка синтетических планов и этажей к координатам IFC."""

import json
import math
import sys
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.ifc_skills import (
    AxisLine,
    FrameRegistration,
    PlanTransform2D,
    RegistrationError,
    StagePElement,
    estimate_z_datum_mm,
    extract_ifc_grid_axes,
    match_stage_elements,
    match_stage_to_reference,
    parse_storey_elevation_mm,
    register_by_axes,
    register_by_control_points,
    stage_matcher,
    transform_stage_elements,
)
from tools.ifc_skills.reference_normalizer import (
    NormalizedReferenceElement,
    write_reference_jsonl,
)

_AXES = (
    AxisLine("  а ", (0, 0), (500, 0)),
    AxisLine("В", (0, 4000), (500, 4000)),
    AxisLine("1", (0, 0), (0, 1000)),
    AxisLine("2", (6000, 1000), (6000, 0)),
)


@pytest.mark.parametrize("angle", [90.0, 37.0])
@pytest.mark.parametrize("scale", [1.0, 1.05])
def test_register_axes(angle: float, scale: float) -> None:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def world(x: float, y: float) -> tuple[float, float]:
        return 32750 + scale * (c * x - s * y), -47200 + scale * (s * x + c * y)

    refs = [
        AxisLine(label, world(*axis.end_mm), world(*axis.start_mm))
        for label, axis in zip(("A", "b", "1", "2"), _AXES)
    ]
    plan = register_by_axes(_AXES, reversed(refs))
    assert plan.matched_axes == ("1", "2", "A", "B")
    assert plan.rotation_deg == pytest.approx(angle)
    assert plan.scale == pytest.approx(scale)
    assert plan.max_residual_mm < 0.01
    assert math.dist(plan.apply_point(3400, -200), world(3400, -200)) < 0.01
    # При косом повороте экстремумы X лежат на противоположной диагонали.
    low, high = plan.apply_bbox((0, 0, -200), (6000, 4000, 0), 133250)
    assert math.dist(low, (world(0, 4000)[0], -47200, 133050)) < 0.01
    assert math.dist(high, (world(6000, 0)[0], world(6000, 4000)[1], 133250)) < 0.01


def test_axis_labels_and_duplicates() -> None:
    axis = AxisLine("  авекмноРстх   \t  1 ", (0, 0), (1, 0))
    assert axis.label == "ABEKMHOPCTX 1"
    duplicate = AxisLine("A", (0, 5), (10, 5))
    with pytest.raises(RegistrationError, match="HOLD_DO_NOT_GUESS"):
        register_by_axes(_AXES, (*_AXES, duplicate))


@pytest.mark.parametrize(
    "axes",
    [
        _AXES[:2],
        (_AXES[0], _AXES[2]),
        (_AXES[0], _AXES[2], AxisLine("3", (0, 0), (1, 1))),
        (*_AXES[:2], AxisLine("3", (0, 0), (100, 10))),
        (_AXES[0], _AXES[2], AxisLine("2", (999, 0), (999, 1))),
    ],
)
def test_insufficient_intersections(axes: tuple[AxisLine, ...]) -> None:
    with pytest.raises(RegistrationError):
        register_by_axes(axes, axes)


def test_axis_span_is_measured_in_reference() -> None:
    base = (_AXES[0], _AXES[2])
    stage = (
        *base,
        AxisLine("2", (500, 0), (500, 1)),
        AxisLine("B", (0, 400), (1, 400)),
    )
    ref = (
        *base,
        AxisLine("2", (1000, 0), (1000, 1)),
        AxisLine("B", (0, 800), (1, 800)),
    )
    assert register_by_axes(stage, ref).scale == 2.0
    with pytest.raises(RegistrationError):
        register_by_axes(ref, stage)


def test_two_points_cannot_validate_scale() -> None:
    axes = (_AXES[0], _AXES[2], _AXES[3])
    displaced = (*axes[:2], AxisLine("2", (6400, 0), (6400, 1)))
    with pytest.raises(RegistrationError):
        register_by_axes(axes, displaced, allow_scale=True)
    assert register_by_axes(axes, axes, allow_scale=False).scale == 1
    with pytest.raises(RegistrationError):
        register_by_control_points(
            [((0, 0), (0, 0)), ((6000, 0), (6400, 0))], allow_scale=True
        )


def test_scale_requires_transverse_span_in_reference() -> None:
    axes = (*_AXES[1:], AxisLine("3", (3000, 0), (3000, 1)))
    with pytest.raises(RegistrationError):
        register_by_axes(axes, axes)
    for offset in (0, 499):
        points = [(0, 0), (3000, offset), (6000, 0)]
        with pytest.raises(RegistrationError):
            register_by_control_points(zip(points, points), allow_scale=True)
    stage = [(0, 0), (1500, 250), (3000, 0)]
    ref = [(0, 0), (3000, 500), (6000, 0)]
    assert register_by_control_points(zip(stage, ref), allow_scale=True).scale == 2
    with pytest.raises(RegistrationError):
        register_by_control_points(zip(ref, stage), allow_scale=True)


def test_control_scale_limits() -> None:
    small = [(0, 0), (3000, 0), (0, 3000)]
    large = [(0, 0), (9000, 0), (0, 9000)]
    with pytest.raises(RegistrationError, match="Масштаб"):
        register_by_control_points(zip(small, large), allow_scale=True)
    with pytest.raises(RegistrationError, match="Масштаб"):
        register_by_control_points(zip(large, small), allow_scale=True)
    plan = register_by_control_points(zip(small, large), allow_scale=True, max_scale=3)
    assert plan.scale == 3
    with pytest.raises(RegistrationError):
        register_by_control_points(zip(small, small), allow_scale=True, min_scale=1.1)


def test_reject_residual_scale_and_reflection() -> None:
    displaced = (*_AXES[:3], AxisLine("2", (6400, 0), (6400, 1)))
    with pytest.raises(RegistrationError, match="невязка"):
        register_by_axes(_AXES, displaced)
    reflected = (*_AXES[:3], AxisLine("2", (-6000, 0), (-6000, 1)))
    with pytest.raises(RegistrationError):
        register_by_axes(_AXES, reflected)
    enlarged = (
        _AXES[0],
        AxisLine("B", (0, 12000), (1, 12000)),
        _AXES[2],
        AxisLine("2", (18000, 0), (18000, 1)),
    )
    with pytest.raises(RegistrationError, match="Масштаб"):
        register_by_axes(_AXES, enlarged)
    with pytest.raises(RegistrationError):
        register_by_axes(_AXES, enlarged, allow_scale=False, max_scale=3)
    assert register_by_axes(_AXES, enlarged, max_scale=3).scale == 3


def test_control_span_uses_actual_pair_distance() -> None:
    diagonal = [(0, 0), (600, 800)]
    assert register_by_control_points(zip(diagonal, diagonal)).scale == 1
    # Диагональ габарита больше метра, но ни одна пара не набирает метр.
    points = [(0, 400), (400, 0), (800, 400), (400, 800)]
    with pytest.raises(RegistrationError):
        register_by_control_points(zip(points, points))


def test_control_points() -> None:
    pairs = [((0, 0), (300, 700)), ((1000, 0), (300, -300))]
    plan = register_by_control_points(pairs)
    assert plan.scale == 1
    assert plan.rotation_deg == -90
    assert plan.apply_point(100, 500) == (800, 600)
    assert plan.matched_axes == ()
    scaled = [pairs[0], ((1000, 0), (300, -500)), ((0, 1000), (1500, 700))]
    with pytest.raises(RegistrationError):
        register_by_control_points(scaled)
    assert register_by_control_points(scaled, allow_scale=True).scale == 1.2
    with pytest.raises(RegistrationError):
        register_by_control_points(pairs[:1])
    with pytest.raises(RegistrationError):
        register_by_control_points([pairs[0], ((999, 0), (300, -299))])
    with pytest.raises(RegistrationError):
        register_by_control_points(pairs, max_residual_mm=math.nan)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("+50.100", 50100),
        ("-3,600", -3600),
        ("Этаж 12 отм. +36.650", 36650),
        ("−3.600", -3600),
        ("отм. +12,450", 12450),
        ("±0.000", 0),
        ("0.000", 0),
        ("+3,600 / +3.600", 3600),
        ("+3.600 / +7.200", None),
        ("+3.600-+7.200", None),
        ("+3.600 / 7.200", None),
        ("0.000 / −3.600", None),
        ("0.000 и -3.600", None),
        ("Этаж 15", None),
        ("10.000", None),
        ("+4.00", None),
        ("+4.0001", None),
        (None, None),
    ],
)
def test_elevation(name: str | None, expected: float | None) -> None:
    assert parse_storey_elevation_mm(name) == expected


def _slab(name: str, top: float, x: float = 0.0) -> NormalizedReferenceElement:
    return NormalizedReferenceElement(
        global_id=name,
        ifc_class="IfcSlab",
        kind="floor_slab",
        name=name,
        container_storey="0.000",
        actual_storey_by_z=None,
        storey_elevation_mm=None,
        bbox_min_mm=(48200, 20000 + x, top - 200),
        bbox_max_mm=(50000, 23000 + x, top),
        centroid_mm=None,
        thickness_mm=200,
        overall_width_mm=None,
        overall_height_mm=None,
        openings_mm=(),
    )


def test_datum_uses_container_elevation_instead_of_slab_top_and_bottom_storey() -> None:
    lower = replace(
        _slab("S1", 136850),
        container_storey="+3.600",
        storey_elevation_mm=136850,
        actual_storey_by_z="0.000",
    )
    upper = replace(
        _slab("S2", 140450),
        container_storey="+7.200",
        storey_elevation_mm=140450,
        actual_storey_by_z="+3.600",
    )
    assert estimate_z_datum_mm([lower, upper]) == (133250, 0, 2)
    assert estimate_z_datum_mm(
        [replace(lower, bbox_max_mm=None), replace(upper, bbox_max_mm=(1, 1, 140400))]
    ) == (133250, 0, 2)


def test_datum_requires_reliable_container_elevations() -> None:
    lower = replace(_slab("S1", 133250), storey_elevation_mm=133250)
    upper = replace(_slab("S2", 136850), container_storey="+3.600")
    mismatch = replace(
        upper,
        actual_storey_by_z="0.000",
        storey_elevation_mm=133250,
        bim_defect_codes=("storey_z_mismatch",),
    )
    assert estimate_z_datum_mm([lower, upper, mismatch], min_storeys=1) == (
        133250,
        0,
        1,
    )
    with pytest.raises(RegistrationError):
        estimate_z_datum_mm([replace(lower, storey_elevation_mm=None), upper])
    with pytest.raises(RegistrationError):
        estimate_z_datum_mm([lower, upper, mismatch])


@pytest.mark.parametrize("delta", [0, 1])
def test_sections_at_same_level_count_once(delta: int) -> None:
    first = replace(
        _slab("S1", 136850),
        container_storey="Секция А +3.600",
        storey_elevation_mm=136850,
    )
    second = replace(
        first,
        global_id="S2",
        container_storey=f"Секция Б +3.60{delta}",
        storey_elevation_mm=136850 + delta,
    )
    with pytest.raises(RegistrationError, match="Недостаточно этажей"):
        estimate_z_datum_mm([second, first], min_storeys=2)
    assert estimate_z_datum_mm([first, second], min_storeys=1) == (133250, 0, 1)


def test_storey_median_and_datum_residual_limit() -> None:
    lower = replace(_slab("S1", 133225), storey_elevation_mm=133225)
    upper = replace(
        _slab("S2", 136875), container_storey="+3.600", storey_elevation_mm=136875
    )
    refs = [lower, replace(lower, global_id="S3"), upper]
    assert estimate_z_datum_mm(refs) == (133250, 25, 2)
    with pytest.raises(RegistrationError):
        estimate_z_datum_mm(refs, max_residual_mm=24.9)
    with pytest.raises(RegistrationError):
        estimate_z_datum_mm([*refs, replace(upper, storey_elevation_mm=140475)])


def _registration() -> FrameRegistration:
    plan = register_by_control_points(
        [((0, 0), (50000, 20000)), ((6000, 0), (50000, 26000))]
    )
    return FrameRegistration(plan, 133250, 5, "control_points")


def test_registration_json_roundtrip_and_invalid_transform() -> None:
    registration = FrameRegistration(register_by_axes(_AXES, _AXES), 133250, 5)
    raw = json.loads(json.dumps(registration.to_dict()))
    assert FrameRegistration.from_dict(raw) == registration
    raw["plan"]["scale"] = 2
    with pytest.raises(RegistrationError):
        FrameRegistration.from_dict(raw)
    with pytest.raises(RegistrationError):
        PlanTransform2D(0, 0, 0, 0, 0, 0, 0, ())


def _stage(name: str, x: float) -> StagePElement:
    return StagePElement(
        name,
        "floor_slab",
        name,
        "0.000",
        (x, 0, -200),
        (x + 3000, 1800, 0),
        thickness_mm=200,
    )


def test_transform_preserves_explicit_parameters_and_original() -> None:
    params: dict[str, float] = {"bottom_mm": -190, "top_mm": 10, "width_mm": 1800}
    slab = replace(_stage("S1", 0), parameters_mm=params)
    (transformed,) = transform_stage_elements([slab], _registration())
    assert transformed.parameters_mm == {
        "bottom_mm": 133060,
        "top_mm": 133260,
        "width_mm": 1800,
    }
    assert slab.parameters_mm["top_mm"] == 10
    assert slab.bbox_min_mm == (0, 0, -200)


def test_match_rotated_slabs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stage = [_stage("S1", 0), _stage("S2", 6000)]
    refs = [_slab("S1", 133250), _slab("S2", 133250, 6000)]
    before = match_stage_elements(stage, refs, registration=None)
    assert before == match_stage_to_reference(stage, refs)
    assert not any(row.match_status == "matched" for row in before)
    frame = _registration()
    after = match_stage_elements(iter(stage), refs, registration=frame)
    assert len(after) == len(stage)
    for row in after:
        assert row.match_status == "matched"
        assert row.element_key == row.reference_global_id
        assert row.iou_2d == 1
        assert row.centroid_distance_mm == 0
        assert row.parameter_diffs == {"bottom_mm": 0, "top_mm": 0, "thickness_mm": 0}

    stages, reference = tmp_path / "stage.jsonl", tmp_path / "reference.jsonl"
    registration, matches = tmp_path / "registration.json", tmp_path / "matches.jsonl"
    stages.write_text("\n".join(json.dumps(asdict(s)) for s in stage), encoding="utf-8")
    write_reference_jsonl(reference, refs)
    registration.write_text(json.dumps(frame.to_dict()), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "match",
            "--stage-p",
            str(stages),
            "--reference",
            str(reference),
            "--registration-json",
            str(registration),
            "--out",
            str(matches),
        ],
    )
    stage_matcher.main()
    assert stage_matcher.read_matches_jsonl(matches) == after


def test_fake_grid_nested_placements_and_units() -> None:
    obj = SimpleNamespace
    assert extract_ifc_grid_axes(obj(by_type=lambda kind: [])) == []
    parent = obj(
        RelativePlacement=obj(
            Location=obj(Coordinates=(10, 20, 0)),
            RefDirection=obj(DirectionRatios=(0, 1, 0)),
        )
    )
    local = obj(
        RelativePlacement=obj(Location=obj(Coordinates=(2, 3))), PlacementRelTo=parent
    )
    line = obj(Points=[obj(Coordinates=(0, 0)), obj(Coordinates=(4, 0))])
    indexed = obj(Points=obj(CoordList=[(0, 0), (0, 1), (0, 2)]))
    grid = obj(
        ObjectPlacement=local,
        UAxes=[obj(AxisTag="А", AxisCurve=line)],
        VAxes=[obj(AxisTag="1", AxisCurve=indexed)],
        WAxes=[obj(AxisTag="2", AxisCurve=line, SameSense=False)],
    )
    unit = obj(UnitType="LENGTHUNIT", Name="METRE", Prefix=None)
    project = obj(UnitsInContext=obj(Units=[unit]))
    entities = {"IfcProject": [project], "IfcGrid": [grid]}
    model = obj(by_type=entities.__getitem__)
    assert extract_ifc_grid_axes(model) == [
        AxisLine("A", (7000, 22000), (7000, 26000)),
        AxisLine("1", (7000, 22000), (5000, 22000)),
        AxisLine("2", (7000, 26000), (7000, 22000)),
    ]


@pytest.mark.parametrize("factor", [1.0, 1000.0])
def test_ifc_grid_in_memory(factor: float) -> None:
    ifc = pytest.importorskip("ifcopenshell")
    model = ifc.file(schema="IFC4")
    create = model.create_entity
    unit = create(
        "IfcSIUnit",
        UnitType="LENGTHUNIT",
        Name="METRE",
        Prefix="MILLI" if factor == 1000 else None,
    )
    create("IfcProject", UnitsInContext=create("IfcUnitAssignment", Units=[unit]))
    location = create("IfcCartesianPoint", Coordinates=(factor, -factor, 0.0))
    rotation = create("IfcDirection", DirectionRatios=(0.0, 1.0, 0.0))
    relative = create("IfcAxis2Placement3D", Location=location, RefDirection=rotation)
    placement = create("IfcLocalPlacement", RelativePlacement=relative)
    polyline = create(
        "IfcPolyline",
        Points=[
            create("IfcCartesianPoint", Coordinates=p)
            for p in ((0.0, 0.0), (factor, 0.0))
        ],
    )
    points = create(
        "IfcCartesianPointList2D",
        CoordList=[(factor, factor), (0.0, factor), (0.0, 0.0)],
    )
    indexed = create(
        "IfcIndexedPolyCurve", Points=points, Segments=[create("IfcLineIndex", (3, 2))]
    )
    create(
        "IfcGrid",
        ObjectPlacement=placement,
        UAxes=[create("IfcGridAxis", AxisTag="A", AxisCurve=polyline, SameSense=True)],
        VAxes=[create("IfcGridAxis", AxisTag="1", AxisCurve=indexed, SameSense=True)],
    )
    assert extract_ifc_grid_axes(model) == [
        AxisLine("A", (1000, -1000), (1000, 0)),
        AxisLine("1", (1000, -1000), (0, -1000)),
    ]
