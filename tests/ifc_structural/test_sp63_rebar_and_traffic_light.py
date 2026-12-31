"""Волна 12b. Синтетические сечения, плиты и таблицы усилий."""

import base64
import hashlib
import json
import math
import sys
from collections.abc import Callable
from dataclasses import asdict, replace
from itertools import product
from pathlib import Path

import pytest

from tools.ifc_structural import (
    CONCRETE_GRADES,
    DEFAULT_GAMMA_B,
    LEGAL_DISCLAIMER,
    NOT_CHECKED_SCOPE_NOTE,
    REBAR_LEGAL_DISCLAIMER,
    RULE_REGISTRY_VERSION,
    STEEL_GRADES,
    CellAuditResult,
    ColumnPosition,
    CrackingResult,
    FlexureResult,
    PunchingResult,
    RebarAuditReport,
    WoodArmerMoments,
    alpha_r,
    check_cracking_sp63,
    check_flexure_sp63,
    check_punching_column_sp63,
    check_punching_wall_end_sp63,
    classify_cell,
    get_material_specs,
    wood_armer_combo,
    wood_armer_envelope,
    xi_r,
)
from tools.ifc_structural.contracts import CORE_VERSION
from tools.ifc_structural.runner import main


def test_material_tables_against_structural_materials() -> None:
    materials = pytest.importorskip("structural_materials")
    assert materials.__version__ == "0.3.0"
    for grade, concrete in CONCRETE_GRADES.items():
        ref = materials.Concrete(grade, long_term=False, gamma_b1=0.9)
        for actual, expected in (
            (concrete.rb_mpa, ref.Rb_base),
            (concrete.rbt_mpa, ref.Rbt_base),
            (concrete.eb_mpa, ref.Eb),
            (concrete.rbn_mpa, ref.Rbn),
            (concrete.rbt_ser_mpa, ref.Rbt_ser),
            (concrete.rb_mpa * DEFAULT_GAMMA_B, ref.Rb),
            (concrete.rbt_mpa * DEFAULT_GAMMA_B, ref.Rbt),
        ):
            assert abs(actual - expected) < 0.05, grade
    for grade, steel in STEEL_GRADES.items():
        # В версии 0.3.0 нет отдельного класса A500C.
        bar = materials.Rebar("A500" if grade == "A500C" else grade, long_term=False)
        for actual, expected in (
            (steel.rs_mpa, bar.Rs),
            (steel.rsc_mpa, bar.Rsc),
            (steel.rsn_mpa, bar.Rsn),
            (steel.es_mpa, bar.Es),
        ):
            assert abs(actual - expected) < 0.05, grade


def _flexure(moment: float, provided: float) -> FlexureResult:
    return check_flexure_sp63(moment, 200, 35, 17, 435, xi_r(435, 200000), provided)


def _report(*cells: CellAuditResult) -> RebarAuditReport:
    return RebarAuditReport(
        mode="mode_a_mitc4",
        rules_version=RULE_REGISTRY_VERSION,
        core_version=CORE_VERSION,
        revision_id="r1",
        masks_job_id="j1",
        slab_global_id="s1",
        cells=cells,
    )


def _zero_economic(cell: CellAuditResult) -> None:
    assert cell.economic_excess_kg_m2 == 0.0
    assert cell.economic_excess_tonnes == 0.0


def _all_grey(report: RebarAuditReport, count: int) -> None:
    assert len(report.cells) == count > 0
    assert report.summary()["counts"] == {
        "grey": count,
        "red": 0,
        "yellow": 0,
        "green": 0,
    }
    for cell in report.cells:
        assert cell.status == "grey"
        assert cell.reasons[0] == "NO_DATA"
        assert cell.k_a is None
        assert cell.deficit_kg_m2 == cell.constructive_excess_kg_m2 == 0.0
        assert cell.deficit_tonnes == cell.constructive_excess_tonnes == 0.0
        _zero_economic(cell)


# 5 бетонов × 3 стали × 4 толщины × 5 коэффициентов с каждой стороны границы.
@pytest.mark.parametrize("concrete_grade", tuple(CONCRETE_GRADES))
@pytest.mark.parametrize("steel_grade", tuple(STEEL_GRADES))
@pytest.mark.parametrize("h_mm", [180, 220, 260, 300])
@pytest.mark.parametrize(
    "ratio", [0.1, 0.7, 0.9, 0.99, 0.999, 1.001, 1.05, 1.101, 1.25, 2.0]
)
def test_deficit_and_excess(
    concrete_grade: str, steel_grade: str, h_mm: int, ratio: float
) -> None:
    concrete, steel = get_material_specs(concrete_grade, steel_grade)
    # Обратная задача из равновесия прямоугольного блока сжатия при x = 0,2 h0.
    h0 = h_mm - 35
    x = 0.2 * h0
    compression_n = 0.9 * concrete.rb_mpa * 1000 * x
    required = compression_n / steel.rs_mpa
    moment = compression_n * (h0 - 0.5 * x) / 1e6
    provided = required * ratio
    result = check_flexure_sp63(
        moment,
        h_mm,
        35,
        concrete.rb_mpa,
        steel.rs_mpa,
        xi_r(steel.rs_mpa, steel.es_mpa),
        provided,
    )
    assert result.gamma_b_applied == DEFAULT_GAMMA_B == 0.9
    assert result.xi == pytest.approx(0.2)
    assert result.as_min_mm2_per_m == pytest.approx(h0)
    assert result.as_req_mm2_per_m == pytest.approx(required)
    assert result.as_governing_mm2_per_m == pytest.approx(required)
    assert not result.governed_by_min_rebar
    area = 1.75
    cell = classify_cell("e:x_top", area, result, provided)
    assert cell.k_a == pytest.approx(ratio)
    assert cell.constructive_excess_kg_m2 == 0.0
    delta = abs(required - provided) * 7850 / 1e6
    if ratio < 1.0:
        assert cell.status == "red"
        assert cell.deficit_kg_m2 == pytest.approx(delta)
        assert cell.deficit_tonnes == pytest.approx(delta * area / 1000)
        _zero_economic(cell)
    else:
        assert cell.status == ("yellow" if ratio < 1.1 else "green")
        assert cell.deficit_kg_m2 == cell.deficit_tonnes == 0.0
        assert cell.economic_excess_kg_m2 == pytest.approx(delta)
        assert cell.economic_excess_tonnes == pytest.approx(delta * area / 1000)


@pytest.mark.parametrize(
    ("ratio", "color"),
    [(0.99, "red"), (0.999, "red"), (1.0, "yellow"), (1.001, "yellow"), (1.1, "green")],
)
def test_exact_ka_thresholds(ratio: float, color: str) -> None:
    # При нулевом моменте As_min = 165 мм²/м задана точно.
    amount = 165.0 * ratio
    cell = classify_cell("1", 1, _flexure(0, amount), amount)
    assert cell.k_a == pytest.approx(ratio, abs=1e-15)
    assert cell.status == color


def test_wood_armer_exact_symmetry() -> None:
    values = (-1e3, -45.5, -7, -0.01, 0, 0.01, 7, 45.5, 1e3)
    for mx, my, mxy in product(values, repeat=3):
        direct = wood_armer_combo(mx, my, mxy)
        inverse = wood_armer_combo(-mx, -my, -mxy)
        assert (direct.mx_top, direct.my_top) == (inverse.mx_bot, inverse.my_bot)
        assert (direct.mx_bot, direct.my_bot) == (inverse.mx_top, inverse.my_top)
        assert direct == wood_armer_combo(mx, my, -mxy)


@pytest.mark.parametrize(
    ("combos", "expected"),
    [
        ([(40, 2, 0), (5, 30, 12), (-15, -22, -3)], WoodArmerMoments(18, 25, 40, 42)),
        ([(-50, 3, 1), (8, -40, -2), (0, 0, 14)], WoodArmerMoments(51, 42, 14, 14)),
        ([(10, -15, 2), (-8, 5, -6)], WoodArmerMoments(14, 17, 12, 11)),
    ],
)
def test_envelope_after_wood_armer(
    combos: list[tuple[float, float, float]], expected: WoodArmerMoments
) -> None:
    assert wood_armer_envelope(combos) == expected
    assert wood_armer_envelope(combos[::-1]) == expected
    xs, ys, twists = zip(*combos, strict=True)
    twist = max(map(abs, twists))
    # Даже раздельные экстремумы по знакам создают несуществующее сочетание.
    lower = wood_armer_combo(max(xs), max(ys), twist)
    upper = wood_armer_combo(min(xs), min(ys), twist)
    naive = WoodArmerMoments(upper.mx_top, upper.my_top, lower.mx_bot, lower.my_bot)
    assert expected != naive
    assert naive.mx_bot > expected.mx_bot


@pytest.mark.parametrize(
    ("b1", "force", "moment", "ub", "wbx", "fb", "mbx", "util"),
    [
        (0.25, 110.7, 12.4, 1.245, 0.20093, 212.614875, 34.313678, 0.701),
        (0.20, 147.9, 7.78, 1.095, 0.15543, 186.998625, 26.543416, 0.937),
    ],
)
def test_wall_end_reference(
    b1: float,
    force: float,
    moment: float,
    ub: float,
    wbx: float,
    fb: float,
    mbx: float,
    util: float,
) -> None:
    result = check_punching_wall_end_sp63(
        force,
        moment,
        0,
        b1_m=b1,
        length_m=b1,
        h_m=0.2,
        h0_m=0.2 - 0.035,
        rbt_mpa=1.15,
        gamma_b=0.9,
    )
    assert result.mx_knm == moment / 2
    assert result.ub_m == pytest.approx(ub, abs=1e-9)
    assert result.wbx_m2 == pytest.approx(wbx, abs=1e-5)
    # До округления до сотых кН и кН·м из эталонных таблиц.
    assert result.fb_ult_kn == pytest.approx(fb, abs=0.002)
    assert result.mb_x_ult_knm == pytest.approx(mbx, abs=0.002)
    assert result.util == pytest.approx(util, abs=0.002)


def _column(position: ColumnPosition, distance: float | None = None) -> PunchingResult:
    return check_punching_column_sp63(
        100,
        5,
        2,
        column_x_m=0.3,
        column_y_m=0.4,
        h_m=0.2,
        h0_m=0.165,
        rbt_mpa=1.15,
        position=position,
        opening_dist_m=distance,
        opening_width_m=0.3 if distance is not None else None,
        opening_angle_deg=35,
    )


@pytest.mark.parametrize(
    ("position", "perimeter"), [("interior", 2.06), ("edge", 1.33), ("corner", 0.865)]
)
def test_column_opening_recomputes_both_axes(
    position: ColumnPosition, perimeter: float
) -> None:
    full = _column(position)
    assert full.ub_m == pytest.approx(perimeter)
    assert _column(position, 1.2) == full
    assert not full.opening_reduction_applied
    cut = _column(position, 0.3)
    assert cut.opening_reduction_applied
    assert cut.ub_m < cut.unreduced_ub_m == full.ub_m
    assert cut.ix_m3 < full.ix_m3
    assert cut.iy_m3 < full.iy_m3
    assert cut.wbx_m2 < cut.unreduced_wbx_m2 == full.wbx_m2
    assert cut.wby_m2 < cut.unreduced_wby_m2 == full.wby_m2
    assert (
        cut.eccentricity_x_m > cut.unreduced_eccentricity_x_m == full.eccentricity_x_m
    )
    assert (
        cut.eccentricity_y_m > cut.unreduced_eccentricity_y_m == full.eccentricity_y_m
    )
    assert cut.fb_ult_kn < full.fb_ult_kn
    assert cut.mb_x_ult_knm < full.mb_x_ult_knm
    assert cut.mb_y_ult_knm < full.mb_y_ult_knm
    assert cut.util > full.util


def _cracking(limit_mm: float = 0.3) -> CrackingResult:
    return check_cracking_sp63(
        ml_knm=22.8,
        n_kn=9.81,
        nl_kn=9.32,
        width_m=1.0,
        h_m=0.2,
        h0_m=0.2 - 0.035,
        as_mm2=0.00079 * 1e6,
        as_prime_mm2=0.00079 * 1e6,
        a_prime_m=0.035,
        ds_m=0.01,
        eb_mpa=32500,
        rbn_mpa=22,
        rbt_ser_mpa=1.75,
        eps_b1_red=0.0015,
        es_mpa=200000,
        limit_mm=limit_mm,
    )


def test_cracking_reference_two_layers() -> None:
    result = _cracking()
    # Полный M = 24 кН·м превышает Mcrc. Для acrc1 берутся только Ml и Nl.
    assert result.mcrc_knm < 24
    assert result.mcrc_knm == pytest.approx(15.76, abs=0.05)
    assert result.xm_m == pytest.approx(0.046, abs=0.002)
    assert result.ls_m == pytest.approx(0.4)
    assert result.psi_s == pytest.approx(0.445, abs=0.005)
    assert result.acrc1_mm == pytest.approx(0.1265, abs=0.005)
    # Эталон воспроизводится с phi_3 = 1,0. При 1,2 допуск нарушен.
    base = 1.4 * 0.5 * result.psi_s * result.sigma_s_kpa / 200000 * result.ls_m
    assert result.acrc1_mm == pytest.approx(base)
    assert abs(1.2 * base - 0.1265) > 0.005
    assert not result.exceeds_limit
    assert result.incomplete_check_note.strip()
    assert "acrc2" in result.incomplete_check_note


def test_single_layer_and_uncracked_section() -> None:
    inputs = {
        "h_m": 0.2,
        "h0_m": 0.165,
        "as_mm2": 790,
        "ds_m": 0.01,
        "eb_mpa": 32500,
        "es_mpa": 200000,
        "rbn_mpa": 22,
        "rbt_ser_mpa": 1.75,
        "n_kn": 9.32,
    }
    result = check_cracking_sp63(22.8, **inputs)
    assert result.mcrc_knm == pytest.approx(15.55031)
    assert result.acrc1_mm == pytest.approx(0.127682, abs=1e-6)
    assert check_cracking_sp63(10, **inputs).acrc1_mm == 0
    with pytest.raises(ValueError, match="a_prime_m"):
        check_cracking_sp63(22.8, as_prime_mm2=790, **inputs)


def test_no_economic_excess_when_governed_or_red() -> None:
    flex = _flexure(30, 800)
    normal = classify_cell("normal", 2, flex, 800)
    assert normal.status == "green"
    assert normal.economic_excess_tonnes > 0
    anchor = classify_cell("anchor", 2, flex, 800, governed_by_anchorage=True)
    minimum = _flexure(0, 800)
    assert minimum.governed_by_min_rebar
    by_min = classify_cell("min", 2, minimum, 800)
    for cell in (anchor, by_min):
        assert cell.constructive_excess_tonnes > 0.0
        _zero_economic(cell)
    cracking = _cracking(limit_mm=0.1)
    punching = _column("corner", 0.3)
    assert cracking.exceeds_limit
    assert punching.util > 1
    for cell in (
        classify_cell("crack", 2, flex, 800, cracking=cracking),
        classify_cell("punch", 2, flex, 800, punching=punching),
        classify_cell("deficit", 2, flex, 8),
    ):
        assert cell.status == "red"
        _zero_economic(cell)


def test_compression_failure_has_undefined_deficit() -> None:
    flex = _flexure(160, 5000)
    assert flex.alpha_m > flex.alpha_r == alpha_r(flex.xi_r)
    assert flex.xi is not None and flex.xi > flex.xi_r
    assert flex.brittle_failure_risk and flex.over_reinforced_section
    beyond_root = _flexure(230, 5000)
    assert beyond_root.xi is None and beyond_root.alpha_m > 0.5
    cells = [
        classify_cell(str(i), 2.0, result, 5000)
        for i, result in enumerate((flex, beyond_root))
    ]
    for cell in cells:
        assert cell.status == "red"
        assert cell.k_a is cell.as_req_mm2_per_m is cell.as_governing_mm2_per_m is None
        _zero_economic(cell)
    known = classify_cell("known", 2.0, _flexure(30, 200), 200)
    summary = _report(*cells, known).summary()
    assert summary["undefined_deficit_cells"] == 2
    assert summary["deficit_tonnes"] == known.deficit_tonnes > 0


def test_missing_and_nonfinite_inputs_override_green() -> None:
    flex = _flexure(30, 800)
    cells = [
        classify_cell("no-flex", 1, None, 800),
        classify_cell("no-bars", 1, flex, None),
        classify_cell("no-ka", 1, replace(flex, k_a=None), 800),
        classify_cell("no-as", 1, replace(flex, as_governing_mm2_per_m=None), 800),
        classify_cell("nan", 1, flex, math.nan),
        classify_cell(
            "inf", 1, flex, 800, punching=replace(_column("edge"), util=math.inf)
        ),
        classify_cell(
            "crack", 1, flex, 800, cracking=replace(_cracking(), acrc1_mm=math.nan)
        ),
        classify_cell("absent", 1, flex, 800, missing_reason="Нет усилий"),
    ]
    _all_grey(_report(*cells), len(cells))


def test_submission_and_disclaimers_are_immutable() -> None:
    assert LEGAL_DISCLAIMER.startswith("Предварительный скрининг")
    assert _report().legal_disclaimer == REBAR_LEGAL_DISCLAIMER
    for field, value in (
        ("submission_ready", True),
        ("legal_disclaimer", ""),
        ("not_checked_scope_note", ""),
    ):
        fields = asdict(_report())
        fields[field] = value
        with pytest.raises(ValueError, match=field):
            RebarAuditReport(**fields)


_PROVENANCE = {"revision_id": "r1", "masks_job_id": "j1", "slab_global_id": "s1"}
_SLAB = {"h_mm": 200, "a_mm": 35, "concrete_grade": "B30", "steel_grade": "A500C"}
_BARS = {"x_top": 800, "y_top": 800, "x_bot": 800, "y_bot": 800}
_CSV = (
    "element_id,x,y,area_m2,mx,my,mxy,load_combination\n"
    "КЭ1,0,0,2.5,40,2,0,РСУ1\n"
    "КЭ1,0,0,2.5,5,30,12,РСУ2\n"
    "КЭ1,0,0,2.5,-15,-22,-3,РСУ3\n"
)
_Cli = Callable[[dict[str, object]], RebarAuditReport]


def _mode_a(**changes: object) -> dict[str, object]:
    return {
        "mode": "mode_a_mitc4",
        "provenance": _PROVENANCE,
        "slab": _SLAB,
        "provided_rebar": _BARS,
        "plate": {
            "mesh": {"lx_m": 6, "ly_m": 6, "nx": 5, "ny": 5},
            "span_l_m": 6,
            "boundary": "simple",
            "thickness_m": 0.2,
            "e_modulus_kpa": 30000000,
            "nu": 0.2,
            "load_q_kpa": 10,
            "supports": [
                {
                    "support_id": "w",
                    "kind": "wall",
                    "segment_or_polygon_m": [[0, 0], [6, 0]],
                }
            ],
            **changes,
        },
    }


def _mode_b() -> dict[str, object]:
    return {
        "mode": "mode_b_import",
        "provenance": _PROVENANCE,
        "slab": _SLAB,
        "provided_rebar": _BARS,
        "metadata": {
            "software": "LIRA-SAPR",
            "software_version": "2025.1",
            "moment_unit": "kNm/m",
            "coord_unit": "m",
            "sign_convention": "Растяжение снизу положительно",
            "local_axes": "X вправо, Y вверх",
            "load_combination": "РСУ1",
            "includes_gamma_f": True,
        },
        "file_format": "csv",
        "table_text": _CSV,
    }


@pytest.fixture
def run_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Cli:
    source = tmp_path / "audit.json"
    target = tmp_path / "result.json"
    monkeypatch.setattr(
        sys, "argv", ["runner", "--audit-input", str(source), "--output", str(target)]
    )

    def execute(case: dict[str, object]) -> RebarAuditReport:
        source.write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
        main()
        raw = target.read_text(encoding="utf-8")
        assert REBAR_LEGAL_DISCLAIMER in raw
        payload = json.loads(raw)
        assert payload["submission_ready"] is False
        assert payload["not_checked_scope_note"] == NOT_CHECKED_SCOPE_NOTE
        assert payload["core_version"] == CORE_VERSION
        assert payload["rules_version"] == RULE_REGISTRY_VERSION
        assert payload["mode"] == case["mode"]
        assert _PROVENANCE.items() <= payload.items()
        # Проверяем полный контракт JSON, включая повторное вычисление сводки.
        fields = payload.copy()
        fields.pop("summary")
        fields["cells"] = tuple(
            CellAuditResult(**{**cell, "reasons": tuple(cell["reasons"])})
            for cell in fields["cells"]
        )
        report = RebarAuditReport(**fields)
        assert report.to_dict() == payload
        return report

    return execute


def test_cli_mode_a_signed_local_moments(run_cli: _Cli) -> None:
    report = run_cli(_mode_a())
    assert report.source_sha256 is None
    assert len(report.cells) == 5 * 5 * 4
    assert all(cell.status == "green" for cell in report.cells)
    assert sum(c.area_m2 for c in report.cells) == pytest.approx(4 * 36)
    by_id = {cell.cell_id: cell for cell in report.cells}
    center = by_id["12:x_bot"].as_req_mm2_per_m
    assert center is not None and center > 165
    assert by_id["12:y_bot"].as_req_mm2_per_m == pytest.approx(center)
    assert by_id["12:x_top"].as_req_mm2_per_m == 0
    assert by_id["0:x_bot"].as_req_mm2_per_m != pytest.approx(center)
    reverse = run_cli(_mode_a(load_q_kpa=-10))
    top = next(c for c in reverse.cells if c.cell_id == "12:x_top")
    assert top.as_req_mm2_per_m == pytest.approx(center)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"supports": []}, "HOLD"),
        ({"support_gaps_m": [0.081]}, "HOLD"),
        (
            {
                "supports": [
                    {
                        "support_id": "lost",
                        "kind": "column",
                        "segment_or_polygon_m": [[3, 3]],
                    }
                ]
            },
            "HOLD",
        ),
        ({"load_q_kpa": 400}, "OUT_OF_LINEAR_RANGE"),
        ({"load_q_kpa": 2000}, "OUT_OF_LINEAR_RANGE"),
    ],
)
def test_cli_mode_a_stop(
    run_cli: _Cli,
    changes: dict[str, object],
    reason: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tools.ifc_structural.runner.wood_armer_combo", pytest.fail)
    if reason == "HOLD":
        monkeypatch.setattr("tools.ifc_structural.runner.solve_mitc4", pytest.fail)
    report = run_cli(_mode_a(**changes))
    _all_grey(report, 5 * 5 * 4)
    assert all(reason in cell.reasons for cell in report.cells)
    assert all(cell.as_req_mm2_per_m is None for cell in report.cells)


def test_cli_lira_csv_envelope_and_hash(
    run_cli: _Cli, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tools.ifc_structural.runner.solve_mitc4", pytest.fail)
    case = _mode_b()
    case["provided_rebar"] = {"КЭ1": {**_BARS, "x_bot": 600}}
    report = run_cli(case)
    assert capsys.readouterr().out == ""
    assert report.software == "LIRA-SAPR" and report.software_version == "2025.1"
    assert report.source_sha256 == hashlib.sha256(_CSV.encode()).hexdigest()
    cells = {cell.cell_id: cell for cell in report.cells}
    assert len(cells) == 4
    for key, moment in (("x_top", 18), ("y_top", 25), ("x_bot", 40), ("y_bot", 42)):
        cell = cells[f"КЭ1:{key}"]
        assert cell.area_m2 == 2.5
        assert cell.as_req_mm2_per_m == _flexure(moment, 800).as_req_mm2_per_m
    # При ошибочной огибающей до Вуда — Армера Mx = 52 и низ был бы красным.
    assert cells["КЭ1:x_bot"].status == "yellow"
    assert report.summary()["counts"] == {"green": 3, "yellow": 1, "grey": 0, "red": 0}


@pytest.mark.parametrize("file_format", ["csv", "json"])
@pytest.mark.parametrize("key", ["table_text", "table_base64", "table_path"])
def test_cli_table_sources(
    run_cli: _Cli, tmp_path: Path, key: str, file_format: str
) -> None:
    case = _mode_b()
    case.pop("table_text")
    case["file_format"] = file_format
    text = (
        _CSV
        if file_format == "csv"
        else json.dumps(
            [
                {
                    "element_id": "КЭ1",
                    "x": 0,
                    "y": 0,
                    "area_m2": 2.5,
                    "mx": 40,
                    "my": 2,
                    "mxy": 0,
                }
            ]
        )
    )
    if key == "table_path":
        folder = tmp_path / "forces"
        folder.mkdir()
        relative = f"forces/table.{file_format}"
        (tmp_path / relative).write_bytes(text.encode())
        case[key] = relative
    elif key == "table_base64":
        case[key] = base64.b64encode(text.encode()).decode("ascii")
    else:
        case[key] = text
    report = run_cli(case)
    assert len(report.cells) == 4
    assert report.source_sha256 == hashlib.sha256(text.encode()).hexdigest()


@pytest.mark.parametrize("kind", ["parent", "windows", "absolute", "symlink"])
def test_cli_rejects_unsafe_table_path(
    run_cli: _Cli,
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    kind: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    outside = tmp_path_factory.mktemp("outside") / "forces.csv"
    outside.write_text(_CSV, encoding="utf-8")
    (tmp_path / "link").symlink_to(outside)
    case = _mode_b()
    case.pop("table_text")
    case["table_path"] = {
        "parent": f"../{outside.parent.name}/forces.csv",
        "windows": r"..\outside\forces.csv",
        "absolute": str(outside),
        "symlink": "link",
    }[kind]
    with pytest.raises(SystemExit) as exc:
        run_cli(case)
    assert exc.value.code == 2
    assert "table_path" in capsys.readouterr().err
    assert not (tmp_path / "result.json").exists()


@pytest.mark.parametrize(
    ("mx", "my", "red_key"),
    [(40, 0, "x_bot"), (-40, 0, "x_top"), (0, 40, "y_bot"), (0, -40, "y_top")],
)
def test_cli_face_and_axis_follow_signed_moments(
    run_cli: _Cli, mx: int, my: int, red_key: str
) -> None:
    case = _mode_b()
    case["provided_rebar"] = dict.fromkeys(_BARS, 300)
    case["table_text"] = _CSV.splitlines()[0] + f"\ne,1,1,1,{mx},{my},0,РСУ1\n"
    report = run_cli(case)
    assert [cell.cell_id for cell in report.cells if cell.status == "red"] == [
        f"e:{red_key}"
    ]
    assert all(
        c.deficit_kg_m2 > 0 if c.status == "red" else c.status == "green"
        for c in report.cells
    )


def test_cli_wrong_units_rebar(run_cli: _Cli) -> None:
    case = _mode_b()
    assert all(c.status == "green" for c in run_cli(case).cells)
    case["provided_rebar"] = {key: mm2 / 100 for key, mm2 in _BARS.items()}
    report = run_cli(case)
    assert all(c.status == "red" and c.deficit_tonnes > 0 for c in report.cells)
    assert report.summary()["economic_excess_tonnes"] == 0.0


@pytest.mark.parametrize("missing", ["provided_rebar", "slab", *_SLAB, *_BARS])
def test_cli_incomplete_section(run_cli: _Cli, missing: str) -> None:
    for case, count in [(_mode_a(), 100), (_mode_b(), 4)]:
        if missing in _SLAB:
            case["slab"] = {k: v for k, v in _SLAB.items() if k != missing}
        elif missing in _BARS:
            case["provided_rebar"] = {k: v for k, v in _BARS.items() if k != missing}
        else:
            case.pop(missing)
        _all_grey(run_cli(case), count)


@pytest.mark.parametrize(
    "missing",
    ["span_l_m", "thickness_m", "e_modulus_kpa", "nu", "load_q_kpa", "supports"],
)
def test_cli_mode_a_missing_plate_input(
    run_cli: _Cli, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    case = _mode_a()
    plate = case["plate"]
    assert isinstance(plate, dict)
    plate.pop(missing)
    monkeypatch.setattr("tools.ifc_structural.runner.solve_mitc4", pytest.fail)
    _all_grey(run_cli(case), 100)


def test_cli_partial_rebar_map_cannot_produce_green(run_cli: _Cli) -> None:
    case = _mode_b()
    case["table_text"] = _CSV + "КЭ2,1,0,1,20,5,0,РСУ1\n"
    case["provided_rebar"] = {"КЭ1": _BARS}
    _all_grey(run_cli(case), 8)


@pytest.mark.parametrize(
    "error",
    [
        "provenance",
        "metadata",
        "double_gamma",
        "ambiguous",
        "base64",
        "geometry",
        "nan",
    ],
)
def test_cli_rejects_invalid_import(run_cli: _Cli, error: str, tmp_path: Path) -> None:
    case = _mode_b()
    if error in ("provenance", "metadata"):
        case.pop(error)
    elif error == "double_gamma":
        case["apply_gamma_f"] = 1.2
    elif error == "ambiguous":
        case["table_base64"] = base64.b64encode(_CSV.encode()).decode()
    elif error == "base64":
        case.pop("table_text")
        case["table_base64"] = "!" + base64.b64encode(_CSV.encode()).decode()
    elif error == "geometry":
        case["table_text"] = _CSV.replace("2.5,5,", "3.5,5,")
    else:
        case["table_text"] = _CSV.replace("40,2,", "NaN,2,")
    with pytest.raises(SystemExit) as exc:
        run_cli(case)
    assert exc.value.code == 2
    assert not (tmp_path / "result.json").exists()


def test_cli_stdout_and_mutual_exclusion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(_mode_b()), encoding="utf-8")
    args = ["runner", "--audit-input", str(path)]
    monkeypatch.setattr(sys, "argv", args)
    main()
    assert json.loads(capsys.readouterr().out)["mode"] == "mode_b_import"
    monkeypatch.setattr(sys, "argv", [*args, "--input", str(path)])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
