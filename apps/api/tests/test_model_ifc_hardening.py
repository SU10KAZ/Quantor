"""Границы чисел, профилей и идентичности IFC на синтетических телах."""

from __future__ import annotations

import math
from dataclasses import replace
from hashlib import sha256

import pytest

from app.contracts.cad_slab_preview import (
    CadSheetBuildingRead,
    CadSheetFloorRead,
    CadSheetOmittedRead,
    CadSheetSlabRead,
    CadSheetViewRead,
)
from app.services.cad_mask_ifc import plan_masks
from app.services.model_ifc import FaceSetGeometry, ModelBuilding, ModelSolid, ModelStorey, Ring
from tests.test_model_ifc import (
    HOLE,
    PROJECT,
    REFERENCE_VIEW,
    SLAB,
    SQUARE,
    WALL,
    _axis,
    _entities,
    _export,
    _of,
    _write,
)


def _square(x: float, y: float, size: float) -> Ring:
    return [(x, y), (x + size, y), (x + size, y + size), (x, y + size)]


MICRO = _square(500, 500, 0.5)


def test_legacy_coordination_view_bytes() -> None:
    # Контрольные суммы тех же синтетических файлов до исправлений.
    assert sha256(_export(SLAB, WALL).data).hexdigest() == (
        "842d48709565908532ffa8991e1faa131c6b949f27e8cefe83873332b89f0527"
    )
    with_volume = replace(SLAB, report_shape_volume=True)
    assert sha256(_export(with_volume, WALL).data).hexdigest() == (
        "ce3633998c7a195a4dd8d3a9a629bdc3e673bcbb0dbb5dbb22f4f32fc0579dfe"
    )
    axes = [_axis("1", "vertical", 0), _axis("А", "horizontal", 0)]
    storey = ModelStorey("s", "Этаж", 3000, [SLAB, WALL])
    grid = _write([ModelBuilding("b", "Корпус", [storey], axes)])
    assert sha256(grid.data).hexdigest() == (
        "4d0d134a031fde9aa3cfcb2482c7864fd7e4d3e08de46fd9891b70aaf2b9856c"
    )
    proxy = ModelSolid("x", "stair", SQUARE, 3000, 5800)
    assert sha256(_export(SLAB, WALL, proxy).data).hexdigest() == (
        "c5ce176d277fe640364be11e11d7a4b5c0f8172eff9be2c88d792a79d341f7aa"
    )


def test_missing_or_wrong_opening_fails_closed_on_each_storey() -> None:
    door = ModelSolid("d", "door", HOLE, 3000, 5100, fills_opening_key="o")
    opening = ModelSolid("o", "opening", HOLE, 3000, 5100, host_key=WALL.key)
    for solids in ((door,), (door, replace(WALL, key="o")), (door, replace(opening, shell=()))):
        with pytest.raises(ValueError):
            _export(*solids, view_definition=REFERENCE_VIEW)
    lower = ModelStorey("s1", "Этаж 1", 3000, [WALL, opening])
    upper = ModelStorey("s2", "Этаж 2", 6000, [replace(door, z_bottom=6000, z_top=8100)])
    with pytest.raises(ValueError, match="fills_opening_key"):
        _write([ModelBuilding("b", "Корпус", [lower, upper])], view_definition=REFERENCE_VIEW)


def test_host_volume_rejects_separate_opening() -> None:
    opening = ModelSolid("o", "opening", HOLE, 3000, 5100, host_key=WALL.key)
    with pytest.raises(ValueError, match="NetVolume"):
        _export(opening, replace(WALL, report_shape_volume=True), view_definition=REFERENCE_VIEW)
    result = _export(
        opening, WALL, replace(SLAB, report_shape_volume=True), view_definition=REFERENCE_VIEW
    )
    entities = _entities(result.data)
    assert len(_of(entities, "IFCRELVOIDSELEMENT")) == 1
    assert len(_of(entities, "IFCQUANTITYVOLUME")) == 1


def test_stair_requires_geometry_or_parts() -> None:
    stair = ModelSolid("s", "stair", (), 3000, 5800)
    for view in ("CoordinationView", REFERENCE_VIEW):
        with pytest.raises(ValueError, match="лестница"):
            _export(stair, view_definition=view)

    flight = ModelSolid("f", "stair_flight", HOLE, 3000, 5800, parent_key=stair.key)
    for solids in ((stair, flight), (flight, stair)):
        result = _export(*solids, view_definition=REFERENCE_VIEW)
        assert result.report.written == {"stair": 1, "stair_flight": 1}


@pytest.mark.parametrize(
    ("element", "field"),
    [
        (ModelSolid("o", "opening", HOLE, 3000, 5100), "host_key"),
        (ModelSolid("o", "opening", HOLE, 3000, 5100, host_key="x"), "host_key"),
        (ModelSolid("l", "stair_landing", HOLE, 3000, 3200, parent_key=WALL.key), "parent_key"),
        (ModelSolid("f", "stair_flight", HOLE, 3000, 4200, parent_key="x"), "parent_key"),
    ],
)
def test_reference_invalid_relations(element: ModelSolid, field: str) -> None:
    with pytest.raises(ValueError, match=field):
        _export(WALL, element, view_definition=REFERENCE_VIEW)


POINTS = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
FACES = ((1, 3, 2), (1, 2, 4), (2, 3, 4), (3, 1, 4))


def test_stair_with_own_geometry_needs_no_parts() -> None:
    stair = ModelSolid("s", "stair", SQUARE, 3000, 5800)
    for solid in (stair, replace(stair, shell=(), mesh=FaceSetGeometry(POINTS, FACES))):
        assert _export(solid, view_definition=REFERENCE_VIEW).report.written == {"stair": 1}


def test_cube_rejects_inward_faces() -> None:
    points = tuple((x, y, z) for z in (0.0, 1.0) for x, y in _square(0, 0, 1))
    faces = (
        (1, 4, 3, 2),
        (5, 6, 7, 8),
        (1, 2, 6, 5),
        (2, 3, 7, 6),
        (3, 4, 8, 7),
        (4, 1, 5, 8),
    )
    FaceSetGeometry(points, faces)
    with pytest.raises(ValueError, match="ориентированы наружу"):
        FaceSetGeometry(points, tuple(face[::-1] for face in faces))


@pytest.mark.parametrize(
    "faces",
    [
        (),
        FACES[:-1],
        (*FACES, FACES[0]),
        (*FACES[1:], (1, 2, 3)),
        (*FACES[1:], (1, 2)),
        (*FACES[1:], (1, 3, 1)),
        (*FACES[1:], (0, 3, 2)),
        (*FACES[1:], (5, 3, 2)),
        (*FACES[1:], (True, 3, 2)),
        (*FACES[1:], (1.0, 3, 2)),
    ],
)
def test_invalid_mesh_indices_or_topology(faces: tuple[tuple[int, ...], ...]) -> None:
    with pytest.raises(ValueError):
        FaceSetGeometry(POINTS, faces)


@pytest.mark.parametrize(
    "points",
    [
        POINTS[:3],
        (*POINTS[:3], (0.0, 0.0, math.inf)),
        (*POINTS[:3], (math.nan, 0.0, 1.0)),
        (*POINTS[:3], (1.0, 1.0, 0.0)),
        (*POINTS[:3], (0.5, 0.0, 0.0)),
        (*POINTS[:3], (0.5, 0.0, 0.0004)),
    ],
)
def test_mesh_requires_finite_points_and_nonzero_face_area(
    points: tuple[tuple[float, float, float], ...],
) -> None:
    with pytest.raises(ValueError):
        FaceSetGeometry(points, FACES)


def test_closed_shells_sharing_only_a_vertex_are_not_manifold() -> None:
    points = (*POINTS, (-1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, -1.0))
    other_faces = tuple(tuple(i if i == 1 else i + 3 for i in face) for face in FACES)
    with pytest.raises(ValueError, match="поверхность"):
        FaceSetGeometry(points, (*FACES, *other_faces))


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_coordinates_and_levels_leave_no_step_records(bad: float) -> None:
    invalid = [
        ModelSolid(SLAB.key, SLAB.kind, [(bad, 0), *SQUARE[1:]], 2800, 3000),
        replace(SLAB, holes=[[(1000, bad), *HOLE[1:]]]),
        replace(SLAB, extra_profiles=[([(0, bad), *SQUARE[1:]], ())]),
        replace(SLAB, z_bottom=bad),
        replace(SLAB, z_top=bad),
    ]
    result = _export(*invalid)
    assert len(result.report.skipped) == len(invalid)
    assert result.data == _export().data
    with pytest.raises(ValueError, match="отметка этажа"):
        _export(SLAB, elevation=bad)


@pytest.mark.parametrize("x", [math.nan, math.inf, 1e307])
def test_invalid_grid_direction_or_calculated_endpoint(x: float) -> None:
    vertical = _axis("1", "vertical", 0)
    vertical.direction = [x, 1.0]
    axes = [vertical, _axis("А", "horizontal", 0)]
    with pytest.raises(ValueError, match="оси"):
        _write([ModelBuilding("b", "Корпус", [ModelStorey("s", "Этаж", 0, [SLAB])], axes)])


@pytest.mark.parametrize(
    ("solid", "elevation", "reason"),
    [
        (replace(SLAB, z_bottom=-1e308, z_top=1e308), 0, "высота"),
        (replace(SLAB, z_bottom=1e308, z_top=1.1e308), -1e308, "смещение"),
        (replace(SLAB, shell=_square(0, 0, 1e155)), 0, "площадь"),
        (replace(SLAB, z_top=1e305, report_shape_volume=True), 0, "объём"),
    ],
)
def test_overflow_before_extrusion(solid: ModelSolid, elevation: float, reason: str) -> None:
    result = _export(solid, elevation=elevation)
    assert reason in result.report.skipped[0][1]
    assert result.data == _export(elevation=elevation).data


@pytest.mark.parametrize(
    "holes",
    [
        [MICRO],
        [HOLE, _square(500, 500, 0.0004)],
        [_square(7000, 1000, 50)],
        [_square(0.0004, 500, 50)],
        [HOLE, _square(1500, 1500, 1000)],
        [HOLE, _square(1100, 1100, 50)],
        [[(10, 10), (40, 40), (10, 40), (20, 10)]],
    ],
)
def test_bad_hole_rejects_whole_solid(holes: list[Ring]) -> None:
    result = _export(replace(SLAB, holes=holes))
    assert "отверсти" in result.report.skipped[0][1].lower()
    assert result.data == _export().data


def test_touching_diagonal_is_checked_on_the_step_grid() -> None:
    outer = [(0, 0), (3000, 1000), (0, 1000)]
    hole = [(0.3, 0.1), (100, 150), (0.3, 150)]
    slab = ModelSolid("s", "floor_slab", outer, 0, 200, [hole])
    assert "касается" in _export(slab).report.skipped[0][1]


def test_micro_hole_far_from_origin_is_still_too_small() -> None:
    origin = 100_000_000
    outer = _square(origin, origin, 1000)
    hole = _square(origin + 1, origin + 1, 0.5)
    slab = ModelSolid("s", "floor_slab", outer, 0, 200, [hole])
    assert "отверстие" in _export(slab).report.skipped[0][1]


def test_bad_part_cannot_be_compensated_by_another() -> None:
    part = _square(7000, 1000, 100)
    result = _export(replace(SLAB, extra_profiles=[(part, [part])], report_shape_volume=True))
    assert result.report.skipped
    assert result.data == _export().data


@pytest.mark.parametrize("bad", [replace(SLAB, holes=[MICRO]), replace(SLAB, z_top=2800)])
def test_invalid_first_solid_does_not_reserve_key(bad: ModelSolid) -> None:
    result = _export(bad, SLAB)
    assert len(result.report.skipped) == 1
    assert result.data == _export(SLAB).data


@pytest.mark.parametrize(
    "other", [replace(SLAB, z_bottom=2600), replace(SLAB, z_top=3100), replace(SLAB, holes=())]
)
def test_conflicting_model_key_is_an_error(other: ModelSolid) -> None:
    with pytest.raises(ValueError, match="конфликт ключа"):
        _export(SLAB, other)


def _shared_shape() -> CadSheetBuildingRead:
    slab = CadSheetSlabRead(
        shape="1:s1", kind="slab", top_mm=0, thickness_mm=200, area_m2=1, volume_m3=0.2, holes=0
    )
    floor = CadSheetFloorRead(
        view="1", frame="volume", floor=1, top_mm=0, slabs=[slab], verticals=None, vertical_gaps=[]
    )
    view = CadSheetViewRead(
        view="1", title=None, common_axes=(2, 2), residual_mm=0, frame="volume", frame_note=None
    )
    empty = CadSheetOmittedRead(count=0, volume_m3=0, without_volume=0)
    return CadSheetBuildingRead(
        revision_id=PROJECT,
        job_id=PROJECT,
        document_id=PROJECT,
        filename="Тест.pdf",
        source_sha256="a" * 64,
        masks_sha256="b" * 64,
        generator_version="test",
        note="",
        grid_release_id=None,
        views_total=2,
        views_seated=2,
        reference="1",
        residual_mm=0,
        views=[view, view.model_copy(update={"view": "2"})],
        floors=[floor, floor.model_copy(deep=True, update={"view": "2"})],
        shapes_m={slab.shape: [[list(_square(11, -22, 1))]]},
        verticals_m={},
        excluded={},
        slabs_m3=0.4,
        verticals_m3=0,
        volume_gap_m3=0,
        omitted_zones=empty,
        omitted_beams=empty,
        omitted_capitals=empty,
    )


def test_shared_mask_different_thickness_has_stable_identifiers() -> None:
    model = _shared_shape()
    model.floors[1].slabs[0].thickness_mm = 400
    plan = plan_masks(model, "volume")
    keys = {s.z_bottom: s.key for s in plan.buildings[0].storeys[0].solids}
    assert set(keys) == {-200, -400} and len(set(keys.values())) == 2
    result = _write(plan.buildings)
    assert result.report.written == {"floor_slab": 2} and not result.report.skipped
    assert len({row.split("'")[1] for row in _of(_entities(result.data), "IFCSLAB")}) == 2
    model.floors.reverse()
    solids = plan_masks(model, "volume").buildings[0].storeys[0].solids
    assert {s.z_bottom: s.key for s in solids} == keys


def test_invalid_first_mask_leaves_legacy_key_free() -> None:
    model = _shared_shape()
    model.floors[0].slabs[0].thickness_mm = 0
    plan = plan_masks(model, "volume")
    assert "высота" in plan.skipped[0].reason
    assert [s.key for s in plan.buildings[0].storeys[0].solids] == ["1:s1:1"]
    assert _write(plan.buildings).report.written == {"floor_slab": 1}


def test_identical_mask_on_another_view_is_a_repeat() -> None:
    result = _write(plan_masks(_shared_shape(), "volume").buildings).report
    assert result.written == {"floor_slab": 1}
    assert [reason for _, reason in result.skipped] == ["повтор ключа конструкции"]


@pytest.mark.parametrize("with_ring", [False, True])
def test_missing_or_tiny_mask_hole_is_reported(with_ring: bool) -> None:
    model = _shared_shape()
    model.floors.pop()
    slab = model.floors[0].slabs[0]
    slab.holes = 1
    if with_ring:
        model.shapes_m[slab.shape][0].append(list(_square(11.2, -21.8, 0.0005)))
    plan = plan_masks(model, "volume")
    assert not plan.buildings
    assert "отверсти" in plan.skipped[0].reason


@pytest.mark.parametrize("prefix", "0123")
def test_valid_global_id_prefix(prefix: str) -> None:
    gid = prefix + "Z" * 21
    assert f"IFCSLAB('{gid}',".encode() in _export(replace(SLAB, global_id=gid)).data


@pytest.mark.parametrize("prefix", "4Z_$")
def test_invalid_global_id_prefix(prefix: str) -> None:
    with pytest.raises(ValueError, match="invalid_or_duplicate_global_id"):
        _export(replace(SLAB, global_id=prefix + "Z" * 21))
