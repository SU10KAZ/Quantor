from pathlib import Path

import pytest

from benchmark_outline.artifacts import find_artifact, load_scale
from benchmark_outline.chain import (
    Job,
    build_chain,
    parse_jobs,
    pick_final_walls,
    select_root,
    summarize_chain,
)
from benchmark_outline.jsonx import Json, load_json, obj

from .bench_support import FIXTURES, make_artifacts, put_artifact


def _jobs() -> list[Job]:
    return parse_jobs(load_json(FIXTURES / "jobs.json"))


def test_root_selection() -> None:
    jobs = _jobs()
    assert select_root(jobs).id == "b-root"  # по умолчанию — последний корень
    assert select_root(jobs, "a-r").id == "a-root"  # однозначный префикс
    for bad in ("zzz", "a-conv2"):  # нет такого / не корень (есть ai_loop)
        with pytest.raises(ValueError, match="ровно один"):
            select_root(jobs, bad)


def test_chain_membership() -> None:
    jobs = _jobs()
    ids = {j.id for j in build_chain(jobs, select_root(jobs, "a-root"))}
    assert "a-coord" in ids  # ссылка через ai_coordination.target
    assert "a-other-page" not in ids  # другая страница
    assert not ids & {"b-root", "b-walls0"}  # best_walls_job_id не склеивает прогоны
    assert {j.id for j in build_chain(jobs, select_root(jobs, "b-root"))} == {"b-root", "b-walls0"}


def test_final_walls_rule(tmp_path: Path) -> None:
    jobs = _jobs()
    chain = build_chain(jobs, select_root(jobs, "a-root"))
    artifacts = make_artifacts(tmp_path)
    final = pick_final_walls(chain, lambda i: find_artifact(artifacts, i, "walls.json") is not None)
    # a-walls-failed не успешен, a-walls-noart без артефакта -> a-walls1, а не a-walls0
    assert final is not None
    assert final.id == "a-walls1"
    assert pick_final_walls(chain, lambda _: False) is None


def test_verifier_selection_precedes_latest_artifact() -> None:
    jobs = _jobs()
    chain = build_chain(jobs, select_root(jobs, "a-root"))
    verifier = next(j for j in chain if j.role == "verifier")
    verifier.payload["walls_job_id"] = "a-walls0"
    chosen = pick_final_walls(chain, lambda _: True)
    assert chosen and chosen.id == "a-walls0"
    assert pick_final_walls(chain, lambda i: i != "a-walls0") is None


def test_summary_cost_minutes_rounds(tmp_path: Path) -> None:
    jobs = _jobs()
    root = select_root(jobs, "a-root")
    chain = build_chain(jobs, root)
    artifacts = make_artifacts(tmp_path)
    final = pick_final_walls(chain, lambda i: find_artifact(artifacts, i, "walls.json") is not None)
    assert final is not None
    scale = load_scale(find_artifact(artifacts, root.id, "scale.json"), root.payload, final.payload)
    result = summarize_chain(root, chain, final, scale)
    assert result.model == "model-x"
    assert result.cost_usd == 1.75
    assert result.cost_by_role == {"corrector": 1.0, "style": 0.5, "verifier": 0.25}
    # конец — a-ver 10:10:00; координация (10:20:00) во время не входит
    assert result.minutes == 10.0
    assert (result.corrector_rounds, result.verifier_runs) == (1, 1)  # упавший правщик не в счёте
    assert result.stop_reason == "repeated_findings"
    assert result.progress_status == "regressed"
    assert result.final_walls_job_id == "a-walls1"
    assert result.jobs_by_type["cad_ai_review/coordination"] == 1
    assert result.scale is not None
    assert (result.scale.mm_per_pt, result.scale.fitted_mm_per_pt) == (35.0, 35.2)
    assert result.scale.source == "operator_calibration"
    assert result.scale.final_view_frame_mm_per_pt == 35.0


def test_scale_source_from_params_when_no_scale_json() -> None:
    root = select_root(_jobs(), "b-root")
    scale = load_scale(None, root.payload, None)
    assert scale is None  # нет ни scale.json, ни mm_per_pt в params
    a_root = select_root(_jobs(), "a-root")
    declared = load_scale(None, a_root.payload, None)
    assert declared is not None
    assert (declared.mm_per_pt, declared.source) == (35.0, "operator_calibration")


def test_find_artifact_prefers_latest_attempt_and_page(tmp_path: Path) -> None:
    put_artifact(tmp_path, "j", "walls.json", {"v": 1}, attempt=1)
    put_artifact(tmp_path, "j", "walls.json", {"v": 2}, attempt=2)
    put_artifact(tmp_path, "j", "walls.json", {"v": 10}, attempt=10)
    found = find_artifact(tmp_path, "j", "walls.json", page_index=0)
    assert found is not None
    assert obj(load_json(found)) == {"v": 10}
    assert find_artifact(tmp_path, "missing", "walls.json") is None


def test_root_fallback_when_all_converts_have_ai_loop() -> None:
    """Исходный convert не попал в выгрузку листа: корень — первый convert петли."""
    rows: Json = [
        {
            "id": "c1",
            "job_type": "cad_pdf_convert",
            "status": "succeeded",
            "created_at": "2026-11-30T10:00:00+00:00",
            "payload": {"page_index": 8, "ai_loop": {"reason": "style", "style_job_id": "s1"}},
        },
        {
            "id": "c2",
            "job_type": "cad_pdf_convert",
            "status": "succeeded",
            "created_at": "2026-11-30T10:30:00+00:00",
            "payload": {
                "page_index": 8,
                "ai_loop": {"reason": "remarks", "carry_from": {"job_id": "c1", "attempt": 1}},
            },
        },
    ]
    jobs = parse_jobs(rows)
    assert select_root(jobs).id == "c1"
    assert select_root(jobs, "c1").id == "c1"
    with pytest.raises(ValueError, match="ровно один"):
        select_root(jobs, "c2")
