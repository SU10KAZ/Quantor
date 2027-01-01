"""Контракты и гейт полноты опор (только синтетика)."""

import math
from dataclasses import FrozenInstanceError, replace
from typing import Any, cast

import pytest

from tools.ifc_structural import (
    DEFAULT_SUPPORT_GAP_TOLERANCE_M,
    LEGAL_DISCLAIMER,
    SCHEMA_VERSION,
    MeshSpec,
    OpeningSpec,
    PlateSpec,
    SolveMetrics,
    StructuralAuditResult,
    SupportAuditEntry,
    SupportAuditReport,
    SupportSpec,
    audit_supports,
    check_linear_range,
    point_to_segment_distance_m,
)
from tools.ifc_structural.contracts import CORE_VERSION, PlateProvenance

RING = ((0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0))
WALL_A = SupportSpec("wall-a", "wall", ((0.0, 0.0), (6.0, 0.0)))
WALL_B = SupportSpec("wall-b", "wall", ((0.0, 4.0), (6.0, 4.0)))
PLATE = PlateSpec(
    plate_id="plate-1",
    outer_polygon_m=RING,
    thickness_m=0.2,
    e_modulus_kpa=3.0e7,
    nu=0.2,
    load_q_kpa=10.0,
    span_l_m=6.0,
    supports=(WALL_A, WALL_B),
)
METRICS = SolveMetrics(
    max_deflection_m=0.015,
    max_abs_mx_knm_m=20.0,
    max_abs_my_knm_m=30.0,
    max_abs_mxy_knm_m=5.0,
    equilibrium_imbalance=1e-9,
    node_count=100,
    element_count=81,
    solve_time_s=0.5,
)
AUDIT_OK = audit_supports((WALL_A, WALL_B), ((1.0, 0.0), (1.0, 4.0)))
RESULT = StructuralAuditResult(
    schema_version=SCHEMA_VERSION,
    plate_id="plate-1",
    status="ok",
    support_audit=AUDIT_OK,
    metrics=METRICS,
)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("thickness_m", math.nan),
        ("thickness_m", -0.2),
        ("thickness_m", 0.0),
        ("e_modulus_kpa", math.inf),
        ("e_modulus_kpa", 0.0),
        ("nu", math.nan),
        ("nu", -0.1),
        ("nu", 0.5),
        ("load_q_kpa", math.inf),
        ("span_l_m", 0.0),
        ("winkler_k_kpa_m", -1.0),
        ("plate_id", " "),
        ("outer_polygon_m", RING[:2]),
        ("outer_polygon_m", ((0.0, 0.0), (1.0, 0.0), (2.0, 0.0))),
        ("outer_polygon_m", ((0.0, 0.0), (1.0, math.nan), (2.0, 5.0))),
        ("supports", (WALL_A, WALL_A)),
    ],
)
def test_plate_rejects_invalid_values(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        replace(PLATE, **cast(Any, {field: value}))


def test_plate_accepts_boundary_values_and_is_frozen() -> None:
    assert replace(PLATE, nu=0.0).nu == 0.0
    with pytest.raises(FrozenInstanceError):
        cast(Any, PLATE).nu = 0.3


def test_provenance_defaults() -> None:
    assert CORE_VERSION == "0.1.0"
    assert PlateProvenance().to_dict() == {
        "revision_id": None,
        "masks_job_id": None,
        "global_id": None,
        "core_version": CORE_VERSION,
    }


@pytest.mark.parametrize(
    "field", ["revision_id", "masks_job_id", "global_id", "core_version"]
)
@pytest.mark.parametrize("value", ["", " \t"])
def test_provenance_rejects_blank_fields(field: str, value: str) -> None:
    with pytest.raises(ValueError, match=field):
        PlateProvenance(**{field: value})


def test_support_opening_and_mesh_validation() -> None:
    with pytest.raises(ValueError):
        SupportSpec("s", "wall", ((0.0, 0.0),))
    with pytest.raises(ValueError):
        SupportSpec("s", "column", ())
    with pytest.raises(ValueError):
        SupportSpec("s", "column", ((math.inf, 0.0),))
    with pytest.raises(ValueError):
        SupportSpec("s", cast(Any, "beam"), ((0.0, 0.0), (1.0, 0.0)))
    with pytest.raises(ValueError):
        OpeningSpec("o", RING[:2])
    with pytest.raises(ValueError):
        MeshSpec(0.0)
    with pytest.raises(ValueError):
        MeshSpec(0.25, refinement_level=0)


def test_point_to_segment_distance() -> None:
    a, b = (0.0, 0.0), (4.0, 0.0)
    assert point_to_segment_distance_m((2.0, 3.0), a, b) == pytest.approx(3.0)
    assert point_to_segment_distance_m((7.0, 4.0), a, b) == pytest.approx(5.0)
    assert point_to_segment_distance_m((3.0, 4.0), a, a) == pytest.approx(5.0)


def test_all_supports_within_tolerance() -> None:
    # Зазор второй стены ровно 80 мм: граница входит в допуск.
    report = audit_supports((WALL_B, WALL_A), ((1.0, 0.0), (2.0, 0.0), (1.0, 3.92)))
    assert report.ok
    assert report.tolerance_m == DEFAULT_SUPPORT_GAP_TOLERANCE_M == 0.08
    assert [entry.support_id for entry in report.entries] == ["wall-a", "wall-b"]
    assert [entry.matched_node_count for entry in report.entries] == [2, 1]
    assert (report.total_supports, report.supported_count) == (2, 2)


def test_lost_wall_stops_audit() -> None:
    report = audit_supports((WALL_A, WALL_B), ((1.0, 0.0), (1.0, 3.88)))
    lost = report.entries[1]
    assert not report.ok
    assert (report.supported_count, report.hold_count) == (1, 1)
    assert lost.status == "hold_gap_exceeded"
    assert lost.nearest_gap_m == pytest.approx(0.12)
    assert "120.0 мм" in lost.reason


def test_explicit_exclusion_does_not_stop_audit() -> None:
    excluded = replace(WALL_B, excluded_reason="ненесущая перегородка")
    report = audit_supports((WALL_A, excluded), ((1.0, 0.0),))
    assert report.ok
    assert report.excluded_count == 1
    assert report.entries[1].status == "excluded_explicit"
    assert report.entries[1].reason == "ненесущая перегородка"


def test_empty_supports_stop_audit() -> None:
    report = audit_supports([], ((1.0, 0.0),))
    assert not report.ok
    assert report.total_supports == report.supported_count == report.hold_count == 0
    with pytest.raises(ValueError, match="подтверждённых опор"):
        replace(report, ok=True)


def test_excluding_all_supports_stops_audit() -> None:
    excluded = tuple(
        replace(wall, excluded_reason="перегородка") for wall in PLATE.supports
    )
    report = audit_supports(excluded, ((1.0, 0.0), (1.0, 4.0)))
    assert not report.ok
    assert report.supported_count == report.hold_count == 0
    assert report.excluded_count == 2
    with pytest.raises(ValueError, match="подтверждённых опор"):
        replace(report, ok=True)


def test_blank_exclusion_reason_is_not_an_exclusion() -> None:
    report = audit_supports((replace(WALL_B, excluded_reason=" "),), ((1.0, 0.0),))
    assert not report.ok


def test_no_nodes_stops_audit() -> None:
    report = audit_supports((WALL_A, WALL_B), ())
    assert not report.ok
    assert report.hold_count == 2
    assert all(entry.nearest_gap_m is None for entry in report.entries)


def test_node_inside_section_supports_column() -> None:
    section = ((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0))
    column = SupportSpec("c", "column", section)
    point = SupportSpec("p", "column", ((4.0, 1.0),))
    report = audit_supports((column, point), ((1.5, 1.5), (4.05, 1.0)))
    assert report.ok
    assert report.entries[0].nearest_gap_m == 0.0


def test_edge_polyline_is_not_closed() -> None:
    corner = ((0.0, 0.0), (6.0, 0.0), (6.0, 4.0))
    node = ((3.0, 2.0),)
    assert not audit_supports((SupportSpec("e", "edge_simple", corner),), node).ok


def test_audit_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        audit_supports((WALL_A,), ((math.nan, 0.0),))
    with pytest.raises(ValueError):
        audit_supports((WALL_A,), ((0.0, 0.0),), tolerance_m=math.inf)
    with pytest.raises(ValueError):
        audit_supports((WALL_A, WALL_A), ((0.0, 0.0),))


def test_report_cannot_hide_lost_support() -> None:
    entry = SupportAuditEntry("w", "wall", "hold_gap_exceeded", 0.12, 0, "зазор")
    with pytest.raises(ValueError, match="потерянные"):
        SupportAuditReport((entry,), 0.08, 1, 0, 0, 1, ok=True)
    with pytest.raises(ValueError, match="счётчики"):
        SupportAuditReport((entry,), 0.08, 1, 1, 0, 0, ok=True)


@pytest.mark.parametrize(
    ("deflection", "thickness", "span", "expected"),
    [
        (0.245, 0.200, 16.0, False),
        (-0.245, 0.200, 100.0, False),
        (0.070, 0.200, 6.0, False),
        (0.015, 0.200, 6.0, True),
        (math.nan, 0.200, 6.0, False),
        (0.015, math.inf, 6.0, False),
        (0.015, 0.200, 0.0, False),
    ],
)
def test_linear_range(
    deflection: float, thickness: float, span: float, expected: bool
) -> None:
    ok, reason = check_linear_range(deflection, thickness, span)
    assert ok is expected
    assert (reason is None) is expected


def test_linear_range_names_the_broken_limit() -> None:
    assert "w > h" in (check_linear_range(0.245, 0.200, 16.0)[1] or "")
    assert "w / L" in (check_linear_range(0.070, 0.200, 6.0)[1] or "")


def test_result_hash_ignores_only_solve_time() -> None:
    digest = RESULT.result_sha256()
    slower = replace(RESULT, metrics=replace(METRICS, solve_time_s=99.0))
    deflected = replace(RESULT, metrics=replace(METRICS, max_deflection_m=0.016))
    assert len(digest) == 64
    assert slower.result_sha256() == digest
    assert deflected.result_sha256() != digest
    assert replace(RESULT, status="error").result_sha256() != digest
    assert replace(RESULT, status="error", metrics=None).result_sha256() != digest


def test_result_is_never_submission_ready() -> None:
    assert RESULT.submission_ready is False
    assert RESULT.disclaimer == LEGAL_DISCLAIMER
    assert "Не является расчётом несущей способности" in LEGAL_DISCLAIMER
    with pytest.raises(ValueError, match="submission_ready"):
        replace(RESULT, submission_ready=cast(Any, True))
    with pytest.raises(ValueError, match="disclaimer"):
        replace(RESULT, disclaimer="")


def test_ok_result_requires_passed_audit_and_metrics() -> None:
    failed = audit_supports((WALL_A,), ())
    with pytest.raises(ValueError, match="аудит опор"):
        replace(RESULT, support_audit=failed)
    with pytest.raises(ValueError, match="показателей"):
        replace(RESULT, metrics=None)
    held = replace(
        RESULT, status="hold_supports_incomplete", support_audit=failed, metrics=None
    )
    assert held.status == "hold_supports_incomplete"


@pytest.mark.parametrize("field", ["max_deflection_m", "max_abs_mx_knm_m"])
def test_metrics_reject_non_finite(field: str) -> None:
    with pytest.raises(ValueError):
        replace(METRICS, **cast(Any, {field: math.nan}))
