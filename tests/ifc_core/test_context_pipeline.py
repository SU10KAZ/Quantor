"""Контекст листа -> конвейер: строится только подтверждённое (синтетика)."""

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from tools.ifc_core import (
    ContextCandidateBuilder,
    ContextSheetExtractor,
    CorePipeline,
    DeterministicResolver,
    EvidenceRef,
    GridAxis,
    IfcOpenShellVerifier,
    PipelineOutput,
    ScaleEvidence,
    SheetContext,
    SheetIssue,
    SlabRegionMask,
    StepIfcWriter,
    ViewRegion,
)
from tools.ifc_core.candidates import (
    find_elevation_candidates,
    parse_elevation_mm,
    parse_slab_thickness_mm,
)
from tools.ifc_core.contracts import ExtractedSheet, Polygon2D
from tools.ifc_core.moscow_profile import check_moscow_ifc
from tools.ifc_core.standalone import _SlabCandidates

REVISION = "R1"
DOCUMENT = "a" * 64
SCALE = ScaleEvidence(mm_per_pt=35.0, source="dimension_chain", confirmed=True)


def rect(x0: float, y0: float, x1: float, y1: float) -> tuple[tuple[float, float], ...]:
    return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def evidence(evidence_id: str, page: int = 1) -> EvidenceRef:
    return EvidenceRef(
        id=evidence_id,
        document_sha256=DOCUMENT,
        revision_id=REVISION,
        page=page,
        bbox_pt=(10.0, 10.0, 20.0, 20.0),
        kind="text",
        source_text="Пм-1",
    )


# 6 × 4 м × 0,2 м = 4,8 м³.
SLAB = SlabRegionMask(
    mask_id="m1",
    kind="floor_slab",
    mark="Пм-1",
    outer_mm=rect(0, 0, 6000, 4000),
    top_mm=3600,
    thickness_mm=200,
    confirmed=True,
    evidence_ids=("ev-1",),
)
# (5 × 4 - 1 × 1 + 2 × 3 - 0,5 × 0,5) м² × 0,25 м = 6,1875 м³.
MULTI_SLAB = SlabRegionMask(
    mask_id="m2",
    kind="foundation_slab",
    mark="Фп-1",
    outer_mm=rect(10_000, 0, 15_000, 4000),
    holes_mm=(rect(11_000, 1000, 12_000, 2000),),
    extra_profiles_mm=(
        (rect(20_000, 0, 22_000, 3000), (rect(20_500, 500, 21_000, 1000),)),
    ),
    top_mm=0,
    thickness_mm=250,
    confirmed=True,
    evidence_ids=("ev-multi",),
)


def view(
    *slabs: SlabRegionMask,
    view_key: str = "v1",
    scale: ScaleEvidence | None = SCALE,
    issues: tuple[SheetIssue, ...] = (),
) -> ViewRegion:
    return ViewRegion(
        view_key=view_key,
        page=1,
        title="План",
        storey="L1",
        scale=scale,
        axes=(GridAxis("Б", "y", 0.0),),
        slabs=slabs,
        issues=issues,
    )


def sheet(
    *views: ViewRegion,
    page: int = 1,
    issues: tuple[SheetIssue, ...] = (),
    evidences: tuple[EvidenceRef, ...] | None = None,
) -> SheetContext:
    return SheetContext(
        document_sha256=DOCUMENT,
        revision_id=REVISION,
        page=page,
        width_pt=1190.0,
        height_pt=842.0,
        views=views,
        issues=issues,
        evidences=(evidence("ev-1"),) if evidences is None else evidences,
    )


@dataclass(frozen=True, slots=True)
class FakeProvider:
    contexts: tuple[SheetContext, ...]

    def load_contexts(self, revision_id: str) -> tuple[SheetContext, ...]:
        return tuple(ctx for ctx in self.contexts if ctx.revision_id == revision_id)


def run(tmp_path: Path, *contexts: SheetContext) -> PipelineOutput:
    provider = FakeProvider(contexts)
    return CorePipeline(
        extractor=ContextSheetExtractor(provider, REVISION),
        candidate_builder=ContextCandidateBuilder(
            provider, REVISION, project_key="TEST"
        ),
        resolver=DeterministicResolver(),
        writer=StepIfcWriter(tmp_path),
        verifier=IfcOpenShellVerifier(),
    ).run()


def assert_nothing_built(output: PipelineOutput) -> None:
    assert output.build.elements == ()
    assert output.build.ifc_path is None
    assert output.build.complete is False
    assert output.build.review_queue
    assert output.verification is None
    assert output.quantities == ()


def test_confirmed_slabs_give_complete_verified_ifc(tmp_path: Path) -> None:
    refs = (evidence("ev-1"), evidence("ev-multi"))
    output = run(tmp_path, sheet(view(SLAB, MULTI_SLAB), evidences=refs))

    assert output.build.review_queue == ()
    assert output.verification is not None
    assert output.verification.issues == ()
    assert output.verification.ok is True
    assert output.build.complete is True

    single, multi = output.build.elements
    assert single.element_key == "TEST:B1:L1:floor_slab:v1:Пм-1"
    assert (single.bottom_mm, single.top_mm) == (3400, 3600)
    assert (multi.bottom_mm, multi.top_mm) == (-250, 0)
    assert len(multi.extra_polygons) == 1

    volumes = output.verification.measured_volumes_m3
    assert volumes[single.global_id] == pytest.approx(4.8)
    assert volumes[multi.global_id] == pytest.approx(6.1875)
    total = math.fsum(line.net_volume_m3 for line in output.quantities)
    assert total == pytest.approx(10.9875)
    assert all(line.verified and line.complete for line in output.quantities)

    assert output.build.ifc_path is not None
    report = check_moscow_ifc(
        Path(output.build.ifc_path), expected_sha256=output.build.ifc_sha256
    )
    assert report.schema_issues == ()
    assert report.disallowed_entities == ()
    assert report.content_verified is True


@pytest.mark.parametrize("scale", [None, replace(SCALE, confirmed=False)])
def test_unconfirmed_scale_builds_nothing(
    tmp_path: Path, scale: ScaleEvidence | None
) -> None:
    output = run(tmp_path, sheet(view(SLAB, scale=scale)))

    assert_nothing_built(output)
    (item,) = output.build.review_queue
    assert item.status == "missing"
    assert item.evidence_ids == ("ev-1",)


@pytest.mark.parametrize(
    "slab",
    [
        replace(SLAB, confirmed=False),
        replace(SLAB, issue_reason="контур не замкнут"),
        replace(SLAB, top_mm=None),
        replace(SLAB, thickness_mm=None),
        replace(SLAB, thickness_mm=1501),
    ],
    ids=["unconfirmed", "issue", "no-top", "no-thickness", "too-thick"],
)
def test_untrusted_slab_goes_to_review(tmp_path: Path, slab: SlabRegionMask) -> None:
    output = run(tmp_path, sheet(view(slab)))

    assert_nothing_built(output)
    (item,) = output.build.review_queue
    assert item.element_key == "TEST:B1:L1:floor_slab:v1:Пм-1"
    assert item.status == "missing"


def test_thickness_limit_is_inclusive(tmp_path: Path) -> None:
    output = run(tmp_path, sheet(view(replace(SLAB, thickness_mm=1500))))

    assert output.build.complete is True


@pytest.mark.parametrize("on_view", [False, True])
@pytest.mark.parametrize("code", ["raster_only", "curves_dropped", "other"])
def test_issue_blocks_filled_slab(tmp_path: Path, code: str, on_view: bool) -> None:
    issues = (SheetIssue(code, 1, "вектор неполный"),)
    context = (
        sheet(view(SLAB, issues=issues))
        if on_view
        else sheet(view(SLAB), issues=issues)
    )

    assert_nothing_built(run(tmp_path, context))

    provider = FakeProvider((context,))
    (extracted,) = ContextSheetExtractor(provider, REVISION).extract()
    assert extracted.raster_images == int(code == "raster_only")
    assert extracted.dropped_curves == int(code == "curves_dropped")
    (issue_evidence,) = (e for e in extracted.evidences if e.id != "ev-1")
    assert issue_evidence.kind == "context_issue"
    assert issue_evidence.bbox_pt == (0.0, 0.0, 1190.0, 842.0)
    assert issue_evidence.source_text == f"{code}: вектор неполный"


def test_mixed_sheet_builds_only_confirmed_slab(tmp_path: Path) -> None:
    pending = replace(MULTI_SLAB, confirmed=False)
    output = run(tmp_path, sheet(view(SLAB, pending)))

    (element,) = output.build.elements
    assert element.mark == "Пм-1"
    (item,) = output.build.review_queue
    assert item.element_key == "TEST:B1:L1:foundation_slab:v1:Фп-1"
    assert output.verification is not None
    assert output.verification.ok is True
    assert output.build.complete is False
    (line,) = output.quantities
    assert line.net_volume_m3 == pytest.approx(4.8)
    assert line.complete is False


def test_candidates_keep_slab_source() -> None:
    parsed = replace(MULTI_SLAB, source="auto_parsed")
    provider = FakeProvider((sheet(view(SLAB, parsed)),))
    sheets = ContextSheetExtractor(provider, REVISION).extract()
    builder = ContextCandidateBuilder(provider, REVISION, project_key="TEST")

    candidates = builder.build_candidates(sheets)

    sources = [candidate.resolution_source for candidate in candidates]
    assert sources == ["confirmed", "auto_parsed"]


def test_auto_parsed_slab_is_built_and_counted(tmp_path: Path) -> None:
    parsed = replace(MULTI_SLAB, source="auto_parsed")
    refs = (evidence("ev-1"), evidence("ev-multi"))
    build = run(tmp_path, sheet(view(SLAB, parsed), evidences=refs)).build

    assert build.complete is True
    sources = [element.resolution_source for element in build.elements]
    assert sources == ["confirmed", "auto_parsed"]
    assert (build.confirmed_count, build.auto_parsed_count) == (1, 1)


def test_auto_parsed_slab_with_issue_still_goes_to_review(tmp_path: Path) -> None:
    slab = replace(SLAB, source="auto_parsed", issue_reason="две толщины")

    assert_nothing_built(run(tmp_path, sheet(view(slab))))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("h=200", 200),
        ("t=200", 200),
        ("δ = 200 мм", 200),
        ("hпл. = 200", 200),
        ("толщиной 200 мм", 200),
        ("толщина плиты: 200 мм", 200),
        ("толщина - 200 мм", 200),
        ("Пм-1 200 мм", 200),
        ("Плита Пм-1 (200 мм)", 200),
        ("200 мм", None),
        ("Пм-1 шаг 200 мм", None),
        ("Пм-1 200 мм от оси", None),
        ("h=20 см", None),
        ("толщина -200", None),
    ],
)
def test_thickness_spelling(text: str, expected: int | None) -> None:
    assert parse_slab_thickness_mm(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("-0,200", -200),
        ("–0,200", -200),
        ("отм. – 0,200", -200),
        ("+3.000", 3000),
        ("отм.3,000", 3000),
        ("h=0,200", None),
        ("толщ. 0,200", None),
    ],
)
def test_elevation_spelling(text: str, expected: int | None) -> None:
    assert parse_elevation_mm(text) == expected


@pytest.mark.parametrize("text", ["3,000–3,200", "3,000 – 3,200"])
def test_dash_between_levels_is_not_minus(text: str) -> None:
    levels = find_elevation_candidates([replace(evidence("ev"), source_text=text)])

    assert [level.elevation_mm for level in levels] == [3000, 3200]


@pytest.mark.parametrize(
    ("notes", "status"),
    [
        (("–0,200", "0,000"), "resolved"),
        (("–0,200", "0,000", "толщиной 200 мм"), "resolved"),
        (("–0,200", "0,000", "h=0,300"), "resolved"),
        (("–0,200", "0,000", "+0,300", "Пм-1 200 мм"), "resolved"),
        # Настоящие противоречия остаются человеку.
        (("–0,200", "0,000", "толщиной 200 мм", "h=250"), "missing"),
        (("–0,200", "0,000", "толщиной 250 мм"), "missing"),
        (("–0,200", "0,000", "+0,300"), "ambiguous"),
    ],
)
def test_clear_labels_resolve_and_conflicts_do_not(
    notes: tuple[str, ...], status: str
) -> None:
    texts = ("Пм-1", *notes)
    evidences = tuple(
        replace(evidence(f"ev-{index}"), source_text=text)
        for index, text in enumerate(texts)
    )
    extracted = ExtractedSheet(
        document_sha256=DOCUMENT,
        revision_id=REVISION,
        page=1,
        width_pt=100.0,
        height_pt=100.0,
        segments=(),
        polygons=(Polygon2D(rect(0, 0, 30, 30), (), ("ev-0",)),),
        evidences=evidences,
    )
    builder = _SlabCandidates(scale_mm_per_pt=10, prefix="slab")

    (candidate,) = builder.build_candidates((extracted,))
    decision = DeterministicResolver().resolve(
        candidate, {item.id: item for item in evidences}, {candidate.mark: 1}
    )

    assert decision.status == status
    if status == "resolved":
        (pair,) = candidate.elevation_candidates
        assert (pair.bottom_mm, pair.top_mm) == (-200, 0)


def test_duplicate_marks_get_unique_keys(tmp_path: Path) -> None:
    twin = replace(SLAB, mask_id="m3", outer_mm=rect(7000, 0, 9000, 4000))
    output = run(tmp_path, sheet(view(SLAB, twin, replace(twin, mask_id="m4"))))

    base = "TEST:B1:L1:floor_slab:v1:Пм-1"
    keys = [item.element_key for item in output.build.review_queue]
    assert keys == [base, f"{base}:2", f"{base}:3"]
    assert {item.status for item in output.build.review_queue} == {"conflict"}
    assert_nothing_built(output)


def test_view_issue_without_slabs_is_not_lost(tmp_path: Path) -> None:
    issue = SheetIssue("no_contour", 1, "контур не найден")
    empty = view(view_key="v2", issues=(issue,))
    output = run(tmp_path, sheet(view(SLAB), empty))

    assert len(output.build.elements) == 1
    (item,) = output.build.review_queue
    assert item.element_key == "TEST:B1:L1:context_issue:v2"
    (evidence_id,) = item.evidence_ids
    text = output.evidences[evidence_id].source_text
    assert text == "no_contour: контур не найден"
    assert output.build.complete is False


def test_sheet_issue_without_slabs_is_not_lost(tmp_path: Path) -> None:
    # Плита листа 1 ссылается на лист 2, поэтому лист 2 формально учтён.
    slab = replace(SLAB, evidence_ids=("ev-1", "ev-2"))
    issue = SheetIssue("stale", 2, "лист заменён")
    section = sheet(page=2, issues=(issue,), evidences=(evidence("ev-2", page=2),))
    output = run(tmp_path, sheet(view(slab)), section)

    assert len(output.build.elements) == 1
    (item,) = output.build.review_queue
    assert item.element_key == "TEST:B1:page-2:context_issue:sheet-2"
    assert output.evidences["ev-2"].page == 2
    assert output.build.complete is False


def test_empty_context_is_incomplete(tmp_path: Path) -> None:
    assert_nothing_built(run(tmp_path, sheet()))
    assert run(tmp_path).build.complete is False


def test_every_candidate_evidence_exists_in_sheets() -> None:
    issue = SheetIssue("no_contour", 1, "контур не найден", ("ev-issue",))
    dangling = replace(SLAB, evidence_ids=("ev-1", "ev-unknown"))
    context = sheet(view(dangling, MULTI_SLAB), view(view_key="v2", issues=(issue,)))
    provider = FakeProvider((context,))
    sheets = ContextSheetExtractor(provider, REVISION).extract()
    builder = ContextCandidateBuilder(provider, REVISION, project_key="TEST")

    candidates = builder.build_candidates(sheets)

    kinds = {e.id: e.kind for item in sheets for e in item.evidences}
    assert kinds["ev-1"] == "text"
    assert kinds["ev-unknown"] == "whole_sheet_fallback"
    assert kinds["ev-issue"] == "context_issue"
    assert len(candidates) == 3
    for candidate in candidates:
        polygons = (candidate.plan_polygon_mm, *candidate.extra_polygons)
        for owner in (candidate, *polygons, *candidate.elevation_candidates):
            assert owner.evidence_ids
            assert set(owner.evidence_ids) <= kinds.keys()
    assert sheets == ContextSheetExtractor(provider, REVISION).extract()


def test_elevations_need_evidence_from_given_sheets() -> None:
    provider = FakeProvider((sheet(view(SLAB)),))
    builder = ContextCandidateBuilder(provider, REVISION, project_key="TEST")

    (candidate,) = builder.build_candidates(())

    assert candidate.elevation_candidates == ()


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda: SheetIssue(" ", 1, "причина"), "code"),
        (lambda: SheetIssue("code", 1, ""), "reason"),
        (lambda: SheetIssue("code", 0, "причина"), "page"),
        (lambda: replace(SCALE, mm_per_pt=0.0), "mm_per_pt"),
        (lambda: replace(SCALE, mm_per_pt=math.inf), "mm_per_pt"),
        (lambda: GridAxis("", "x", 0.0), "label"),
        (lambda: GridAxis("1", "x", math.nan), "coord_mm"),
        (lambda: replace(SLAB, outer_mm=((0, 0), (1, 1))), "ring"),
        (lambda: replace(SLAB, holes_mm=(rect(0, 0, 1, math.nan),)), "ring"),
        (
            lambda: replace(SLAB, extra_profiles_mm=((rect(0, 0, 1, math.inf), ()),)),
            "ring",
        ),
        (lambda: replace(SLAB, thickness_mm=0), "thickness_mm"),
        (lambda: replace(view(), view_key=""), "view_key"),
        (lambda: replace(view(), page=0), "page"),
        (lambda: replace(sheet(), page=0), "page"),
        (lambda: replace(sheet(), width_pt=0.0), "sheet"),
        (lambda: replace(sheet(), height_pt=math.nan), "sheet"),
        (
            lambda: ContextCandidateBuilder(
                FakeProvider(()), REVISION, project_key="TEST", max_slab_thickness_mm=0
            ),
            "max_slab_thickness_mm",
        ),
    ],
)
def test_invalid_values_are_rejected(make: Callable[[], object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        make()
