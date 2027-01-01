"""Барьеры происхождения: допущение не выдаётся за факт (только синтетика)."""

import json
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import Any, Literal, cast

import pytest

from tools.ifc_core import (
    AssumptionRef,
    BuildResult,
    CliResolverAdapter,
    ContextCandidateBuilder,
    ContextSheetExtractor,
    DeterministicResolver,
    ElementCandidate,
    ElevationCandidate,
    EvidenceRef,
    ParameterProvenance,
    Polygon2D,
    ResolutionDecision,
    ResolvedElement,
    ScaleEvidence,
    SheetContext,
    SheetIssue,
    SlabRegionMask,
    ViewRegion,
    stable_global_id,
    validate_decision,
)
from tools.ifc_core.contracts import ResolutionSource
from tools.ifc_core.pipeline import _default_build_id
from tools.ifc_core.resolver import WHOLE_SHEET_FALLBACK_KIND

DOCUMENT = "d" * 64
PACKAGE = "a" * 64
OTHER_PACKAGE = "b" * 64
KEY = "TEST:B1:L1:floor_slab:Пм-1"
RING = ((0.0, 0.0), (6000.0, 0.0), (6000.0, 4000.0), (0.0, 4000.0))
POLYGON = Polygon2D(RING, (), ("plan-1",))


def evidence(evidence_id: str, kind: str = "text") -> EvidenceRef:
    return EvidenceRef(evidence_id, DOCUMENT, "R1", 1, (10.0, 10.0, 20.0, 20.0), kind)


EVIDENCES = {
    "plan-1": evidence("plan-1"),
    "section-1": evidence("section-1"),
    "sheet-1": evidence("sheet-1", WHOLE_SHEET_FALLBACK_KIND),
}
ASSUMPTION = AssumptionRef(
    id="as-1",
    skill_id="slab-thickness",
    skill_version="1.0.0",
    package_sha256=PACKAGE,
    rule_id="thickness-by-span",
    rationale="толщина не подписана, взята по пролёту",
    alternatives=("180", "220"),
    question_for_engineer="Какая толщина плиты Пм-1?",
)
LEVEL = ElevationCandidate("cand-1", "Пм-1", 3600, 3400, 200, ("section-1",))
GUESS = replace(LEVEL, rule_package_sha256=PACKAGE, assumptions=(ASSUMPTION,))
CHOICE = ResolutionDecision(KEY, "resolved", "cand-1", ("section-1",), "выбор")
GUESS_CHOICE = replace(
    CHOICE,
    resolution_source="skill_assumption",
    assumptions=(ASSUMPTION,),
    rule_package_sha256=PACKAGE,
)


def element(
    level: ElevationCandidate = LEVEL, source: ResolutionSource = "auto_parsed"
) -> ElementCandidate:
    return ElementCandidate(
        element_key=KEY,
        kind="floor_slab",
        mark="Пм-1",
        storey="L1",
        plan_polygon_mm=POLYGON,
        elevation_candidates=(level,),
        evidence_ids=("plan-1",),
        resolution_source=source,
    )


def built(source: ResolutionSource = "auto_parsed") -> ResolvedElement:
    return ResolvedElement(
        element_key=KEY,
        global_id=stable_global_id(KEY),
        kind="floor_slab",
        mark="Пм-1",
        storey="L1",
        plan_polygon_mm=POLYGON,
        bottom_mm=3400,
        top_mm=3600,
        evidence_ids=("plan-1", "section-1"),
        decision=CHOICE,
        resolution_source=source,
    )


def assert_error(decision: ResolutionDecision, reason: str) -> None:
    assert decision.status == "error"
    assert decision.chosen_candidate_id is None
    assert reason in decision.reason


# Контракты


def test_resolution_source_has_no_default() -> None:
    candidate: dict[str, Any] = {
        "element_key": KEY,
        "kind": "floor_slab",
        "mark": "Пм-1",
        "storey": "L1",
        "plan_polygon_mm": POLYGON,
        "elevation_candidates": (LEVEL,),
        "evidence_ids": ("plan-1",),
    }
    resolved: dict[str, Any] = {
        "element_key": KEY,
        "global_id": stable_global_id(KEY),
        "kind": "floor_slab",
        "mark": "Пм-1",
        "storey": "L1",
        "plan_polygon_mm": POLYGON,
        "bottom_mm": 3400,
        "top_mm": 3600,
        "evidence_ids": ("plan-1",),
        "decision": CHOICE,
    }

    with pytest.raises(TypeError, match="resolution_source"):
        ElementCandidate(**candidate)
    with pytest.raises(TypeError, match="resolution_source"):
        ResolvedElement(**resolved)
    assert ElementCandidate(**candidate, resolution_source="confirmed")
    assert ResolvedElement(**resolved, resolution_source="confirmed")


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda: replace(ASSUMPTION, id=" "), "id"),
        (lambda: replace(ASSUMPTION, skill_id=""), "skill_id"),
        (lambda: replace(ASSUMPTION, skill_version=""), "skill_version"),
        (lambda: replace(ASSUMPTION, rule_id=""), "rule_id"),
        (lambda: replace(ASSUMPTION, rationale=""), "rationale"),
        (lambda: replace(ASSUMPTION, question_for_engineer=""), "question"),
        (lambda: replace(ASSUMPTION, package_sha256="A" * 64), "package_sha256"),
        (lambda: replace(ASSUMPTION, package_sha256="a" * 63), "package_sha256"),
        (lambda: replace(ASSUMPTION, package_sha256=f"{PACKAGE}\n"), "package_sha256"),
        (lambda: replace(LEVEL, rule_package_sha256="x"), "rule_package_sha256"),
        (lambda: replace(CHOICE, rule_package_sha256="x"), "rule_package_sha256"),
        (lambda: replace(built(), rule_package_sha256="x"), "rule_package_sha256"),
        (
            lambda: replace(CHOICE, resolution_source=cast(ResolutionSource, "guess")),
            "resolution_source",
        ),
        (
            lambda: ParameterProvenance(top_mm=cast(ResolutionSource, "guess")),
            "resolution_source",
        ),
    ],
)
def test_invalid_values_are_rejected(make: Callable[[], object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        make()


def test_parameter_sources_are_listed_in_field_order() -> None:
    sources = ParameterProvenance(plan_polygon="confirmed", storey="rule_derived")

    assert sources.sources() == ("confirmed", "rule_derived")
    assert sources.has_source("rule_derived")
    assert not sources.has_source("skill_assumption")
    assert ParameterProvenance().sources() == ()


@pytest.mark.parametrize(
    "item",
    [
        built("skill_assumption"),
        replace(built(), assumptions=(ASSUMPTION,)),
        replace(
            built(),
            parameter_sources=ParameterProvenance(thickness_mm="skill_assumption"),
        ),
        replace(built(), decision=GUESS_CHOICE),
    ],
    ids=["element", "assumptions", "parameter", "decision"],
)
def test_build_with_assumption_cannot_be_complete(item: ResolvedElement) -> None:
    with pytest.raises(ValueError, match="skill_assumption"):
        BuildResult("build-1", None, None, (built(), item), (), complete=True)

    build = BuildResult("build-1", None, None, (built(), item), (), complete=False)
    assert build.skill_assumption_count == 1


def test_build_counts_every_source() -> None:
    elements = (
        built("confirmed"),
        built("auto_parsed"),
        built("ai_resolved"),
        built("rule_derived"),
        built("rule_derived"),
    )
    build = BuildResult("build-1", None, None, elements, (), complete=True)

    assert build.confirmed_count == build.auto_parsed_count == 1
    assert build.ai_resolved_count == 1
    assert build.rule_derived_count == 2
    assert build.skill_assumption_count == 0


@pytest.mark.parametrize(
    "changed",
    [
        built("confirmed"),
        replace(built(), rule_package_sha256=PACKAGE),
        replace(built(), assumptions=(ASSUMPTION,)),
        replace(built(), parameter_sources=ParameterProvenance(top_mm="confirmed")),
    ],
    ids=["source", "package", "assumptions", "parameter"],
)
def test_build_id_depends_on_provenance(changed: ResolvedElement) -> None:
    original = built()

    assert repr(changed) != repr(original)
    build_id = _default_build_id((), (original,), ())
    assert _default_build_id((), (changed,), ()) != build_id
    # Происхождение меняет сборку, но не сам элемент.
    assert changed.global_id == original.global_id


# Барьеры validate_decision


def test_honest_decisions_pass() -> None:
    assert validate_decision(CHOICE, element(), EVIDENCES) is CHOICE
    checked = validate_decision(
        GUESS_CHOICE,
        element(GUESS),
        EVIDENCES,
        approved_packages={"slab-thickness": PACKAGE},
        decision_origin="skill",
    )
    assert checked is GUESS_CHOICE


@pytest.mark.parametrize("place", ["decision", "candidate", "element"])
def test_whole_sheet_fallback_is_not_a_proof(place: str) -> None:
    ids = ("section-1", "sheet-1")
    decision = replace(CHOICE, evidence_ids=ids) if place == "decision" else CHOICE
    level = replace(LEVEL, evidence_ids=ids) if place == "candidate" else LEVEL
    item = element(level)
    if place == "element":
        item = replace(item, evidence_ids=("plan-1", "sheet-1"))

    checked = validate_decision(decision, item, EVIDENCES)

    assert_error(checked, "фоллбэк на весь лист")


def test_whole_sheet_fallback_may_support_a_refusal() -> None:
    missing = ResolutionDecision(KEY, "missing", None, ("sheet-1",), "нет отметок")

    assert validate_decision(missing, element(), EVIDENCES) is missing


@pytest.mark.parametrize("origin", ["ai", "skill"])
def test_ai_and_skill_cannot_confirm(origin: Literal["ai", "skill"]) -> None:
    forged = replace(CHOICE, resolution_source="confirmed")
    checked = validate_decision(forged, element(), EVIDENCES, decision_origin=origin)
    assert_error(checked, "не имеют права")

    # Пометка человека не должна перейти на выбор, который сделал не человек.
    inherited = element(source="confirmed")
    checked = validate_decision(CHOICE, inherited, EVIDENCES, decision_origin=origin)
    assert_error(checked, "не имеют права")


def test_ai_choice_is_always_labelled() -> None:
    checked = validate_decision(CHOICE, element(), EVIDENCES, decision_origin="ai")

    assert checked == replace(CHOICE, resolution_source="ai_resolved")


@pytest.mark.parametrize(
    "approved",
    [{}, {"other-skill": PACKAGE}, {"slab-thickness": OTHER_PACKAGE}],
    ids=["empty", "unknown-skill", "changed-package"],
)
def test_unapproved_package_is_rejected(approved: dict[str, str]) -> None:
    checked = validate_decision(
        GUESS_CHOICE, element(GUESS), EVIDENCES, approved_packages=approved
    )

    assert_error(checked, "не утверждён")


def test_decision_must_name_the_package_of_its_assumption() -> None:
    forged = replace(GUESS_CHOICE, rule_package_sha256=OTHER_PACKAGE)
    checked = validate_decision(
        forged,
        element(GUESS),
        EVIDENCES,
        approved_packages={"slab-thickness": PACKAGE},
    )

    assert_error(checked, "rule_package_sha256")


def test_current_fact_beats_assumption() -> None:
    checked = validate_decision(
        GUESS_CHOICE,
        element(GUESS),
        EVIDENCES,
        approved_packages={"slab-thickness": PACKAGE},
        has_current_stage_p_fact=True,
    )

    assert checked.status == "conflict"
    assert checked.chosen_candidate_id is None
    assert checked.assumptions == ()
    assert set(checked.evidence_ids) == {"plan-1", "section-1"}
    assert "факта текущей стадии П" in checked.reason
    # Решение без допущения факт не запрещает.
    kept = validate_decision(
        CHOICE, element(), EVIDENCES, has_current_stage_p_fact=True
    )
    assert kept is CHOICE


def test_assumption_cannot_be_lost_or_disguised() -> None:
    second = replace(ASSUMPTION, id="as-2")
    both = replace(GUESS, assumptions=(ASSUMPTION, second))
    for decision, item, reason in (
        (CHOICE, element(GUESS), "assumptions пуст"),
        (replace(GUESS_CHOICE, assumptions=()), element(GUESS), "assumptions пуст"),
        (GUESS_CHOICE, element(both), "не полностью"),
        (replace(GUESS_CHOICE, resolution_source=None), element(GUESS), "должно иметь"),
        (
            replace(GUESS_CHOICE, resolution_source="auto_parsed"),
            element(GUESS),
            "должно иметь",
        ),
        (replace(GUESS_CHOICE, assumptions=()), element(), "без единого допущения"),
    ):
        assert_error(validate_decision(decision, item, EVIDENCES), reason)


# Внешний резолвер


def cli(reply: dict[str, object]) -> CliResolverAdapter:
    code = "import sys; print(sys.argv[1])"
    return CliResolverAdapter((sys.executable, "-c", code, json.dumps(reply)))


def test_cli_answer_keeps_provenance() -> None:
    decision = cli(asdict(GUESS_CHOICE)).resolve(element(GUESS), EVIDENCES, {})

    assert decision == GUESS_CHOICE


@pytest.mark.parametrize(
    "changes",
    [
        {"resolution_source": "confirmed"},
        {"resolution_source": "guess"},
        {"rule_package_sha256": "x"},
        {"assumptions": None},
        {"assumptions": [{"id": "as-1"}]},
        {"assumptions": [{**asdict(ASSUMPTION), "skill_id": 1}]},
        {"assumptions": [{**asdict(ASSUMPTION), "price": "1"}]},
    ],
)
def test_cli_answer_cannot_forge_provenance(changes: dict[str, object]) -> None:
    reply = {**asdict(GUESS_CHOICE), **changes}

    decision = cli(reply).resolve(element(GUESS), EVIDENCES, {})

    assert_error(decision, "схему")


# Контекст листа

SLAB = SlabRegionMask(
    mask_id="m1",
    kind="floor_slab",
    mark="Пм-1",
    outer_mm=RING,
    top_mm=3600,
    thickness_mm=200,
    confirmed=True,
    evidence_ids=("plan-1",),
)
VIEW = ViewRegion(
    view_key="v1",
    page=1,
    title="План",
    storey="L1",
    scale=ScaleEvidence(mm_per_pt=35.0, source="dimension_chain", confirmed=True),
)


@dataclass(frozen=True, slots=True)
class FakeProvider:
    views: tuple[ViewRegion, ...]

    def load_contexts(self, revision_id: str) -> tuple[SheetContext, ...]:
        return (
            SheetContext(
                document_sha256=DOCUMENT,
                revision_id=revision_id,
                page=1,
                width_pt=1190.0,
                height_pt=842.0,
                views=self.views,
                evidences=(EVIDENCES["plan-1"],),
            ),
        )


def extract(
    *views: ViewRegion,
) -> tuple[dict[str, EvidenceRef], tuple[ElementCandidate, ...]]:
    provider = FakeProvider(views)
    sheets = ContextSheetExtractor(provider, "R1").extract()
    builder = ContextCandidateBuilder(provider, "R1", project_key="TEST")
    evidences = {item.id: item for sheet in sheets for item in sheet.evidences}
    return evidences, builder.build_candidates(sheets)


@pytest.mark.parametrize("ids", [(), ("lost",), ("plan-1", "lost")])
def test_slab_without_evidence_cannot_be_resolved(ids: tuple[str, ...]) -> None:
    slab = replace(SLAB, evidence_ids=ids)
    evidences, (item,) = extract(replace(VIEW, slabs=(slab,)))

    kinds = {ref.kind for key, ref in evidences.items() if key != "plan-1"}
    assert kinds == {WHOLE_SHEET_FALLBACK_KIND}
    (level,) = item.elevation_candidates
    choice = ResolutionDecision(
        item.element_key, "resolved", level.id, item.evidence_ids, "выбор"
    )
    assert_error(validate_decision(choice, item, evidences), "фоллбэк на весь лист")
    decision = DeterministicResolver().resolve(item, evidences, {item.mark: 1})
    assert_error(decision, "фоллбэк на весь лист")


def test_slab_cannot_borrow_whole_sheet_issue_as_proof() -> None:
    issue = SheetIssue("no_contour", 1, "контур не найден", ("shared",))
    noted = replace(VIEW, view_key="v0", issues=(issue,))
    slab = replace(SLAB, evidence_ids=("shared",))
    evidences, candidates = extract(noted, replace(VIEW, slabs=(slab,)))

    item = candidates[-1]
    assert evidences["shared"].kind == "context_issue"
    decision = DeterministicResolver().resolve(item, evidences, {item.mark: 1})
    assert_error(decision, "фоллбэк на весь лист")


def test_slab_with_evidence_is_resolved() -> None:
    evidences, (item,) = extract(replace(VIEW, slabs=(SLAB,)))

    assert evidences == {"plan-1": EVIDENCES["plan-1"]}
    decision = DeterministicResolver().resolve(item, evidences, {item.mark: 1})
    assert decision.status == "resolved"
    assert item.resolution_source == "confirmed"


@pytest.mark.parametrize(
    "slab",
    [
        replace(SLAB, source="auto_parsed"),
        replace(SLAB, confirmed=False),
        replace(SLAB, evidence_ids=("auto_parsed:p1:v1:Пм-1",)),
    ],
    ids=["source", "unconfirmed", "prefix"],
)
def test_unconfirmed_slab_is_not_labelled_confirmed(slab: SlabRegionMask) -> None:
    _, (item,) = extract(replace(VIEW, slabs=(slab,)))

    assert item.resolution_source == "auto_parsed"


def test_context_issue_is_not_labelled_confirmed() -> None:
    issue = SheetIssue("no_contour", 1, "контур не найден")
    _, (item,) = extract(replace(VIEW, issues=(issue,)))

    assert item.kind == "context_issue"
    assert item.resolution_source == "auto_parsed"
