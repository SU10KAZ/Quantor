"""Синтетические проверки изгиба, сходимости и барьеров расчёта."""

import json
import sys
from dataclasses import replace
from math import isfinite, pi
from pathlib import Path

import numpy as np
import pytest

from tools.ifc_structural import mitc4_solver
from tools.ifc_structural.contracts import CORE_VERSION, PlateProvenance
from tools.ifc_structural.mesher import (
    QuadMesh,
    build_polygon_plate_mesh,
    build_rect_mesh,
)
from tools.ifc_structural.mitc4_solver import Mitc4Input, Mitc4Output, solve_mitc4
from tools.ifc_structural.runner import main, run_plate_analysis

L = 6.0
H = 0.2
E = 30e6
NU = 0.2
Q = 10.0
D = E * H**3 / (12 * (1 - NU**2))


def _plate(mesh: QuadMesh) -> Mitc4Input:
    return Mitc4Input(mesh, H, E, NU, Q, mesh.node_boundary_tags["outer"])


def _solve(data: Mitc4Input) -> Mitc4Output:
    result = solve_mitc4(data)
    assert len(result.deflections_m) == len(data.mesh.nodes_xy_m)
    assert len(result.element_moments_knm_m) == len(data.mesh.quads)
    assert all(map(isfinite, result.deflections_m))
    assert all(isfinite(v) for item in result.element_moments_knm_m for v in item)
    assert result.equilibrium_imbalance <= 1e-6
    assert result.moment_imbalance <= 1e-6
    assert result.reaction_force_kn == pytest.approx(-result.applied_force_kn, rel=1e-6)
    return result


def _navier() -> tuple[float, float]:
    """Прогиб и Mx в центре. В прогиб входит сдвиг Миндлина."""
    shear = (5 / 6) * E * H / (2 * (1 + NU))
    w = mx = 0.0
    for m in range(1, 102, 2):
        for n in range(1, 102, 2):
            amplitude = 16 * Q * (-1) ** ((m + n) // 2 - 1) / (pi**2 * m * n)
            kx2, ky2 = (m * pi / L) ** 2, (n * pi / L) ** 2
            k2 = kx2 + ky2
            w += amplitude * (1 / (D * k2**2) + 1 / (shear * k2))
            mx += amplitude * (kx2 + NU * ky2) / k2**2
    return w, mx


def test_simply_supported_navier_convergence() -> None:
    expected_w, expected_mx = _navier()
    errors_w, errors_mx = [], []
    for n in (8, 16, 32):
        mesh = build_rect_mesh(L, L, n, n)
        edge = mesh.node_boundary_tags
        # Условия Навье для плиты Миндлина включают нулевой наклон вдоль кромки.
        result = _solve(
            replace(
                _plate(mesh),
                fixed_rx_nodes=edge["bottom"] + edge["top"],
                fixed_ry_nodes=edge["left"] + edge["right"],
            )
        )
        errors_w.append(abs(result.max_deflection_m / expected_w - 1))
        errors_mx.append(abs(result.max_abs_mx / expected_mx - 1))
        assert result.max_abs_my == pytest.approx(result.max_abs_mx)
    for errors in (errors_w, errors_mx):
        assert errors[2] < 0.3 * errors[1] < 0.09 * errors[0]
    assert errors_w[-1] < 0.001
    assert errors_mx[-1] < 0.005
    # С шарниром только по w проверяем также постановку со свободными поворотами.
    simple = _solve(_plate(build_rect_mesh(L, L, 24, 24)))
    assert simple.max_deflection_m == pytest.approx(expected_w, rel=0.03)
    assert simple.max_abs_mx == pytest.approx(expected_mx, rel=0.03)


def test_clamped_square_convergence() -> None:
    values = []
    for n in (8, 16, 32):
        plate = _plate(build_rect_mesh(L, L, n, n))
        edge = plate.fixed_w_nodes
        result = _solve(replace(plate, fixed_rx_nodes=edge, fixed_ry_nodes=edge))
        values.append(result.max_deflection_m)
    assert 0 < values[2] - values[1] < 0.3 * (values[1] - values[0])
    # Табличные коэффициенты Тимошенко для тонкой квадратной плиты.
    assert values[-1] == pytest.approx(0.00126 * Q * L**4 / D, rel=0.03)
    mid = (n // 2) * n
    moments = result.element_moments_knm_m
    center = moments[mid + n // 2][0]
    edge_mx = 1.5 * moments[mid][0] - 0.5 * moments[mid + 1][0]
    assert center == pytest.approx(0.0231 * (1 + NU) / 1.3 * Q * L**2, rel=0.03)
    assert edge_mx == pytest.approx(-0.0513 * Q * L**2, rel=0.03)


def test_two_by_two_spans_point_and_area_supports() -> None:
    axes = (0.2, 6.0, 11.8)
    lines = (0.2, 0.4, 5.8, 6.0, 6.2, 11.6, 11.8)
    mesh = build_rect_mesh(12, 12, 24, 24, extra_x=lines, extra_y=lines)
    points, pads = [], []
    for i, (x, y) in enumerate(mesh.nodes_xy_m):
        if x in axes and y in axes:
            points.append(i)
        if all(min(abs(c - a) for a in axes) <= 0.2 + 1e-12 for c in (x, y)):
            pads.append(i)
    assert len(points) == 9
    assert len(pads) == 81
    point = _solve(replace(_plate(mesh), fixed_w_nodes=points))
    area = _solve(replace(_plate(mesh), fixed_w_nodes=pads))
    assert point.applied_force_kn == pytest.approx(144 * Q)
    assert 0 < area.max_deflection_m < point.max_deflection_m
    assert all(area.deflections_m[i] == 0 for i in pads)
    assert min(m[0] for m in point.element_moments_knm_m) < 0
    assert max(m[0] for m in point.element_moments_knm_m) > 0


def test_central_opening_and_support_lines() -> None:
    mesh = build_rect_mesh(
        L,
        L,
        12,
        12,
        openings_rect=[(2.4, 2.4, 3.6, 3.6)],
        extra_x=[1.1, 4.9],
        extra_y=[1.1, 4.9],
    )
    assert set().union(*mesh.quads) == set(range(len(mesh.nodes_xy_m)))
    assert len(mesh.node_boundary_tags["opening"]) == 16
    for i, (x, y) in enumerate(mesh.nodes_xy_m):
        assert not (2.4 < x < 3.6 and 2.4 < y < 3.6)
        assert (i in mesh.support_node_indices) == (x in (1.1, 4.9) or y in (1.1, 4.9))
    result = _solve(_plate(mesh))
    assert result.applied_force_kn == pytest.approx((L**2 - 1.2**2) * Q)
    assert (
        result.max_deflection_m
        > _solve(_plate(build_rect_mesh(L, L, 12, 12))).max_deflection_m
    )


def test_polygon_with_cutout_and_snap_lines() -> None:
    ring = [(0, 0), (6, 0), (6, 4), (2, 4), (2, 6), (0, 6)]
    hole = [(2.4, 2.4), (2.4, 3.6), (3.6, 3.6), (3.6, 2.4)]
    mesh = build_polygon_plate_mesh(
        ring, 0.5, openings_xy_m=[hole], snap_coords_x=[1.1], snap_coords_y=[2.2]
    )
    assert set().union(*mesh.quads) == set(range(len(mesh.nodes_xy_m)))
    assert mesh.nodes_xy_m.index((1.1, 2.2)) in mesh.support_node_indices
    assert not any(x > 2 and y > 4 for x, y in mesh.nodes_xy_m)
    assert _solve(_plate(mesh)).applied_force_kn == pytest.approx((28 - 1.2**2) * Q)


def test_coincident_opening_edge_and_support() -> None:
    support = [0.1 + 0.2]
    rect = build_rect_mesh(
        L, L, 10, 10, openings_rect=[(0.3, 1.5, 1.5, 3)], extra_x=support
    )
    polygon = build_polygon_plate_mesh(
        [(0, 0), (L, 0), (L, L), (0, L)],
        0.6,
        openings_xy_m=[[(0.3, 1.5), (1.5, 1.5), (1.5, 3), (0.3, 3)]],
        snap_coords_x=support,
    )
    for mesh in (rect, polygon):
        assert mesh.support_node_indices
        assert all(mesh.nodes_xy_m[i][0] == 0.3 for i in mesh.support_node_indices)
        assert all(x != support[0] for x, _ in mesh.nodes_xy_m)
        assert _solve(_plate(mesh)).applied_force_kn == pytest.approx((36 - 1.8) * Q)


def test_skew_quads() -> None:
    regular = _solve(_plate(build_rect_mesh(L, L, 16, 16)))
    mesh = build_rect_mesh(L, L, 16, 16, skew_factor=0.35)
    assert mesh == build_rect_mesh(L, L, 16, 16, skew_factor=0.35)
    assert any(
        mesh.nodes_xy_m[a][0] != mesh.nodes_xy_m[d][0] for a, _, _, d in mesh.quads
    )
    skew = _solve(_plate(mesh))
    assert skew.applied_force_kn == pytest.approx(L**2 * Q)
    assert skew.max_deflection_m == pytest.approx(regular.max_deflection_m, rel=0.03)
    assert skew.max_abs_mx == pytest.approx(regular.max_abs_mx, rel=0.03)


def test_moment_tensor_rotates_with_skew_plate() -> None:
    mesh = build_rect_mesh(L, 4, 12, 8, skew_factor=0.3)
    original = _solve(_plate(mesh))
    c, s = 0.8, 0.6
    rotated = tuple((c * x - s * y, s * x + c * y) for x, y in mesh.nodes_xy_m)
    result = _solve(_plate(replace(mesh, nodes_xy_m=rotated)))
    assert result.deflections_m == pytest.approx(original.deflections_m, abs=1e-12)
    mx, my, mxy = np.asarray(original.element_moments_knm_m).T
    expected = np.column_stack(
        (
            c**2 * mx + s**2 * my - 2 * c * s * mxy,
            s**2 * mx + c**2 * my + 2 * c * s * mxy,
            c * s * (mx - my) + (c**2 - s**2) * mxy,
        )
    )
    np.testing.assert_allclose(result.element_moments_knm_m, expected, atol=1e-10)


def test_free_winkler_plate() -> None:
    k = 20000.0
    plate = _plate(build_rect_mesh(L, 4, 16, 12, skew_factor=0.3))
    result = _solve(replace(plate, fixed_w_nodes=(), winkler_k_kpa_m=k))
    assert result.deflections_m == pytest.approx(
        [Q / k] * len(plate.mesh.nodes_xy_m), abs=1e-14
    )
    assert max(result.max_abs_mx, result.max_abs_my, result.max_abs_mxy) < 1e-10


def test_asymmetric_point_loads_and_springs() -> None:
    plate = _plate(build_rect_mesh(L, 4, 12, 8))
    data = replace(
        plate,
        fixed_rx_nodes=plate.fixed_w_nodes,
        winkler_k_kpa_m=15000,
        point_loads=[(0, 2.0), (24, 15.0), (24, -1.0), (54, -7.0)],
    )
    result = _solve(data)
    assert result.applied_force_kn == pytest.approx(L * 4 * Q + 9)
    assert result.equilibrium_imbalance < 1e-12
    assert result.moment_imbalance < 1e-12


@pytest.mark.parametrize("pure_couple", [False, True])
def test_rejects_unbalanced_solution(
    monkeypatch: pytest.MonkeyPatch, pure_couple: bool
) -> None:
    plate = _plate(build_rect_mesh(L, L, 4, 4))
    if pure_couple:
        plate = replace(plate, load_q_kpa=0, point_loads=[(6, 10), (8, -10)])
    # При отказе линейного решателя ненулевая пара сил имеет нулевую сумму.
    monkeypatch.setattr(
        mitc4_solver, "spsolve", lambda matrix, rhs, use_umfpack: np.zeros_like(rhs)
    )
    with pytest.raises(ValueError, match="равновесие"):
        solve_mitc4(plate)


def test_invalid_input() -> None:
    plate = _plate(build_rect_mesh(L, L, 1, 1))
    with pytest.raises(ValueError, match="параметры"):
        solve_mitc4(replace(plate, load_q_kpa=float("nan")))
    with pytest.raises(ValueError, match="нагрузка"):
        solve_mitc4(replace(plate, point_loads=[(0, float("inf"))]))
    with pytest.raises(ValueError, match="элемент"):
        solve_mitc4(replace(plate, mesh=replace(plate.mesh, quads=((0, 1, 2, 3),))))
    with pytest.raises(ValueError, match="ячеек"):
        build_rect_mesh(L, L, 4, 4, openings_rect=[(0, 0, L, L)])


@pytest.mark.parametrize(("h", "q"), [(0.04, 1.5), (H, -300.0)])
def test_out_of_linear_range_independent_limits(h: float, q: float) -> None:
    plate = replace(_plate(build_rect_mesh(L, L, 12, 12)), thickness_m=h, load_q_kpa=q)
    w = _solve(plate).max_deflection_m
    assert (w > h) != (w / L > 0.01)
    report = run_plate_analysis(plate, span_l_m=L)
    assert report["status"] == "out_of_linear_range"
    assert report["submission_ready"] is False
    assert report == run_plate_analysis(plate, span_l_m=L)


def test_support_gap_stops_before_solver(monkeypatch: pytest.MonkeyPatch) -> None:
    plate = _plate(build_rect_mesh(L, L, 6, 6))
    ok = run_plate_analysis(plate, span_l_m=L, support_gaps_m=[0.08])
    assert ok["status"] == "ok"
    monkeypatch.setattr("tools.ifc_structural.runner.solve_mitc4", pytest.fail)
    report = run_plate_analysis(plate, span_l_m=L, support_gaps_m=[0.08, 0.081])
    assert report["status"] == "hold_supports_incomplete"
    assert report["submission_ready"] is False
    assert report["metrics"] == {}
    audit = report["support_audit"]
    assert isinstance(audit, dict)
    assert audit["tolerance_m"] == 0.08
    assert audit["hold_gap_exceeded"] == [0.081]


def test_plate_analysis_provenance_and_empty_supports() -> None:
    plate = _plate(build_rect_mesh(L, L, 6, 6))
    provenance = PlateProvenance(revision_id="r1", global_id="g1")
    report = run_plate_analysis(plate, span_l_m=L, provenance=provenance)
    assert report["status"] == "ok"
    assert report["core_version"] == CORE_VERSION
    assert json.loads(json.dumps(report))["provenance"] == provenance.to_dict()

    held = run_plate_analysis(plate, span_l_m=L, supports=[], provenance=provenance)
    assert held["status"] == "hold_supports_incomplete"
    assert held["metrics"] == {}
    assert held["issues"]
    assert held["core_version"] == CORE_VERSION
    assert held["provenance"] == provenance.to_dict()


@pytest.mark.parametrize(
    ("gap_m", "status"), [(0.08, "ok"), (0.081, "hold_supports_incomplete")]
)
def test_cli_support_gate_and_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gap_m: float, status: str
) -> None:
    provenance = {"revision_id": "r1", "masks_job_id": "m1", "global_id": "g1"}
    case = {
        "mesh": {"lx_m": L, "ly_m": L, "nx": 6, "ny": 6},
        "boundary": "simple",
        "span_l_m": L,
        "thickness_m": H,
        "e_modulus_kpa": E,
        "nu": NU,
        "load_q_kpa": Q,
        "supports": [
            {
                "support_id": "w1",
                "kind": "wall",
                "segment_or_polygon_m": [[1, gap_m], [5, gap_m]],
            },
            {
                "support_id": "w2",
                "kind": "wall",
                "segment_or_polygon_m": [[1, 3], [5, 3]],
                "excluded_reason": "перегородка",
            },
        ],
        "provenance": provenance,
    }
    source, target = tmp_path / "input.json", tmp_path / "result.json"
    source.write_text(json.dumps(case), encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv", ["runner", "--input", str(source), "--out", str(target)]
    )
    main()
    report = json.loads(target.read_text(encoding="utf-8"))
    assert report["status"] == status
    assert report["core_version"] == CORE_VERSION
    assert report["provenance"] == {**provenance, "core_version": CORE_VERSION}
    audit = report["support_audit"]
    assert audit["support_gate_ok"] is (status == "ok")
    if status == "ok":
        assert audit["support_gate_supported_count"] == 1
        assert audit["support_gate_hold_count"] == 0
    else:
        assert audit["support_gate_hold_count"] == 1
        assert report["metrics"] == {}
        assert "w1" in report["issues"][0]


def test_unsupported_part_is_held() -> None:
    mesh = build_rect_mesh(L, L, 6, 6, openings_rect=[(2, 0, 4, L)])
    left = tuple(i for i, (x, _) in enumerate(mesh.nodes_xy_m) if x <= 2)
    data = replace(_plate(mesh), fixed_w_nodes=left)
    assert run_plate_analysis(data, span_l_m=L)["status"] == "hold_supports_incomplete"
    sprung = replace(data, fixed_w_nodes=(), winkler_k_kpa_m=20000)
    assert run_plate_analysis(sprung, span_l_m=L)["status"] == "ok"


def test_reproducible_result_hash() -> None:
    plate = _plate(build_rect_mesh(L, L, 12, 12))
    report = run_plate_analysis(plate, span_l_m=L)
    assert report["status"] == "ok"
    assert report["core_version"] == CORE_VERSION
    assert "provenance" not in report
    assert report["submission_ready"] is False
    assert report["disclaimer"]
    assert report == run_plate_analysis(plate, span_l_m=L)
    metrics = report["metrics"]
    assert isinstance(metrics, dict)
    assert metrics["node_count"] == 169
    assert metrics["element_count"] == 144
    assert metrics["equilibrium_imbalance"] <= 1e-6
    assert "solve_time_s" not in metrics
    assert len(bytes.fromhex(metrics["result_sha256"])) == 32
    # При противоположной нагрузке модули всех экстремумов те же.
    reverse = run_plate_analysis(replace(plate, load_q_kpa=-Q), span_l_m=L)["metrics"]
    assert isinstance(reverse, dict)
    assert metrics["result_sha256"] != reverse["result_sha256"]


def test_pynite_cross_check() -> None:
    pynite = pytest.importorskip("Pynite")
    mesh = build_rect_mesh(L, L, 24, 24)
    data = _plate(mesh)
    actual = _solve(data)
    model = pynite.FEModel3D()
    model.add_material("M", E, E / (2 * (1 + NU)), NU, 0.0)
    model.add_load_combo("Q", {"P": 1.0})
    for i, (x, y) in enumerate(mesh.nodes_xy_m):
        model.add_node(str(i), x, y, 0.0)
        model.def_support(
            str(i), True, True, i in data.fixed_w_nodes, False, False, True
        )
    for j, cell in enumerate(mesh.quads):
        model.add_quad(str(j), *map(str, cell), H, "M")
        model.add_quad_surface_pressure(str(j), -Q, case="P")
    model.analyze_linear()
    expected_w = max(-node.DZ["Q"] for node in model.nodes.values())
    moments = np.array(
        [
            np.asarray(quad.moment(0, 0, local=True, combo_name="Q")).ravel()
            for quad in model.quads.values()
        ]
    )
    expected = np.abs(moments).max(axis=0)
    assert actual.max_deflection_m == pytest.approx(expected_w, rel=0.02)
    assert actual.max_abs_mx == pytest.approx(expected[0], rel=0.02)
    assert actual.max_abs_my == pytest.approx(expected[1], rel=0.02)
    assert actual.max_abs_mxy == pytest.approx(expected[2], rel=0.02)
