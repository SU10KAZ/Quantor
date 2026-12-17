"""Независимые синтетические планы, в том числе повтор одного вида."""

import hashlib
import json
from pathlib import Path

import pytest

from app.cad_worker.site_benchmark import Case, Comparison, benchmark, compare
from app.cad_worker.site_benchmark_score import Expected, Observed, Snapshot, Truth, ratio, score


def _truth(pdf: str = "a" * 64) -> Truth:
    outer = [(0.0, 0.0), (5.0, 0.0), (5.0, 3.0), (0.0, 3.0)]
    hole = [(1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)]
    support = [(3.0, 1.0), (4.0, 1.0), (4.0, 2.0), (3.0, 2.0)]
    return Truth(
        project=pdf[0],
        blind=pdf[0] == "b",
        pdf=pdf,
        discipline="KR",
        scales_mm_per_pt={"1.1.A": 35},
        levels=[
            Expected(
                grid="A",
                floor=floor,
                view="1.1",
                top_mm=floor * 3000,
                thickness_mm=200,
                slabs_m=[[outer, hole]],
                vertical_view="1.1",
                verticals_m=[[support]],
                link=(1, 2800) if not floor else None,
                link_checked=True,
                sources=[f"section:{floor}"],
                volume_m3=2.8,
            )
            for floor in range(2)
        ],
    )


def _run(truth: Truth, minutes: float = 6) -> Snapshot:
    return Snapshot(
        pdf=truth.pdf,
        inputs="c" * 64,
        scales_mm_per_pt={"1.1.A": 35},
        manual_minutes=minutes,
        elapsed_minutes=minutes + 1,
        levels=[
            Observed.model_validate(
                {
                    **row.model_dump(exclude={"volume_m3", "link_checked"}),
                    "accepted": True,
                    "residual_mm": 5,
                }
            )
            for row in truth.levels
        ],
    )


def test_truth_link_cannot_skip_a_floor() -> None:
    truth = _truth()
    truth.levels[1].floor = 2
    truth.levels[0].link = (2, 2800)
    with pytest.raises(ValueError, match="Недостоверная связь"):
        Truth.model_validate(truth.model_dump())


@pytest.mark.parametrize("defect", ["view", "compensated_z", "reverse"])
def test_same_bottom_does_not_prove_a_link(defect: str) -> None:
    truth = _truth()
    run = _run(truth)
    low, high = run.levels
    if defect == "view":
        high.view = "2.1"
    elif defect == "compensated_z":
        high.top_mm += 100
        high.thickness_mm = 300
    else:
        low.top_mm = 2900
    result = score(truth, run)
    metrics = result["metrics"]
    assert isinstance(metrics, dict)
    assert metrics["links"] == {"matched": 0, "missed": 1, "extra": 1, "unknown": 0}
    assert result["false_accepts"] == (1 if defect == "reverse" else 2)


def test_geometry_not_area_or_iteration_order() -> None:
    truth = _truth()
    run = _run(truth)
    run.levels.reverse()
    row = run.levels[1]
    assert row.slabs_m and row.verticals_m
    ring = row.slabs_m[0][0]
    ring.reverse()
    ring.append(ring[0])
    assert score(truth, run)["minutes_per_accepted"] == 3
    row.slabs_m[0][1] = row.verticals_m[0][0]
    row.verticals_m = []
    row.link = (1, 2700)
    result = score(truth, run, 0.5)
    assert result["false_accepts"] == 1
    assert result["minutes_per_accepted"] is None
    assert result["residuals"] == [
        {
            "key": ("A", 0),
            "errors": ["holes", "verticals", "links"],
            "unknown": [],
            "net_delta_m2": 0,
        }
    ]
    assert result["proven_volume_m3"] == ratio(2.8, 5.6)


def test_scale_refusal_and_bad_alignment_do_not_improve_minutes() -> None:
    truth = _truth()
    run = _run(truth)
    truth.scales_mm_per_pt = {"1.1.A": 35, "1.2.A": None, "2.sheet": 70}
    run.scales_mm_per_pt = {"1.1.A": 35.1, "1.2.A": 35, "3.sheet": 35}
    report = score(truth, run)
    scale = report["scales"]
    assert isinstance(scale, dict) and scale["false_confirmations"] == ["1.2.A"]
    assert scale["coverage"] == ratio(1, 2) and scale["unlabelled"] == ["3.sheet"]
    assert report["minutes_per_accepted"] is None
    run.levels[0].residual_mm = 26
    assert score(truth, run)["false_accepts"] == 1


def test_missing_controls_cannot_win_by_abstaining() -> None:
    truth = _truth()
    run = _run(truth)
    run.scales_mm_per_pt.clear()
    assert score(truth, run)["minutes_per_accepted"] is None
    truth.scales_mm_per_pt.clear()
    assert score(truth, run)["status"] == "BLOCKED"
    run.levels[0].residual_mm = None
    assert score(truth, run)["unchecked_levels"] == 1


def test_rounding_edges_cannot_hide_error_in_net_area() -> None:
    truth = _truth()
    truth.levels[0].slabs_m = [[[(0, 0), (3, 0), (3, 0.02), (0, 0.02)]]]
    run = _run(truth)
    run.levels[0].slabs_m = [[[(0, 0), (3, 0), (3, 0.0204), (0, 0.0204)]]]
    result = score(truth, run)
    assert result["residual_counts"] == {"net_area": 1}
    assert result["false_accepts"] == 1 and result["minutes_per_accepted"] is None


def test_refusals_wrong_grid_duplicate_and_missing_source() -> None:
    truth = _truth()
    run = _run(truth)
    run.levels[0].grid = "B"
    run.levels[1].sources = ["other"]
    result = score(truth, run)
    assert result["wrong_grid"] == result["silent_misses"] == result["extra"] == 1
    assert result["unconfirmed_heights"] == 1
    assert result["false_accepts"] == 2
    run.levels = []
    run.no_model = [("A", 0)]
    result = score(truth, run)
    assert result["project_no_model"]
    assert result["no_model"] == ratio(1, 2)
    assert result["silent_misses"] == 1
    run = _run(truth)
    run.levels.append(run.levels[1])
    # Обе копии цели и принятый нижний этаж с неоднозначной связью.
    duplicate = score(truth, run)
    assert duplicate["false_accepts"] == 3
    assert duplicate["residual_counts"] == {
        "duplicate": 1,
        "links": 1,
        "contours": 1,
        "holes": 1,
        "verticals": 1,
    }


def test_unknown_is_not_a_clean_negative() -> None:
    truth = _truth()
    run = _run(truth)
    truth.levels[1].verticals_m = None
    truth.levels[1].volume_m3 = None
    result = score(truth, run)
    assert result["status"] == "BLOCKED"
    assert result["proven_volume_m3"] is None
    assert result["minutes_per_accepted"] is None
    assert result["unchecked_levels"] == 1
    assert score(None, run)["status"] == "BLOCKED"


def _case(root: Path, pdf: str) -> Case:
    root.mkdir()
    masks = json.dumps(
        {"generator_version": "test", "source": {"pdf_sha256": pdf, "pages": []}}
    ).encode()
    case = Case(pdf=pdf, masks=hashlib.sha256(masks).hexdigest())
    (root / "case.json").write_text(case.model_dump_json())
    (root / "masks.json").write_bytes(masks)
    return case


def test_same_set_and_worst_project(tmp_path: Path) -> None:
    plan = Comparison(
        versions={"baseline": "v1", "candidate": "v2", "supplier-a": "v3"}, phase="final"
    )
    roots = [tmp_path / "a", tmp_path / "b"]
    for root in roots:
        case = _case(root, root.name * 64)
        truth = _truth(case.pdf)
        (root / "truth.json").write_text(truth.model_dump_json())
        run = _run(truth, 12 if truth.blind else 4)
        run.inputs = case.fingerprint()
        for name in plan.versions:
            (root / name).mkdir()
            (root / name / "final.json").write_text(run.model_dump_json())
    report = json.loads(json.dumps(compare(roots, plan)))
    assert report["status"] == "MEASURED"
    for name in plan.versions:
        summary = report["summary"][f"KR/{name}"]
        assert summary["worst_project"] == "b"
        assert summary["worst_minutes"] == 6
        assert summary["median_minutes"] == 4
        assert summary["scale_accuracy"]["worst"] == 1
        assert summary["elapsed_minutes"] == {"median": 9, "worst": 13, "worst_project": "b"}
    for root, minutes in zip(roots, (1, 3.6), strict=True):
        run = _run(_truth(root.name * 64), minutes)
        run.inputs = Case.model_validate_json((root / "case.json").read_bytes()).fingerprint()
        (root / "candidate" / "final.json").write_text(run.model_dump_json())
    savings = json.loads(json.dumps(compare(roots, plan)))["summary"]["KR/candidate"][
        "manual_savings"
    ]
    assert savings["median"] == pytest.approx(0.725)
    assert savings["worst_project"] == "b" and savings["all_at_least_70_percent"]
    run.levels.clear()
    (roots[1] / "candidate" / "final.json").write_text(run.model_dump_json())
    savings = json.loads(json.dumps(compare(roots, plan)))["summary"]["KR/candidate"][
        "manual_savings"
    ]
    assert savings["unavailable"] == ["b"] and savings["median"] is None
    path = roots[1] / "candidate" / "final.json"
    path.unlink()
    blocked = compare(roots, plan)
    assert blocked["status"] == "BLOCKED" and not blocked["summary"]
    path.write_text(_run(_truth("b" * 64)).model_dump_json())
    with pytest.raises(ValueError, match="входы"):
        compare(roots, plan)


def test_benchmark_without_truth_exports_raw_but_not_acceptance(tmp_path: Path) -> None:
    root = tmp_path / "case"
    case = _case(root, "d" * 64)
    report = benchmark(root, tmp_path / "out")
    assert report["acceptance"] == {"status": "BLOCKED", "reason": "missing_truth"}
    raw = Snapshot.model_validate_json((tmp_path / "out" / "raw.json").read_bytes())
    assert raw.inputs == case.fingerprint() and raw.elapsed_minutes is None


def test_budget_does_not_hide_unaccepted_project(tmp_path: Path) -> None:
    root = tmp_path / "case"
    case = _case(root, "d" * 64)
    truth = _truth(case.pdf)
    plan = Comparison(
        versions={"baseline": "v1", "candidate": "v2"}, phase="budget", budget_minutes=6
    )
    assert compare([root], plan)["status"] == "BLOCKED"
    (root / "truth.json").write_text(truth.model_dump_json())
    for name in plan.versions:
        run = _run(truth)
        run.inputs = case.fingerprint()
        if name == "candidate":
            run.levels.clear()
        (root / name).mkdir()
        (root / name / "budget.json").write_text(run.model_dump_json())
    report = json.loads(json.dumps(compare([root], plan)))
    summary = report["summary"]["KR/candidate"]
    assert summary["failed_projects"] == ["d"] and summary["median_minutes"] is None
    assert summary["no_model_projects"] == ratio(1, 1)
    plan.budget_minutes = 5
    with pytest.raises(ValueError, match="бюджет"):
        compare([root], plan)
