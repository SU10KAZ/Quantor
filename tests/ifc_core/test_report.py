"""Сравнение ревизий и отчёт инженера: только синтетика."""

from dataclasses import replace
from html import escape
from html.parser import HTMLParser

import pytest

from tools.ifc_core.contracts import (
    BuildResult,
    EvidenceRef,
    Polygon2D,
    QuantityLine,
    ResolutionDecision,
    ResolvedElement,
    ReviewItem,
    VerificationReport,
    stable_global_id,
)
from tools.ifc_core.moscow_profile import (
    UNCHECKED_SUBMISSION_ITEMS,
    MoscowProfileReport,
)
from tools.ifc_core.pipeline import PipelineOutput, explain_quantity
from tools.ifc_core.report import (
    ModifiedElementDiff,
    RevisionDiff,
    diff_revisions,
    render_engineer_report,
)

IFC_SHA = "a" * 64
XSS = "<script>alert(1)</script>"

PLAN = EvidenceRef(
    id="plan-1",
    document_sha256="d" * 64,
    revision_id="rev-7",
    page=12,
    bbox_pt=(10.0, 20.0, 30.5, 40.0),
    kind="plan_mark",
    source_text="Пм1 толщ. 200",
)
SECTION = replace(PLAN, id="section-1", page=34, kind="section_frame", source_text=None)

# Контур 2 x 1 м с отверстием 0,5 x 1 м: нетто 1,5 м².
POLYGON = Polygon2D(
    outer=((0.0, 0.0), (2000.0, 0.0), (2000.0, 1000.0), (0.0, 1000.0)),
    holes=(((500.0, 0.0), (1000.0, 0.0), (1000.0, 1000.0), (500.0, 1000.0)),),
    evidence_ids=("plan-1",),
)

MOSCOW = MoscowProfileReport(
    ifc_sha256=IFC_SHA,
    size_bytes=1234,
    size_ok=True,
    spf_ok=True,
    ifc4_ok=True,
    reference_view_ok=True,
    entities_ok=False,
    disallowed_entities=("IFCWALLSTANDARDCASE",),
    entity_count=56,
    schema_validated=False,
    schema_issues=("ifcopenshell_unavailable",),
    unchecked_submission_items=UNCHECKED_SUBMISSION_ITEMS,
    content_verified=False,
)


def slab(key: str, *, top_mm: int = 200) -> ResolvedElement:
    return ResolvedElement(
        element_key=key,
        global_id=stable_global_id(key),
        kind="slab",
        mark="Пм1",
        storey="1",
        plan_polygon_mm=POLYGON,
        bottom_mm=0,
        top_mm=top_mm,
        evidence_ids=("plan-1", "section-1"),
        decision=ResolutionDecision(
            element_key=key,
            status="resolved",
            chosen_candidate_id="cand-A",
            evidence_ids=("section-1",),
            reason="марка совпала с разрезом",
            alternatives=("cand-B",),
        ),
    )


def make_output(
    *elements: ResolvedElement,
    volumes: dict[str, float] | None = None,
    review_queue: tuple[ReviewItem, ...] = (),
) -> PipelineOutput:
    """Собрать итог; строка ведомости есть только у элементов из `volumes`."""
    volumes = volumes or {}
    complete = not review_queue
    return PipelineOutput(
        build=BuildResult(
            build_id="build-42",
            ifc_path="model.ifc",
            ifc_sha256=IFC_SHA,
            elements=elements,
            review_queue=review_queue,
            complete=complete,
        ),
        verification=VerificationReport(
            ifc_sha256=IFC_SHA,
            ok=True,
            checked_elements=len(elements),
            issues=(),
            measured_volumes_m3={
                element.global_id: volumes[element.element_key]
                for element in elements
                if element.element_key in volumes
            },
        ),
        quantities=tuple(
            QuantityLine(
                line_id=f"net_volume:{element.element_key}",
                element_key=element.element_key,
                global_id=element.global_id,
                kind=element.kind,
                mark=element.mark,
                net_volume_m3=volumes[element.element_key],
                formula="замер тела IFC; контроль: 1.5 м² × 0.2 м",
                verified=True,
                complete=complete,
                evidence_ids=element.evidence_ids,
            )
            for element in elements
            if element.element_key in volumes
        ),
        evidences={PLAN.id: PLAN, SECTION.id: SECTION},
    )


class TagBalance(HTMLParser):
    """Проверяет, что каждый открытый тег закрыт в правильном порядке."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.seen: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.seen.add(tag)
        if tag != "meta":
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        assert self.stack.pop() == tag


def parse(document: str) -> TagBalance:
    parser = TagBalance()
    parser.feed(document)
    parser.close()
    assert parser.stack == []
    return parser


def test_diff_separates_all_kinds_of_changes() -> None:
    before = make_output(
        slab("same-b"),
        slab("changed"),
        slab("removed"),
        slab("same-a"),
    )
    after = make_output(
        slab("added"),
        slab("same-a"),
        slab("changed", top_mm=220),
        slab("same-b"),
    )

    diff = diff_revisions(before, after)

    assert diff.unchanged_global_ids == (
        stable_global_id("same-a"),
        stable_global_id("same-b"),
    )
    assert diff.unchanged_stability_ratio == 1.0
    assert diff.added_keys == ("added",)
    assert diff.removed_keys == ("removed",)
    (changed,) = diff.modified
    assert changed.element_key == "changed"
    assert changed.global_id == stable_global_id("changed")
    assert changed.global_id_preserved
    assert changed.before_elev_mm == (0, 200)
    assert changed.after_elev_mm == (0, 220)
    # Строк ведомости нет: объём считается по площади нетто 1,5 м² и высоте.
    assert changed.before_volume_m3 == pytest.approx(0.30)
    assert changed.after_volume_m3 == pytest.approx(0.33)
    assert changed.delta_volume_m3 == pytest.approx(0.03)


def test_diff_prefers_ledger_volume() -> None:
    before = make_output(slab("changed"), volumes={"changed": 0.5})
    after = make_output(slab("changed", top_mm=220), volumes={"changed": 0.75})

    (changed,) = diff_revisions(before, after).modified

    assert changed.before_volume_m3 == 0.5
    assert changed.after_volume_m3 == 0.75
    assert changed.delta_volume_m3 == 0.25


def test_diff_reports_lost_global_id_of_unchanged_element() -> None:
    before = make_output(slab("kept"), slab("lost"))
    lost = replace(slab("lost"), global_id=stable_global_id("other"))
    after = make_output(slab("kept"), lost)

    diff = diff_revisions(before, after)

    assert diff.unchanged_stability_ratio == 0.5
    assert diff.unchanged_global_ids == (stable_global_id("kept"),)
    assert diff.modified == ()
    document = render_engineer_report(after, revision_diff=diff)
    assert "50.0%" in document
    assert "часть неизменённых элементов получила новый GlobalId" in document


@pytest.mark.parametrize(
    "changed",
    [
        replace(slab("one"), mark="Пм2"),
        replace(slab("one"), kind="beam"),
        replace(slab("one"), storey=None),
        replace(slab("one"), plan_polygon_mm=replace(POLYGON, holes=())),
    ],
)
def test_diff_detects_changes_other_than_elevations(changed: ResolvedElement) -> None:
    diff = diff_revisions(make_output(slab("one")), make_output(changed))

    assert [item.element_key for item in diff.modified] == ["one"]
    assert diff.unchanged_global_ids == ()
    assert diff.unchanged_stability_ratio == 1.0


def test_diff_ignores_evidence_and_decision_changes() -> None:
    element = slab("one")
    same = replace(
        element,
        plan_polygon_mm=replace(POLYGON, evidence_ids=("plan-9",)),
        evidence_ids=("plan-9",),
        decision=replace(element.decision, reason="другая причина"),
    )

    diff = diff_revisions(make_output(element), make_output(same))

    assert diff.modified == ()
    assert diff.unchanged_global_ids == (element.global_id,)


def test_diff_rejects_duplicate_keys() -> None:
    duplicated = make_output(slab("one"), slab("one"))

    with pytest.raises(ValueError, match="duplicate_element_key"):
        diff_revisions(duplicated, make_output())


def test_report_traces_quantity_to_ifc_and_pdf() -> None:
    output = make_output(slab("one"), volumes={"one": 0.3})
    (line,) = output.quantities

    document = render_engineer_report(output)

    assert document.startswith('<!DOCTYPE html>\n<html lang="ru">')
    assert {"details", "summary", "table"} <= parse(document).seen
    for expected in (
        "build-42",
        IFC_SHA,
        "Полная",
        line.line_id,
        line.global_id,
        line.formula,
        "0..200",
        "0.300000 м³",
        "Проверено",
        "марка совпала с разрезом",
        "cand-B",
        "стр. 12",
        "стр. 34",
        "rev-7",
        "(10, 20, 30.5, 40)",
        "plan_mark",
        "section_frame",
        "«Пм1 толщ. 200»",
        "без текста",
        explain_quantity(line.line_id, output),
        "Открытых вопросов нет",
    ):
        assert escape(expected) in document
    assert "Неполная" not in document
    assert "Профиль IFC Москвы" not in document
    assert "Сравнение ревизий" not in document


def test_report_shows_review_queue_and_missing_evidence() -> None:
    item = ReviewItem(
        element_key="zone-T",
        status="conflict",
        reason="две разные отметки верха",
        evidence_ids=("section-1", "ghost"),
        alternatives=("cand-A", "cand-C"),
    )
    output = make_output(slab("one"), volumes={"one": 0.3}, review_queue=(item,))

    document = render_engineer_report(output)

    parse(document)
    for expected in (
        "Неполная — есть вопросы",
        "вопросов инженеру: 1",
        "zone-T",
        "Противоречие",
        "conflict",
        "две разные отметки верха",
        "cand-C",
        "стр. 34",
        "ghost",
        "источник не найден",
    ):
        assert expected in document
    assert "Открытых вопросов нет" not in document


def test_report_does_not_hide_failed_verification() -> None:
    output = make_output(slab("one"), volumes={"one": 0.3})
    assert output.verification is not None
    failed = replace(
        output,
        build=replace(output.build, complete=False),
        verification=replace(
            output.verification,
            ok=False,
            ifc_sha256="b" * 64,
            issues=("тело не замкнуто",),
        ),
        quantities=tuple(
            replace(line, verified=False, complete=False) for line in output.quantities
        ),
    )

    document = render_engineer_report(failed)

    assert "Не пройдено" in document
    assert "Проверен другой файл IFC" in document
    assert "тело не замкнуто" in document
    assert "Не проверено" in document
    assert "строк без замера по IFC: 1" in document


def test_report_without_built_elements() -> None:
    output = PipelineOutput(
        build=BuildResult("empty", None, None, (), (), False),
        verification=None,
        quantities=(),
        evidences={},
    )

    document = render_engineer_report(output)

    parse(document)
    assert "файл IFC не создан" in document
    assert "Не выполнялась" in document
    assert "Строк ведомости нет" in document
    assert "не построено ни одного элемента" in document


def test_report_shows_moscow_profile_as_not_ready() -> None:
    output = make_output(slab("one"), volumes={"one": 0.3})

    document = render_engineer_report(output, moscow=MOSCOW)

    parse(document)
    for expected in (
        "Профиль IFC Москвы",
        "Не готово к подаче",
        "submission_ready = False",
        "spf_ok",
        "ifc4_ok",
        "reference_view_ok",
        "entities_ok",
        "size_ok",
        "schema_validated",
        "content_verified",
        "IFCWALLSTANDARDCASE",
        "ifcopenshell_unavailable",
        *UNCHECKED_SUBMISSION_ITEMS,
    ):
        assert expected in document
    assert "другому файлу IFC" not in document

    foreign = replace(MOSCOW, ifc_sha256="c" * 64)
    assert "другому файлу IFC" in render_engineer_report(output, moscow=foreign)


def test_report_shows_revision_diff() -> None:
    pending = ReviewItem("pending", "missing", "нет разреза", ())
    output = make_output(slab("one"), review_queue=(pending,))
    diff = RevisionDiff(
        unchanged_global_ids=("GID-SAME",),
        modified=(
            ModifiedElementDiff(
                element_key="changed",
                global_id="GID-CHANGED",
                before_volume_m3=0.3,
                after_volume_m3=0.33,
                delta_volume_m3=0.03,
                before_elev_mm=(0, 200),
                after_elev_mm=(0, 220),
                global_id_preserved=False,
            ),
        ),
        added_keys=("key-added",),
        removed_keys=("key-removed", "pending"),
        unchanged_stability_ratio=1.0,
    )

    document = render_engineer_report(output, revision_diff=diff)

    parse(document)
    for expected in (
        "Сравнение ревизий",
        "100.0%",
        "GID-SAME",
        "GID-CHANGED",
        "0..200 → 0..220",
        "+0.030000",
        '<span class="badge bad">Нет</span>',
        "key-added",
        "<li><code>key-removed</code></li>",
        "<li><code>pending</code> — ждёт ответа инженера</li>",
    ):
        assert expected in document


def test_report_escapes_untrusted_text() -> None:
    element = slab(f"key{XSS}")
    element = replace(
        element,
        mark=XSS,
        kind=XSS,
        storey=XSS,
        decision=replace(element.decision, reason=XSS, alternatives=(XSS,)),
    )
    item = ReviewItem(XSS, "error", f'" onclick="x" {XSS}', ("plan-1", XSS), (XSS,))
    output = make_output(
        element, volumes={element.element_key: 0.3}, review_queue=(item,)
    )
    evil = replace(PLAN, source_text=XSS, kind=XSS, revision_id=XSS)
    output = replace(output, evidences={PLAN.id: evil, SECTION.id: SECTION})
    moscow = replace(
        MOSCOW,
        disallowed_entities=(XSS,),
        schema_issues=(XSS,),
        unchecked_submission_items=(XSS,),
    )
    diff = RevisionDiff((XSS,), (), (XSS,), (XSS,), 1.0)

    document = render_engineer_report(
        output, moscow=moscow, revision_diff=diff, title=XSS
    )

    assert "script" not in parse(document).seen
    assert "<script" not in document.lower()
    assert f"<title>{escape(XSS)}</title>" in document
    assert f"«{escape(XSS)}»" in document
    assert "&quot; onclick=&quot;x&quot;" in document


def test_report_is_self_contained() -> None:
    document = render_engineer_report(make_output(slab("one")), moscow=MOSCOW)

    assert not {"script", "link", "img", "iframe"} & parse(document).seen
    for external in ("http://", "https://", "url(", "@import"):
        assert external not in document
