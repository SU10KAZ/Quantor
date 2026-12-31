"""Марши и площадки лестниц для IFC: геометрия, барьеры ADR-0078 и запись в Reference View."""

from __future__ import annotations

import math
import re
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import pytest

from app.contracts.cad_slab_preview import CadStairRead
from app.services.cad_stairs_ifc import (
    ASSUMPTION_KEYS,
    PACKAGE_UNSPECIFIED,
    StairAssemblySpec,
    StairFlightSpec,
    StairLandingSpec,
    build_flight_faceset,
    build_stair_solids,
    stair_from_cad_preview,
)
from app.services.model_ifc import FaceSetGeometry
from tests.test_model_ifc import (
    REFERENCE_VIEW,
    _checked_reference,
    _entities,
    _export,
    _guids,
    _of,
)

PACKAGE = "a" * 64
LOWER = StairFlightSpec(
    flight_id="lower",
    role="lower",
    start_xy_mm=(0.0, 600.0),
    end_xy_mm=(2700.0, 600.0),
    z_bottom_mm=3000.0,
    z_top_mm=4500.0,
    width_mm=1200.0,
    riser_count=10,
    tread_count=9,
    thickness_mm=160.0,
    resolution_source="confirmed",
)
UPPER = replace(
    LOWER,
    flight_id="upper",
    role="upper",
    start_xy_mm=(2700.0, 2000.0),
    end_xy_mm=(0.0, 2000.0),
    z_bottom_mm=4500.0,
    z_top_mm=6000.0,
)
LANDING = StairLandingSpec(
    landing_id="landing",
    shell_mm=((2700.0, 0.0), (4000.0, 0.0), (4000.0, 2600.0), (2700.0, 2600.0)),
    z_top_mm=4500.0,
    thickness_mm=200.0,
    resolution_source="confirmed",
)
STAIR = StairAssemblySpec(
    stair_id="st1",
    building_key="k1",
    storey_key="z3000",
    from_storey_key="z3000",
    to_storey_key="z6000",
    z_bottom_mm=3000.0,
    z_top_mm=6000.0,
    flights=(LOWER, UPPER),
    landings=(LANDING,),
    slab_opening_verified=True,
    accepted=True,
    resolution_source="confirmed",
)
# Как после пробного просмотра: не принято, толщин нет.
DRAFT = replace(
    STAIR,
    flights=tuple(replace(f, thickness_mm=None) for f in STAIR.flights),
    landings=(replace(LANDING, thickness_mm=None),),
    accepted=False,
    resolution_source="skill_assumption",
    slab_opening_verified=False,
    rule_package_sha256=PACKAGE,
)


def _volume(mesh: FaceSetGeometry) -> float:
    """Объём по теореме о дивергенции, независимо от проверки в `FaceSetGeometry`."""
    total = 0.0
    for face in mesh.faces:
        first, *rest = (mesh.coord_list[i - 1] for i in face)
        for b, c in pairwise(rest):
            total += (
                first[0] * (b[1] * c[2] - b[2] * c[1])
                + first[1] * (b[2] * c[0] - b[0] * c[2])
                + first[2] * (b[0] * c[1] - b[1] * c[0])
            )
    return total / 6


@pytest.mark.parametrize("angle", [0, 37, 90, 180, 217])
@pytest.mark.parametrize("treads", [9, 10])
def test_flight_is_closed_and_keeps_volume_in_any_direction(angle: int, treads: int) -> None:
    start = (12000.0, 7000.0)
    turn = math.radians(angle)
    end = (start[0] + 2700 * math.cos(turn), start[1] + 2700 * math.sin(turn))
    flight = replace(LOWER, start_xy_mm=start, end_xy_mm=end, tread_count=treads)
    mesh = build_flight_faceset(flight)

    edges = [(face[i - 1], v) for face in mesh.faces for i, v in enumerate(face)]
    assert len(edges) == len(set(edges))
    assert {(b, a) for a, b in edges} == set(edges)
    assert {i for face in mesh.faces for i in face} == set(range(1, len(mesh.coord_list) + 1))
    assert all(value == round(value, 3) for point in mesh.coord_list for value in point)
    assert min(z for _, _, z in mesh.coord_list) == 0

    going, rise = 2700 / treads, 150.0
    vertical = 160 * math.hypot(1, rise / going)
    expected = 1200 * (vertical * 2700 + treads * going * rise / 2)
    assert _volume(mesh) == pytest.approx(expected, rel=1e-5)


def test_thickness_is_measured_along_the_normal() -> None:
    mesh = build_flight_faceset(LOWER)
    right = mesh.coord_list[: len(mesh.coord_list) // 2]
    slope = 150 / 300
    # Первые две точки - наклонный низ, остальные - ступени.
    distances = [(z - slope * x) / math.hypot(1, slope) for x, _, z in right[2:]]
    assert min(distances) == pytest.approx(160, abs=0.002)


@pytest.mark.parametrize("thickness", [None, 0.0, -160.0, math.nan])
def test_flight_thickness_is_never_invented(thickness: float | None) -> None:
    with pytest.raises(ValueError, match="толщина"):
        build_flight_faceset(replace(LOWER, thickness_mm=thickness))


@pytest.mark.parametrize("thickness", [0.0, -200.0])
def test_non_positive_thickness_is_an_error(thickness: float) -> None:
    flight = replace(STAIR, flights=(replace(LOWER, thickness_mm=thickness), UPPER))
    landing = replace(STAIR, landings=(replace(LANDING, thickness_mm=thickness),))
    for stair in (flight, landing):
        with pytest.raises(ValueError, match="толщина"):
            build_stair_solids(stair)
    with pytest.raises(ValueError, match="draft_thickness_mm"):
        build_stair_solids(DRAFT, draft_mode=True, draft_thickness_mm=thickness)


@pytest.mark.parametrize(
    "flight",
    [
        replace(LOWER, end_xy_mm=LOWER.start_xy_mm),
        replace(LOWER, width_mm=0.0),
        replace(LOWER, z_top_mm=LOWER.z_bottom_mm),
        replace(LOWER, tread_count=0),
        replace(LOWER, tread_count=8),
        replace(LOWER, tread_count=11),
        replace(LOWER, end_xy_mm=(math.inf, 0.0)),
    ],
)
def test_bad_flight_parameters(flight: StairFlightSpec) -> None:
    with pytest.raises(ValueError, match="марш lower"):
        build_flight_faceset(flight)


def test_contracts_reject_unknown_source_and_bad_references() -> None:
    with pytest.raises(ValueError, match="resolution_source"):
        replace(LOWER, resolution_source="guess")
    with pytest.raises(ValueError, match="resolution_source"):
        replace(LANDING, resolution_source="")
    with pytest.raises(ValueError, match="resolution_source"):
        replace(STAIR, resolution_source="manual")
    with pytest.raises(ValueError, match="inferred_step_indices"):
        replace(LOWER, inferred_step_indices=(10,))
    with pytest.raises(ValueError, match="повторяются"):
        replace(STAIR, flights=(LOWER, LOWER))
    with pytest.raises(ValueError, match="хеш"):
        replace(STAIR, rule_package_sha256="abc")
    with pytest.raises(ValueError, match="QuestionForEngineer"):
        replace(STAIR, assumptions=({"SkillId": "s", "RuleId": "r"},))


def test_accepted_two_flight_stair() -> None:
    result = build_stair_solids(STAIR)
    assert result.complete and not result.is_draft
    assert result.skipped_reasons == () and result.warnings == ()
    aggregate, lower, upper, landing = result.solids
    assert [s.kind for s in result.solids] == [
        "stair",
        "stair_flight",
        "stair_flight",
        "stair_landing",
    ]
    assert aggregate.key == "st1" and aggregate.mesh is None and not aggregate.shell
    assert {s.parent_key for s in (lower, upper, landing)} == {"st1"}
    assert (landing.z_bottom, landing.z_top) == (4300, 4500)
    # Последний подступенок - торец площадки, поэтому верх тела на ступень ниже отметки.
    assert lower.z_top == pytest.approx(4350, abs=0.002)
    assert upper.z_top == pytest.approx(5850, abs=0.002)
    assert all(s.assumption_properties is None for s in result.solids)


@pytest.mark.parametrize(
    ("stair", "reason"),
    [
        (replace(STAIR, accepted=False), "stair_not_accepted"),
        (replace(STAIR, resolution_source="skill_assumption"), "stair_skill_assumption"),
        (
            replace(
                STAIR,
                assumptions=({"SkillId": "s", "RuleId": "r", "QuestionForEngineer": "?"},),
            ),
            "stair_has_assumptions",
        ),
        (
            replace(STAIR, flights=(replace(LOWER, thickness_mm=None), UPPER)),
            "thickness_missing:lower",
        ),
        (
            replace(STAIR, flights=(replace(LOWER, inferred_step_indices=(1,)), UPPER)),
            "inferred_steps:lower",
        ),
        (
            replace(STAIR, flights=(LOWER, replace(UPPER, resolution_source="skill_assumption"))),
            "skill_assumption:upper",
        ),
        (
            replace(STAIR, landings=(replace(LANDING, thickness_mm=None),)),
            "thickness_missing:landing",
        ),
        (
            replace(STAIR, landings=(replace(LANDING, resolution_source="skill_assumption"),)),
            "skill_assumption:landing",
        ),
    ],
)
def test_accepted_mode_rejects_any_assumption(stair: StairAssemblySpec, reason: str) -> None:
    # Толщина черновика барьер не обходит.
    result = build_stair_solids(stair, draft_thickness_mm=150)
    assert result.solids == () and not result.complete and not result.is_draft
    assert result.skipped_reasons == (reason,)


@pytest.mark.parametrize("draft_mode", [False, True])
def test_empty_stair_is_skipped(draft_mode: bool) -> None:
    result = build_stair_solids(replace(STAIR, flights=(), landings=()), draft_mode=draft_mode)
    assert result.solids == () and not result.complete
    assert result.skipped_reasons == ("stair_empty",)


def test_draft_without_thickness_builds_nothing() -> None:
    result = build_stair_solids(DRAFT, draft_mode=True)
    assert result.solids == () and result.is_draft and not result.complete
    assert result.skipped_reasons == (
        "thickness_missing:lower",
        "thickness_missing:upper",
        "thickness_missing:landing",
    )


def test_draft_marks_every_assumed_element() -> None:
    flights = (replace(DRAFT.flights[0], inferred_step_indices=(3, 4)), DRAFT.flights[1])
    stair = replace(DRAFT, flights=flights)
    result = build_stair_solids(stair, draft_mode=True, draft_thickness_mm=150)
    assert result.is_draft and not result.complete
    assert result.skipped_reasons == ()
    assert result.warnings == ("slab_opening_unverified",)
    assert len(result.solids) == 4
    for solid in result.solids:
        assert solid.assumption_properties is not None
        assert set(solid.assumption_properties) == set(ASSUMPTION_KEYS)
    aggregate, lower, *_ = result.solids
    assert aggregate.assumption_properties is not None and lower.assumption_properties is not None
    assert aggregate.assumption_properties["PackageSha256"] == PACKAGE
    assert lower.assumption_properties["RuleId"] == [
        "stair.geometry_unconfirmed.v1",
        "stair.inferred_steps.v1",
        "stair.draft_thickness.v1",
    ]

    written = _export(*result.solids, view_definition=REFERENCE_VIEW, allow_assumptions=True)
    assert written.data.count(b"'Quantor_Assumption'") == 4
    with pytest.raises(ValueError, match="allow_assumptions"):
        _export(*result.solids, view_definition=REFERENCE_VIEW)


def test_draft_keeps_confirmed_parts_unmarked() -> None:
    stair = replace(STAIR, flights=(replace(LOWER, thickness_mm=None), UPPER))
    result = build_stair_solids(stair, draft_mode=True, draft_thickness_mm=150)
    marked = {s.key for s in result.solids if s.assumption_properties is not None}
    assert marked == {"st1", "st1/lower"}
    # Хеш пакета не задан: это видно в свойствах и предупреждениях.
    assert result.warnings == ("rule_package_unspecified",)
    properties = result.solids[0].assumption_properties
    assert properties is not None and properties["PackageSha256"] == PACKAGE_UNSPECIFIED


def test_incomplete_flight_chain_is_not_complete() -> None:
    result = build_stair_solids(replace(STAIR, flights=(LOWER,)))
    assert result.solids and not result.complete
    assert result.warnings == ("flight_levels_mismatch",)


def test_unverified_opening_is_a_warning() -> None:
    result = build_stair_solids(replace(STAIR, slab_opening_verified=False))
    assert result.solids and result.warnings == ("slab_opening_unverified",)


def test_reference_view_records_and_containment() -> None:
    written = _export(*build_stair_solids(STAIR).solids, view_definition=REFERENCE_VIEW)
    assert written.report.written == {"stair": 1, "stair_flight": 2, "stair_landing": 1}
    assert not written.report.skipped and not written.report.unmapped_kinds
    entities = _entities(written.data)
    refs = {
        name: {f"#{number}" for number, body in entities.items() if body.startswith(f"{name}(")}
        for name in ("IFCSTAIR", "IFCSTAIRFLIGHT", "IFCSLAB")
    }
    assert [len(found) for found in refs.values()] == [1, 2, 1]
    assert ".LANDING." in _of(entities, "IFCSLAB")[0]
    meshes = _of(entities, "IFCPOLYGONALFACESET")
    assert len(meshes) == 2 and all(",.T.,(" in mesh for mesh in meshes)

    (stair_ref,) = refs["IFCSTAIR"]
    (contained,) = _of(entities, "IFCRELCONTAINEDINSPATIALSTRUCTURE")
    assert re.findall(r"\((#[#\d,]*)\),#\d+\)$", contained) == [stair_ref]
    (parts,) = [body for body in _of(entities, "IFCRELAGGREGATES") if f",{stair_ref},(" in body]
    children = re.findall(r"\((#[#\d,]*)\)\)$", parts)
    assert set(children[0].split(",")) == refs["IFCSTAIRFLIGHT"] | refs["IFCSLAB"]

    names = {body.split("(", 1)[0] for body in entities.values()}
    # Состав RV 1.2 целиком проверяет тест ниже, если доступны tools и ifcopenshell.
    assert not names & {
        "IFCPOLYLINE",
        "IFCFACETEDBREP",
        "IFCADVANCEDBREP",
        "IFCBOOLEANRESULT",
        "IFCBOOLEANCLIPPINGRESULT",
        "IFCHALFSPACESOLID",
        "IFCBUILDINGELEMENTPROXY",
    }


@pytest.mark.parametrize("draft", [False, True])
def test_reference_view_schema(tmp_path: Path, draft: bool) -> None:
    result = build_stair_solids(
        DRAFT if draft else STAIR, draft_mode=draft, draft_thickness_mm=150 if draft else None
    )
    _checked_reference(tmp_path, *result.solids, allow_assumptions=draft)


def test_repeat_build_keeps_global_ids() -> None:
    first = _export(*build_stair_solids(STAIR).solids, view_definition=REFERENCE_VIEW)
    second = _export(*build_stair_solids(STAIR).solids, view_definition=REFERENCE_VIEW)
    assert first.data == second.data
    ids = _guids(first.data)
    assert len(ids) == len(set(ids))


def _preview() -> CadStairRead:
    return CadStairRead(
        grid="k1",
        floor=2,
        view="1.1",
        top_mm=6000,
        lower_m=[((i * 0.3, 0.0), (i * 0.3, 1.2)) for i in range(10)],
        upper_m=[((2.7 - i * 0.3, 1.4), (2.7 - i * 0.3, 2.6)) for i in range(10)],
        landing_m=[(2.7, 0.0), (2.7, 2.6), (4.0, 2.6), (4.0, 0.0)],
        inferred=[3, 4],
    )


def _from_preview(question: str = "Какая толщина маршей?") -> StairAssemblySpec:
    return stair_from_cad_preview(
        _preview(),
        stair_id="st1",
        building_key="k1",
        storey_key="z3000",
        from_storey_key="z3000",
        to_storey_key="z6000",
        z_bottom_mm=3000,
        question_for_engineer=question,
        rule_package_sha256=PACKAGE,
    )


def test_cad_preview_is_always_an_assumption() -> None:
    stair = _from_preview()
    assert not stair.accepted and not stair.slab_opening_verified
    assert stair.resolution_source == "skill_assumption"
    assert stair.assumptions[0]["QuestionForEngineer"] == "Какая толщина маршей?"
    lower, upper = stair.flights
    assert (lower.start_xy_mm, lower.end_xy_mm) == ((0, 600), (2700, 600))
    assert (upper.start_xy_mm, upper.end_xy_mm) == ((2700, 2000), (0, 2000))
    assert (lower.z_top_mm, upper.z_bottom_mm, stair.landings[0].z_top_mm) == (4500, 4500, 4500)
    assert (lower.riser_count, lower.tread_count, lower.width_mm) == (10, 9, 1200)
    assert lower.inferred_step_indices == (3, 4) and upper.inferred_step_indices == ()
    assert all(part.thickness_mm is None for part in (*stair.flights, *stair.landings))

    assert build_stair_solids(stair).solids == ()
    draft = build_stair_solids(stair, draft_mode=True, draft_thickness_mm=150)
    assert len(draft.solids) == 4 and not draft.complete
    assert all(solid.assumption_properties for solid in draft.solids)

    with pytest.raises(ValueError, match="question_for_engineer"):
        _from_preview(" ")
