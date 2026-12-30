"""Синтетические плиты и их источники в принятом IFC и черновике."""

import io
import json
import re
import sys
from collections.abc import Mapping
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from typing import Literal
from unittest.mock import Mock

import ifcopenshell
import pytest

from tools.ifc_bridge import (
    MonolithPagesContextProvider,
    SectionContext,
    render_verification_report,
    run_monolith_pilot,
    to_model_building,
    verify_worker,
)
from tools.ifc_bridge.pilot import PilotCase
from tools.ifc_core import (
    AssumptionRef,
    CliResolverAdapter,
    ContextCandidateBuilder,
    ContextSheetExtractor,
    CorePipeline,
    DeterministicResolver,
    ElementCandidate,
    EvidenceRef,
    IfcOpenShellVerifier,
    ParameterProvenance,
    ResolutionDecision,
    StepIfcWriter,
    stable_global_id,
    validate_decision,
)
from tools.ifc_core.contracts import ResolutionSource
from tools.ifc_core.ifc_io import write_assumptions_draft_ifc
from tools.ifc_core.report import render_engineer_report

from .test_monolith_context import (
    _CLEAR,
    _SLAB,
    _context,
    _page,
    _payload,
    _two_slabs,
    _view,
    _write,
)
from .test_worker_report import REPORT, write_expected

_GUESS = AssumptionRef(
    id="guess-1",
    skill_id="slab",
    skill_version="1.0",
    package_sha256="a" * 64,
    rule_id="span",
    rationale="Толщина не указана",
    alternatives=("180", "220"),
    question_for_engineer="Подтвердите толщину <200> мм",
    volume_impact_note="Изменится объём плиты",
)
_APPROVED = {_GUESS.skill_id: _GUESS.package_sha256}


def _case() -> PilotCase:
    provider = MonolithPagesContextProvider.from_dict(_payload(_two_slabs(mixed=True)))
    sheets = ContextSheetExtractor(provider, "R1").extract()
    builder = ContextCandidateBuilder(provider, "R1", project_key="test")
    accepted, parsed = builder.build_candidates(sheets)
    level = replace(
        parsed.elevation_candidates[0],
        assumptions=(_GUESS,),
        rule_package_sha256=_GUESS.package_sha256,
    )
    draft = replace(
        parsed,
        elevation_candidates=(level,),
        parameter_sources=ParameterProvenance(thickness_mm="skill_assumption"),
    )
    return PilotCase(sheets, (accepted, draft), {})


class _Resolver:
    def resolve(
        self,
        element: ElementCandidate,
        evidences: Mapping[str, EvidenceRef],
        all_mark_counts: Mapping[str, int],
    ) -> ResolutionDecision:
        (level,) = element.elevation_candidates
        if not level.assumptions:
            return DeterministicResolver().resolve(element, evidences, all_mark_counts)
        return ResolutionDecision(
            element.element_key,
            "resolved",
            level.id,
            level.evidence_ids,
            "Требуется проверка",
            resolution_source="skill_assumption",
            assumptions=level.assumptions,
        )


def _pipeline(tmp_path: Path, case: PilotCase) -> CorePipeline:
    return CorePipeline(
        case,
        case,
        _Resolver(),
        StepIfcWriter(tmp_path),
        IfcOpenShellVerifier(),
        approved_packages=_APPROVED,
    )


def test_accepted_ifc_and_quantities_exclude_assumptions(tmp_path: Path) -> None:
    output = _pipeline(tmp_path, _case()).run()
    build = output.build
    assert not build.complete and not build.review_queue
    assert build.skill_assumption_count == 1
    accepted, draft = build.elements
    assert draft.assumptions == (_GUESS,)
    assert draft.rule_package_sha256 == _GUESS.package_sha256
    assert draft.resolution_source == "skill_assumption"
    assert draft.parameter_sources.thickness_mm == "skill_assumption"
    assert draft.global_id == stable_global_id(draft.element_key)
    assert build.ifc_path and build.ifc_sha256
    path = Path(build.ifc_path)
    assert list(tmp_path.glob("*.ifc")) == [path]
    model = ifcopenshell.open(path)
    assert [s.GlobalId for s in model.by_type("IfcSlab")] == [accepted.global_id]
    assert verify_worker._verify(path, build.ifc_sha256, None).assumption_count == 0
    assert output.verification and output.verification.ok
    assert set(output.verification.measured_volumes_m3) == {accepted.global_id}
    (line,) = output.quantities
    assert line.global_id == accepted.global_id and line.verified and not line.complete
    assert line.net_volume_m3 == pytest.approx(2.0)


def test_model_excludes_assumptions_and_can_write_draft(tmp_path: Path) -> None:
    build = _pipeline(tmp_path, _case()).run().build
    ctx = SectionContext("B", "B", offset_z_mm=100)
    path = tmp_path / "model-assumptions-draft.ifc"
    building = to_model_building(build, ctx=ctx)
    assert not path.exists()
    assert to_model_building(build, ctx=ctx, assumptions_draft_path=path) == building
    (storey,) = building.storeys
    (solid,) = storey.solids
    assert solid.global_id == build.elements[0].global_id
    model = ifcopenshell.open(path)
    (slab,) = model.by_type("IfcSlab")
    assert slab.GlobalId == build.elements[1].global_id
    position = slab.ObjectPlacement.RelativePlacement.Location.Coordinates
    assert position[2] == build.elements[1].bottom_mm + 100


def test_only_assumptions_never_create_accepted_ifc(tmp_path: Path) -> None:
    case = _case()
    pipeline = _pipeline(tmp_path, replace(case, candidates=case.candidates[1:]))
    path = tmp_path / "only-assumptions-draft.ifc"
    output = replace(pipeline, assumptions_draft_path=path).run()
    assert not output.build.complete and output.build.ifc_path is None
    assert output.verification is None and output.quantities == ()
    assert list(tmp_path.glob("*.ifc")) == [path]


def test_no_measurement_or_expected_quantity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlalchemy")
    from app.models.calc_passports import CalcExpectedQuantity
    from app.models.takeoff import Measurement

    measured = Mock(return_value=None)
    expected = Mock(return_value=None)
    monkeypatch.setattr(Measurement, "__init__", measured)
    monkeypatch.setattr(CalcExpectedQuantity, "__init__", expected)
    pipeline = _pipeline(tmp_path, _case())
    draft = tmp_path / "test-assumptions-draft.ifc"
    output = replace(pipeline, assumptions_draft_path=draft).run()
    to_model_building(output.build, ctx=SectionContext("B", "B"))
    assert draft.exists() and output.build.skill_assumption_count == 1
    measured.assert_not_called()
    expected.assert_not_called()


def test_worker_report_accepts_legacy_and_strict_counts() -> None:
    pytest.importorskip("sqlalchemy")
    from app.cad_worker.ifc_verify_handler import _WorkerReport
    from pydantic import ValidationError

    data = asdict(REPORT)
    del data["assumption_count"]
    assert _WorkerReport.model_validate_json(json.dumps(data)).assumption_count == 0
    data["assumption_count"] = 2
    assert _WorkerReport.model_validate_json(json.dumps(data)).assumption_count == 2
    for invalid in (-1, True, "2", 1.5):
        data["assumption_count"] = invalid
        with pytest.raises(ValidationError, match="assumption_count"):
            _WorkerReport.model_validate_json(json.dumps(data))


def test_draft_properties_and_worker_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build = _pipeline(tmp_path, _case()).run().build
    assert build.ifc_path is not None
    path, digest = write_assumptions_draft_ifc(
        build.elements, Path(build.ifc_path), accepted_path=Path(build.ifc_path)
    )
    assert path.name == f"{build.build_id}-assumptions-draft.ifc"
    assert digest == sha256(path.read_bytes()).hexdigest()
    assert build.ifc_sha256 == sha256(Path(build.ifc_path).read_bytes()).hexdigest()
    model = ifcopenshell.open(path)
    (slab,) = model.by_type("IfcSlab")
    assert slab.GlobalId == build.elements[1].global_id
    (pset,) = model.by_type("IfcPropertySet")
    assert pset.Name == "Quantor_Assumption"
    assert not any(
        p.Name.startswith("Pset_Assumption") for p in model.by_type("IfcPropertySet")
    )
    values = {p.Name: p.NominalValue.wrappedValue for p in pset.HasProperties}
    assert values == {
        "SkillId": _GUESS.skill_id,
        "SkillVersion": _GUESS.skill_version,
        "PackageSha256": _GUESS.package_sha256,
        "RuleId": _GUESS.rule_id,
        "Rationale": _GUESS.rationale,
        "Alternatives": json.dumps(_GUESS.alternatives),
        "QuestionForEngineer": _GUESS.question_for_engineer,
        "VolumeImpactNote": _GUESS.volume_impact_note,
    }
    report = verify_worker._verify(path, digest, None)
    assert report.assumption_count == 1 and report.submission_ready is False
    assert report.moscow_reference_view_ok and report.moscow_content_verified
    assert not report.measured_volumes_m3
    requested = verify_worker._verify(path, digest, write_expected(tmp_path))
    assert not requested.measured_volumes_m3 and requested.checked_elements == 0
    html = render_verification_report(report)
    assert "Допущения скилла (Quantor_Assumption)" in html
    assert 'class="badge warn">Черновик, не готово к сдаче' in html
    args = ["--ifc", str(path), "--sha256", digest]
    assert verify_worker.verify_worker_cli(args) == verify_worker.EXIT_DEFECTS
    data = json.loads(capsys.readouterr().out)
    assert data["assumption_count"] == 1 and data["submission_ready"] is False
    # Повторная связь с тем же телом не удваивает счётчик.
    model.create_entity(
        "IfcRelDefinesByProperties",
        GlobalId=stable_global_id("extra-link"),
        RelatedObjects=[slab],
        RelatingPropertyDefinition=pset,
    )
    model.write(str(path))
    again = verify_worker._verify(path, sha256(path.read_bytes()).hexdigest(), None)
    assert again.assumption_count == 1


def test_draft_never_overwrites_accepted_path(tmp_path: Path) -> None:
    build = _pipeline(tmp_path, _case()).run().build
    assert build.ifc_path
    accepted = Path(build.ifc_path)
    alias = tmp_path / "other-assumptions-draft.ifc"
    alias.hardlink_to(accepted)
    with pytest.raises(ValueError, match="принятый IFC"):
        write_assumptions_draft_ifc(build.elements, alias, accepted_path=accepted)
    assert sha256(accepted.read_bytes()).hexdigest() == build.ifc_sha256


def test_parameter_alone_blocks_publication(tmp_path: Path) -> None:
    case = _case()
    slab = replace(
        case.candidates[0],
        parameter_sources=ParameterProvenance(storey="skill_assumption"),
    )
    output = _pipeline(tmp_path, replace(case, candidates=(slab,))).run()
    assert not output.build.complete and output.build.skill_assumption_count == 1
    assert output.build.ifc_path is None and not output.quantities
    with pytest.raises(ValueError, match="описания"):
        write_assumptions_draft_ifc(output.build.elements, tmp_path / "draft.ifc")
    assert not list(tmp_path.glob("*.ifc"))


def test_package_and_current_fact_barriers(tmp_path: Path) -> None:
    pipeline = _pipeline(tmp_path, _case())
    for blocked, status in (
        (replace(pipeline, approved_packages={}), "error"),
        (replace(pipeline, has_current_stage_p_fact=True), "conflict"),
    ):
        output = blocked.run()
        (item,) = output.build.review_queue
        assert item.status == status
        assert not output.build.complete and output.build.skill_assumption_count == 0


def test_report_separates_five_sources(tmp_path: Path) -> None:
    output = _pipeline(tmp_path, _case()).run()
    accepted, draft = output.build.elements
    sources: tuple[ResolutionSource, ...] = (
        "auto_parsed",
        "ai_resolved",
        "rule_derived",
    )
    extra = tuple(
        replace(
            accepted,
            element_key=name,
            global_id=stable_global_id(name),
            mark=name,
            resolution_source=name,
        )
        for name in sources
    )
    build = replace(output.build, elements=(accepted, *extra, draft))
    html = render_engineer_report(replace(output, build=build))
    pattern = r'<h3 class="\w+">([^<]+)</h3>\s*<p class="count">(\d+)</p>'
    counts = dict(re.findall(pattern, html))
    for source in (
        "Подтверждено человеком",
        "Разобрано автоматически",
        "Выбрано ИИ",
        "Выведено правилом",
        "Допущение скилла — требует проверки инженера",
    ):
        assert counts[source] == "1"
    assert "auto_parsed" not in html.split("Разобрано автоматически")[0]
    assert "complete = False" in html
    assert "Подтвердите толщину &lt;200&gt; мм" in html


@pytest.mark.parametrize(
    ("origin", "source"),
    [
        ("ai", "confirmed"),
        ("ai", "auto_parsed"),
        ("ai", "rule_derived"),
        ("skill", "confirmed"),
        ("skill", "auto_parsed"),
        ("skill", "ai_resolved"),
    ],
)
def test_origin_cannot_be_forged(
    origin: Literal["ai", "skill"], source: ResolutionSource
) -> None:
    case = _case()
    slab = replace(case.candidates[0], resolution_source="auto_parsed")
    refs = {ref.id: ref for ref in case.sheets[0].evidences}
    answer = _Resolver().resolve(slab, refs, {})
    forged = replace(answer, resolution_source=source)
    checked = validate_decision(forged, slab, refs, decision_origin=origin)
    assert checked.status == "error"


def test_pipeline_marks_external_choice(tmp_path: Path) -> None:
    case = _case()
    slab = replace(case.candidates[0], resolution_source="auto_parsed")
    pipeline = _pipeline(tmp_path, replace(case, candidates=(slab,)))
    code = "import sys; print(sys.argv[1])"
    refs = {ref.id: ref for ref in case.sheets[0].evidences}
    reply = asdict(_Resolver().resolve(slab, refs, {}))
    for source in (None, "rule_derived"):
        raw = json.dumps({**reply, "resolution_source": source})
        adapter = CliResolverAdapter((sys.executable, "-c", code, raw))
        output = replace(pipeline, resolver=adapter).run()
        if source is None:
            assert output.build.complete
            assert output.build.elements[0].resolution_source == "ai_resolved"
        else:
            assert not output.build.complete
            assert output.build.review_queue[0].status == "error"


@pytest.mark.parametrize("backend", ["claude", "codex"])
@pytest.mark.parametrize("source", [None, "confirmed", "auto_parsed", "rule_derived"])
def test_resolver_cli_origin(
    backend: str,
    source: ResolutionSource | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from tools.ifc_bridge import resolver_cli

    case = _case()
    slab = replace(case.candidates[0], resolution_source="auto_parsed")
    refs = {
        ref.id: ref for ref in case.sheets[0].evidences if ref.id in slab.evidence_ids
    }
    answer = replace(_Resolver().resolve(slab, refs, {}), resolution_source=source)
    request = asdict(slab)
    raw = json.dumps(
        {
            "element": request,
            "elevation_candidates": request.pop("elevation_candidates"),
            "all_mark_counts": {slab.mark: 1},
            "evidences": [asdict(ref) for ref in refs.values()],
        }
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
    monkeypatch.setattr(resolver_cli, "_external", Mock(return_value=answer))
    assert resolver_cli.main(["--backend", backend, "--allow-real-data"]) == 0
    result = json.loads(capsys.readouterr().out)
    if source is None:
        assert result["status"] == "resolved"
        assert result["resolution_source"] == "ai_resolved"
    else:
        assert result["status"] == "error"


def test_monolith_evidence_is_in_pdf_points() -> None:
    sheet = _context(_two_slabs(mixed=True))
    first, second = sheet.views[0].slabs
    assert first.source == "confirmed" and second.source == "auto_parsed"
    refs = {ref.id: ref for ref in sheet.evidences}
    assert refs[first.evidence_ids[0]].bbox_pt == (10, 20, 410, 320)
    assert refs[second.evidence_ids[0]].bbox_pt == (450, 20, 1000, 320)
    assert all(ref.revision_id == sheet.revision_id for ref in refs.values())


def test_strict_blind_overrides_permission_to_clear(tmp_path: Path) -> None:
    page = _page(views=[_view(_CLEAR)])
    report = run_monolith_pilot(
        _write(tmp_path, _payload(page)),
        tmp_path,
        strict_blind=True,
        allow_unconfirmed_clear=True,
    )
    assert not report.complete and report.review_statuses == {"missing": 1}
    assert not report.resolved_count and not list(tmp_path.glob("*.ifc"))


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "HOLD_DO_NOT_GUESS"},
        {"polygons_pt": []},
        {"resolution_source": "skill_assumption"},
        {"parameter_sources": {"thickness_mm": "skill_assumption"}},
    ],
)
def test_hold_and_missing_contour_stay_in_review(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    page = _page(elements=[{**_SLAB, **changes}])
    report = run_monolith_pilot(_write(tmp_path, _payload(page)), tmp_path)
    assert report.review_queue_count and not report.complete
    assert report.resolved_count == 0


def test_missing_geometry_does_not_hide_behind_valid_slab(tmp_path: Path) -> None:
    page = {**_two_slabs(mixed=True), "elements": [_SLAB]}
    provider = MonolithPagesContextProvider.from_dict(_payload(page))
    sheets = ContextSheetExtractor(provider, "R1").extract()
    builder = ContextCandidateBuilder(provider, "R1", project_key="test")
    case = PilotCase(sheets, builder.build_candidates(sheets), {})
    output = replace(_pipeline(tmp_path, case), resolver=DeterministicResolver()).run()
    assert not output.build.complete and len(output.quantities) == 1
    (issue,) = output.build.review_queue
    assert issue.status == "missing"
