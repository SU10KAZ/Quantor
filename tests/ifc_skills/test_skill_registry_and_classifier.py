"""Реестр пакетов правил и классификатор расхождений: только синтетика."""

import json
from dataclasses import asdict, replace
from pathlib import Path
from typing import cast

import pytest

from tools.ifc_skills.error_classifier import (
    AXIS_PARAMETER,
    DifferenceRecord,
    MatchRecord,
    classify_match,
    classify_matches,
    match_record_from_dict,
    read_differences_jsonl,
    read_matches_jsonl,
    summarize_differences,
    write_differences_jsonl,
)
from tools.ifc_skills.skill_registry import (
    BlindEvalResult,
    RuleSource,
    RuleSpec,
    SkillApplicability,
    SkillManifest,
    SkillPackage,
    SkillProvenance,
    compute_manifest_sha256,
    manifest_from_dict,
    manifest_to_dict,
    promote_to_approved,
    read_manifest_json,
    validate_no_holdout_leak,
    validate_package,
    write_manifest_json,
)

RULE = RuleSpec(
    rule_id="slab-thickness",
    element_kind="slab",
    target_parameter="thickness_mm",
    condition="mark_has_thickness",
    action="take_thickness_from_mark",
    produces_source="rule_derived",
    question_template="Какая толщина плиты {mark}?",
    alternatives=("180", "200"),
    default_value_mm=200.0,
)

BLIND_EVAL = BlindEvalResult(
    holdout_project_ids=("P03",),
    pre_rd_baseline_sha256="b" * 64,
    baseline_recorded_before_rd=True,
    false_positive_bodies=0,
    unconfirmed_in_accepted=0,
    per_bureau_precision={"B01": 0.95, "B02": 1.0},
    refusal_rates={"B01": 0.2, "B02": 0.0},
    engineer_time_reduction_pct=25.0,
    review_root_cause_reduction_pct=30.0,
)

EXACT = MatchRecord(
    element_key="slab-1",
    match_status="matched",
    kind="slab",
    storey="1",
    stage_p_present=True,
    ifc_present=True,
    stage_p_evidence_present=True,
    ifc_valid_solid=True,
    axis_match_ok=True,
    stage_p_mm={"thickness_mm": 200.0, "top_mm": 3000.0},
    ifc_mm={"thickness_mm": 210.0, "top_mm": 3000.0},
    parameter_diffs={"thickness_mm": 10.0, "top_mm": 0.0},
)
THICKER = replace(
    EXACT,
    ifc_mm={"thickness_mm": 250.0, "top_mm": 3000.0},
    parameter_diffs={"thickness_mm": 50.0, "top_mm": 0.0},
)
REFERENCE_ONLY = replace(
    EXACT,
    match_status="reference_only",
    stage_p_present=False,
    stage_p_mm={},
    parameter_diffs={},
)
STAGE_P_ONLY = replace(
    EXACT,
    match_status="stage_p_only",
    ifc_present=False,
    ifc_valid_solid=False,
    ifc_mm={},
    parameter_diffs={},
)


def seal(manifest: SkillManifest) -> SkillManifest:
    return replace(manifest, sha256=compute_manifest_sha256(manifest))


def draft(
    *,
    rules: tuple[RuleSpec, ...] = (RULE,),
    train: tuple[str, ...] = ("P01", "P02"),
    fixtures: tuple[str, ...] = ("fixtures/slab_basic.json",),
) -> SkillPackage:
    manifest = SkillManifest(
        schema_version=1,
        id="slab-rules",
        version="1.0.0",
        sha256="0" * 64,
        status="DRAFT",
        applicability=SkillApplicability(("KR",), ("slab",), ("has_mark",)),
        rules=rules,
        provenance=SkillProvenance(train, ("B01", "B02"), "2026-01-15T10:00:00Z"),
    )
    return SkillPackage(seal(manifest), fixtures)


def classified(record: MatchRecord) -> DifferenceRecord:
    result = classify_match(record)
    assert result is not None
    return result


def test_hash_ignores_status_and_blind_eval() -> None:
    manifest = draft().manifest
    assert len(manifest.sha256) == 64
    approved = replace(manifest, status="APPROVED", blind_eval=BLIND_EVAL)
    assert compute_manifest_sha256(approved) == manifest.sha256


def test_hash_follows_content() -> None:
    manifest = draft().manifest
    changed = (
        replace(manifest, rules=(replace(RULE, action="ask_engineer"),)),
        replace(manifest, applicability=SkillApplicability(("AR",), ("slab",))),
        replace(manifest, provenance=replace(manifest.provenance, bureau_ids=())),
        replace(manifest, version="1.0.1"),
    )
    hashes = {compute_manifest_sha256(item) for item in changed}
    assert len(hashes) == len(changed)
    assert manifest.sha256 not in hashes


def test_hash_does_not_depend_on_number_notation() -> None:
    whole = draft(rules=(replace(RULE, default_value_mm=200),))
    assert whole.manifest.sha256 == draft().manifest.sha256


def test_promote_accepts_package_on_thresholds() -> None:
    package = draft()
    assert validate_package(package) == []
    approved = promote_to_approved(package, BLIND_EVAL)
    assert approved.manifest.status == "APPROVED"
    assert approved.manifest.blind_eval == BLIND_EVAL
    assert approved.manifest.sha256 == package.manifest.sha256
    assert validate_package(approved) == []
    assert package.manifest.status == "DRAFT"


@pytest.mark.parametrize(
    ("blind_eval", "gate"),
    [
        (replace(BLIND_EVAL, false_positive_bodies=1), "false_positive_bodies"),
        (replace(BLIND_EVAL, unconfirmed_in_accepted=1), "unconfirmed_in_accepted"),
        (
            replace(BLIND_EVAL, per_bureau_precision={"B01": 0.949, "B02": 1.0}),
            r"per_bureau_precision\[B01\]",
        ),
        (replace(BLIND_EVAL, per_bureau_precision={}), "per_bureau_precision"),
        (replace(BLIND_EVAL, refusal_rates={"B01": 0.2}), r"refusal_rates\[B02\]"),
        (
            replace(BLIND_EVAL, engineer_time_reduction_pct=24.9),
            "engineer_time_reduction_pct",
        ),
        (
            replace(BLIND_EVAL, review_root_cause_reduction_pct=29.9),
            "review_root_cause_reduction_pct",
        ),
        (
            replace(BLIND_EVAL, baseline_recorded_before_rd=False),
            "baseline_recorded_before_rd",
        ),
        (replace(BLIND_EVAL, holdout_project_ids=()), "holdout_project_ids"),
        (replace(BLIND_EVAL, holdout_project_ids=("P02",)), "train_project_ids"),
    ],
)
def test_promote_rejects_failed_gate(blind_eval: BlindEvalResult, gate: str) -> None:
    with pytest.raises(ValueError, match=gate):
        promote_to_approved(draft(), blind_eval)


def test_promote_rejects_changed_rules_and_wrong_status() -> None:
    package = draft()
    tampered = replace(package.manifest, rules=(replace(RULE, default_value_mm=1.0),))
    with pytest.raises(ValueError, match="sha256"):
        promote_to_approved(replace(package, manifest=tampered), BLIND_EVAL)
    with pytest.raises(ValueError, match="DRAFT"):
        promote_to_approved(promote_to_approved(package, BLIND_EVAL), BLIND_EVAL)


def test_validate_package_reports_general_errors() -> None:
    package = draft(rules=(RULE, RULE))
    broken = replace(package.manifest, schema_version=2, status="APPROVED")
    errors = "\n".join(validate_package(replace(package, manifest=broken)))
    for name in ("schema_version", "rule_id", "blind_eval"):
        assert name in errors
    assert validate_package(draft(), holdout_ids=("P01",))


@pytest.mark.parametrize(
    "text",
    [
        "/Users/someone/plan.json",
        "источник: /home/someone/plan.json",
        "C:\\work\\plan.json",
        "d:/work/plan.json",
        "data/TEST PD/plan.json",
        "data/Test/p/rd/plan.json",
        "private/plan.json",
        "fixtures/P03_slab.json",
        '{"project": "p03"}',
    ],
)
def test_leak_is_found_without_quoting_text(text: str) -> None:
    errors = validate_no_holdout_leak(["fixtures/ok.json", text], holdout_ids=("P03",))
    assert len(errors) == 1
    assert errors[0].startswith("[1]: ")
    assert text not in errors[0]


def test_similar_harmless_texts_are_not_leaks() -> None:
    texts = [
        "fixtures/P030_slab.json",
        "fixtures/test_plan.json",
        "https://example.com/rules",
        "Толщина 200 мм: из марки",
    ]
    assert validate_no_holdout_leak(texts, holdout_ids=("P03",)) == []
    assert validate_no_holdout_leak([], holdout_ids=("",)) != []


def test_leaks_block_promotion() -> None:
    with pytest.raises(ValueError, match="fixtures"):
        promote_to_approved(draft(fixtures=("fixtures/P03.json",)), BLIND_EVAL)
    leaking = replace(RULE, condition="файл /home/someone/plan.json")
    with pytest.raises(ValueError, match="manifest"):
        promote_to_approved(draft(rules=(leaking,)), BLIND_EVAL)


def test_contracts_reject_invalid_values() -> None:
    with pytest.raises(ValueError, match="produces_source"):
        replace(RULE, produces_source=cast(RuleSource, "confirmed"))
    with pytest.raises(ValueError, match="train_project_ids") as error:
        SkillProvenance(("Проект",), ("B01",), "2026-01-15")
    assert "Проект" not in str(error.value)
    for moment in ("вчера", "2026-01-15T10:00:00", "2026-01-15T10:00:00+03:00"):
        with pytest.raises(ValueError, match="extracted_at"):
            SkillProvenance(("P01",), ("B01",), moment)
    with pytest.raises(ValueError, match="per_bureau_precision"):
        replace(BLIND_EVAL, per_bureau_precision={"B01": float("nan")})


def test_manifest_round_trip(tmp_path: Path) -> None:
    manifest = promote_to_approved(draft(), BLIND_EVAL).manifest
    assert manifest_from_dict(manifest_to_dict(manifest)) == manifest
    path = tmp_path / "skill" / "manifest.json"
    write_manifest_json(path, manifest)
    assert read_manifest_json(path) == manifest
    assert [item.name for item in path.parent.iterdir()] == ["manifest.json"]


def test_manifest_reader_is_strict(tmp_path: Path) -> None:
    data = manifest_to_dict(draft().manifest)
    with pytest.raises(ValueError, match="неизвестные поля"):
        manifest_from_dict({**data, "extra": 1})
    with pytest.raises(ValueError, match="нет полей rules"):
        manifest_from_dict({k: v for k, v in data.items() if k != "rules"})
    with pytest.raises(TypeError, match="schema_version"):
        manifest_from_dict({**data, "schema_version": True})
    path = tmp_path / "manifest.json"
    path.write_text('{"id": "a", "id": "b"}', encoding="utf-8")
    with pytest.raises(ValueError, match="повторяется"):
        read_manifest_json(path)


def test_match_within_tolerance_is_not_difference() -> None:
    assert classify_match(EXACT) is None


@pytest.mark.parametrize(
    ("record", "expected", "parameters"),
    [
        (replace(EXACT, ifc_valid_solid=False), "bim_defect", ()),
        (replace(EXACT, ifc_defect_codes=("open_shell",)), "bim_defect", ()),
        (
            replace(REFERENCE_ONLY, stage_p_evidence_present=False),
            "missing_decision_p",
            ("thickness_mm", "top_mm"),
        ),
        (
            replace(
                EXACT,
                stage_p_evidence_present=False,
                stage_p_mm={"top_mm": 3000.0},
                parameter_diffs={"top_mm": 0.0},
            ),
            "missing_decision_p",
            ("thickness_mm",),
        ),
        (REFERENCE_ONLY, "read_error_p", ("thickness_mm", "top_mm")),
        (replace(EXACT, match_status="ambiguous"), "read_error_p", ()),
        (replace(EXACT, axis_match_ok=False), "read_error_p", (AXIS_PARAMETER,)),
        (
            replace(STAGE_P_ONLY, parameter_diffs={"thickness_mm": -40.0}),
            "read_error_p",
            ("thickness_mm",),
        ),
        (THICKER, "stage_rd_change", ("thickness_mm",)),
        (STAGE_P_ONLY, "stage_rd_change", ("thickness_mm", "top_mm")),
        (
            replace(STAGE_P_ONLY, stage_p_evidence_present=False),
            "stage_rd_change",
            ("thickness_mm", "top_mm"),
        ),
        (
            replace(EXACT, stage_p_evidence_present=False, axis_match_ok=False),
            "stage_rd_change",
            (AXIS_PARAMETER,),
        ),
    ],
)
def test_difference_classes(
    record: MatchRecord, expected: str, parameters: tuple[str, ...]
) -> None:
    result = classified(record)
    assert result.difference_class == expected
    assert result.affected_parameters == parameters
    assert result.reason


def test_bim_defect_has_priority() -> None:
    for record in (
        replace(REFERENCE_ONLY, stage_p_evidence_present=False),
        replace(REFERENCE_ONLY, stage_p_evidence_present=True),
        replace(THICKER, match_status="ambiguous", axis_match_ok=False),
        THICKER,
    ):
        defect = classified(replace(record, ifc_defect_codes=("open_shell",)))
        assert defect.difference_class == "bim_defect"
        assert defect.ifc_defect_codes == ("open_shell",)


def test_diff_is_recalculated_from_sizes() -> None:
    result = classified(replace(THICKER, parameter_diffs={"axis_offset_mm": 3.0}))
    assert result.affected_parameters == ("thickness_mm",)
    assert result.parameter_diffs == {
        "axis_offset_mm": 3.0,
        "thickness_mm": 50.0,
        "top_mm": 0.0,
    }


def test_match_record_rejects_contradictions() -> None:
    with pytest.raises(ValueError, match="match_status"):
        replace(EXACT, ifc_present=False)
    with pytest.raises(ValueError, match="ни в П, ни в IFC"):
        replace(
            EXACT, match_status="ambiguous", stage_p_present=False, ifc_present=False
        )
    with pytest.raises(ValueError, match="tolerance_mm"):
        replace(EXACT, tolerance_mm=-1.0)


def mixed_records() -> list[MatchRecord]:
    return [
        replace(THICKER, element_key="slab-2"),
        replace(THICKER, element_key="slab-1"),
        replace(THICKER, element_key="slab-9", storey=None),
        replace(STAGE_P_ONLY, element_key="column-1", kind="column"),
        replace(REFERENCE_ONLY, element_key="wall-1", kind="wall"),
        replace(EXACT, element_key="slab-3", ifc_valid_solid=False),
        EXACT,
    ]


def test_differences_are_sorted_and_exact_match_is_dropped() -> None:
    differences = classify_matches(mixed_records())
    assert [item.element_key for item in differences] == [
        "slab-3",
        "wall-1",
        "column-1",
        "slab-9",
        "slab-1",
        "slab-2",
    ]
    assert classify_matches(mixed_records()[::-1]) == differences


def test_differences_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "differences.v1.jsonl"
    differences = classify_matches(
        [*mixed_records(), replace(THICKER, element_key="ключ\u2028с разрывом")]
    )
    write_differences_jsonl(path, differences)
    assert read_differences_jsonl(path) == differences
    lines = path.read_text(encoding="utf-8").split("\n")
    assert json.loads(lines[0])["schema_version"] == 1
    write_differences_jsonl(path, [])
    assert read_differences_jsonl(path) == ()


def test_matches_reader(tmp_path: Path) -> None:
    path = tmp_path / "matches.jsonl"
    rows = [json.dumps(asdict(record)) for record in mixed_records()]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert list(read_matches_jsonl(path)) == mixed_records()

    data = asdict(EXACT)
    del data["ifc_defect_codes"], data["tolerance_mm"]
    assert match_record_from_dict(data) == EXACT

    path.write_text(rows[0] + "\n{}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="строка 2"):
        read_matches_jsonl(path)


def test_summary_keeps_classes_apart() -> None:
    summary = summarize_differences(classify_matches(mixed_records()))
    empty = {
        "read_error_p": 0,
        "stage_rd_change": 0,
        "bim_defect": 0,
        "missing_decision_p": 0,
    }
    assert summary == {
        "schema_version": 1,
        "by_class": {
            **empty,
            "read_error_p": 1,
            "stage_rd_change": 4,
            "bim_defect": 1,
        },
        "by_parameter": {
            "thickness_mm": {**empty, "read_error_p": 1, "stage_rd_change": 4},
            "top_mm": {**empty, "read_error_p": 1, "stage_rd_change": 1},
        },
        "by_kind": {
            "column": {**empty, "stage_rd_change": 1},
            "slab": {**empty, "stage_rd_change": 3, "bim_defect": 1},
            "wall": {**empty, "read_error_p": 1},
        },
    }
    assert summarize_differences([]) == {
        "schema_version": 1,
        "by_class": empty,
        "by_parameter": {},
        "by_kind": {},
    }
