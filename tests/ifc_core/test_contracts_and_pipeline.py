"""Контракты и сквозной конвейер ядра: только синтетика, без PDF и IFC."""

import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

import pytest

from tools.ifc_core import (
    CliResolverAdapter,
    CorePipeline,
    DeterministicResolver,
    ElementCandidate,
    ElevationCandidate,
    EvidenceRef,
    ExtractedSheet,
    PipelineOutput,
    Polygon2D,
    ResolutionDecision,
    ResolvedElement,
    ResolverAdapter,
    Segment2D,
    VerificationReport,
    explain_quantity,
    stable_global_id,
    validate_decision,
)
from tools.ifc_core.contracts import make_element_key

IFC_SHA = "a" * 64
IFC_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"

EVIDENCES = {
    item: EvidenceRef(
        id=item,
        document_sha256="d" * 64,
        revision_id="rev-1",
        page=page,
        bbox_pt=(10.0, 20.0, 30.5, 40.0),
        kind=kind,
        source_text=text,
    )
    for item, page, kind, text in (
        ("plan-S", 1, "plan_mark", "S"),
        ("plan-T", 1, "plan_mark", "T"),
        ("frame-A", 2, "section_frame", "-0,200 / -3,000"),
        ("frame-B", 2, "section_frame", "-0,400 / -4,500"),
        ("unrelated", 3, "note", None),
    )
}

# Контур 2 x 1 м с отверстием 0,5 x 1 м: нетто 1,5 м².
POLYGON = Polygon2D(
    outer=((0.0, 0.0), (2000.0, 0.0), (2000.0, 1000.0), (0.0, 1000.0)),
    holes=(((500.0, 0.0), (1000.0, 0.0), (1000.0, 1000.0), (500.0, 1000.0)),),
    evidence_ids=("plan-S",),
)
NET_AREA_M2 = 1.5

FRAME_A = ElevationCandidate("cand-A", "S", -200, -3000, 2800, ("frame-A",))
FRAME_B = ElevationCandidate("cand-B", "T", -400, -4500, 4100, ("frame-B",))


def zone(
    mark: str,
    candidates: tuple[ElevationCandidate, ...] = (FRAME_A, FRAME_B),
    key: str | None = None,
) -> ElementCandidate:
    return ElementCandidate(
        element_key=key or f"zone-{mark}",
        kind="slab",
        mark=mark,
        storey="-1",
        plan_polygon_mm=POLYGON,
        elevation_candidates=candidates,
        evidence_ids=(f"plan-{mark}",),
        resolution_source="auto_parsed",
    )


def body_volume_m3(element: ResolvedElement) -> float:
    return NET_AREA_M2 * (element.top_mm - element.bottom_mm) / 1000


@dataclass
class FakeExtractor:
    def extract(self) -> tuple[ExtractedSheet, ...]:
        plan = ExtractedSheet(
            document_sha256="d" * 64,
            revision_id="rev-1",
            page=1,
            width_pt=842.0,
            height_pt=595.0,
            segments=(Segment2D(0.0, 0.0, 1.0, 1.0, "plan-S"),),
            polygons=(),
            evidences=(EVIDENCES["plan-S"], EVIDENCES["plan-T"]),
        )
        section = replace(
            plan,
            page=2,
            segments=(),
            evidences=(EVIDENCES["frame-A"], EVIDENCES["frame-B"]),
        )
        return plan, section


@dataclass
class FakeCandidateBuilder:
    elements: tuple[ElementCandidate, ...]

    def build_candidates(
        self, sheets: Sequence[ExtractedSheet]
    ) -> tuple[ElementCandidate, ...]:
        assert len(sheets) == 2
        return self.elements


@dataclass
class FakeWriter:
    written: list[str] = field(default_factory=list)

    def write(
        self, elements: Sequence[ResolvedElement], build_id: str
    ) -> tuple[str, str]:
        assert build_id
        self.written.extend(element.element_key for element in elements)
        return "model.ifc", IFC_SHA


@dataclass
class FakeVerifier:
    ok: bool = True
    sha256: str = IFC_SHA
    skipped_key: str | None = None

    def verify(
        self, ifc_path: str, ifc_sha256: str, elements: Sequence[ResolvedElement]
    ) -> VerificationReport:
        assert (ifc_path, ifc_sha256) == ("model.ifc", IFC_SHA)
        return VerificationReport(
            ifc_sha256=self.sha256,
            ok=self.ok,
            checked_elements=len(elements),
            issues=() if self.ok else ("тело не замкнуто",),
            measured_volumes_m3={
                element.global_id: body_volume_m3(element)
                for element in elements
                if element.element_key != self.skipped_key
            },
        )


def run(
    *elements: ElementCandidate,
    writer: FakeWriter | None = None,
    verifier: FakeVerifier | None = None,
    resolver: ResolverAdapter | None = None,
) -> PipelineOutput:
    pipeline = CorePipeline(
        extractor=FakeExtractor(),
        candidate_builder=FakeCandidateBuilder(elements),
        resolver=resolver or DeterministicResolver(),
        writer=writer or FakeWriter(),
        verifier=verifier or FakeVerifier(),
    )
    return pipeline.run()


def elevations(output: PipelineOutput) -> dict[str, tuple[int, int]]:
    return {e.mark: (e.bottom_mm, e.top_mm) for e in output.build.elements}


def test_full_pipeline_is_complete_and_explained() -> None:
    output = run(zone("S"), zone("T"))

    assert output.build.complete
    assert output.build.review_queue == ()
    assert output.build.ifc_sha256 == IFC_SHA
    assert elevations(output) == {"S": (-3000, -200), "T": (-4500, -400)}
    assert all(line.verified and line.complete for line in output.quantities)
    volumes = [line.net_volume_m3 for line in output.quantities]
    assert volumes == pytest.approx([4.2, 6.15])

    line = output.quantities[0]
    text = explain_quantity(line.line_id, output)
    for expected in (
        line.line_id,
        "zone-S",
        stable_global_id("zone-S"),
        "-3000..-200 мм",
        "4.200000 м³",
        "Проверка: пройдена",
        "ведомость полная",
        "стр. 2, bbox_pt (10, 20, 30.5, 40), section_frame",
        "«-0,200 / -3,000»",
        "ревизия rev-1",
    ):
        assert expected in text
    assert "frame-B" not in text

    with pytest.raises(ValueError, match="не найдена"):
        explain_quantity("нет такой строки", output)


def test_build_id_is_reproducible_and_depends_on_decisions() -> None:
    first = run(zone("S"), zone("T")).build.build_id
    assert first == run(zone("S"), zone("T")).build.build_id
    assert first != run(zone("S")).build.build_id


def test_swapping_marks_swaps_elevations() -> None:
    swapped = (replace(FRAME_A, mark="T"), replace(FRAME_B, mark="S"))

    before = elevations(run(zone("S"), zone("T")))
    after = elevations(run(zone("S", swapped), zone("T", swapped)))

    assert before["S"] != before["T"]
    assert after == {"S": before["T"], "T": before["S"]}


@pytest.mark.parametrize("second_mark", ["S", " s "])
def test_duplicate_plan_mark_builds_nothing(second_mark: str) -> None:
    writer = FakeWriter()
    second = replace(zone("S", key="zone-S2"), mark=second_mark)
    output = run(zone("S"), second, writer=writer)

    assert [item.status for item in output.build.review_queue] == ["conflict"] * 2
    assert writer.written == []
    assert output.build.elements == ()
    assert output.build.ifc_path is None
    assert output.build.ifc_sha256 is None
    assert output.verification is None
    assert output.quantities == ()
    assert not output.build.complete


def test_only_confirmed_zone_is_built() -> None:
    writer = FakeWriter()
    output = run(zone("S"), zone("T", (FRAME_A,)), writer=writer)

    assert writer.written == ["zone-S"]
    assert not output.build.complete
    [item] = output.build.review_queue
    assert (item.element_key, item.status) == ("zone-T", "missing")
    [line] = output.quantities
    assert line.verified
    assert not line.complete
    assert "НЕПОЛНАЯ" in explain_quantity(line.line_id, output)


def test_two_matching_frames_are_ambiguous() -> None:
    output = run(zone("S", (FRAME_A, replace(FRAME_B, mark=" s "))))

    [item] = output.build.review_queue
    assert item.status == "ambiguous"
    assert item.alternatives == ("cand-A", "cand-B")


def test_empty_input_is_not_complete() -> None:
    output = run()
    assert output.verification is None
    assert not output.build.complete
    assert [item.element_key for item in output.build.review_queue] == [
        "sheet:dddddddddddd:1",
        "sheet:dddddddddddd:2",
    ]


def test_duplicate_element_key_is_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate_element_key"):
        run(zone("S", key="same"), zone("T", key="same"))


@pytest.mark.parametrize(
    ("verifier", "expected"),
    [
        (FakeVerifier(ok=False), "тело не замкнуто"),
        (FakeVerifier(sha256="b" * 64), "проверен другой файл IFC"),
        (FakeVerifier(skipped_key="zone-S"), "не измерен объём"),
    ],
)
def test_unconfirmed_ifc_is_fail_closed(verifier: FakeVerifier, expected: str) -> None:
    output = run(zone("S"), verifier=verifier)

    [line] = output.quantities
    assert not line.verified
    assert not line.complete
    assert not output.build.complete
    assert line.net_volume_m3 == pytest.approx(4.2)
    assert "без замера IFC" in line.formula
    assert expected in explain_quantity(line.line_id, output)


def test_validate_decision_blocks_unsupported_choice() -> None:
    element = zone("S")
    good = ResolutionDecision("zone-S", "resolved", "cand-A", ("frame-A",), "ok")
    assert validate_decision(good, element, EVIDENCES) is good

    for bad in (
        replace(good, chosen_candidate_id="cand-X"),
        replace(good, evidence_ids=("frame-X",)),
        replace(good, evidence_ids=()),
        replace(good, element_key="zone-T"),
    ):
        checked = validate_decision(bad, element, EVIDENCES)
        assert checked.status == "error"
        assert checked.chosen_candidate_id is None
        assert set(checked.evidence_ids) <= set(EVIDENCES)

    no_source = replace(FRAME_A, evidence_ids=())
    assert validate_decision(good, zone("S", (no_source,)), EVIDENCES).status == "error"


# Отвечает первым кандидатом; reason перечисляет полученные источники.
CLI_SCRIPT = """
import json, sys
request = json.load(sys.stdin)
candidate = request["elevation_candidates"][0]
reply = {
    "element_key": request["element"]["element_key"],
    "status": "resolved",
    "chosen_candidate_id": candidate["id"],
    "evidence_ids": candidate["evidence_ids"],
    "reason": ",".join(sorted(e["id"] for e in request["evidences"])),
}
reply.update(json.loads(sys.argv[1]))
print(json.dumps(reply))
"""


def cli_reply(**overrides: object) -> CliResolverAdapter:
    return CliResolverAdapter(
        (sys.executable, "-c", CLI_SCRIPT, json.dumps(overrides)),
    )


def cli_code(code: str, timeout_s: float = 60.0) -> CliResolverAdapter:
    return CliResolverAdapter((sys.executable, "-c", code), timeout_s)


def test_cli_resolver_accepts_valid_answer() -> None:
    decision = cli_reply().resolve(zone("S"), EVIDENCES, {"S": 1})

    assert decision.status == "resolved"
    assert decision.chosen_candidate_id == "cand-A"
    assert decision.reason == "frame-A,frame-B,plan-S"
    assert run(zone("S"), resolver=cli_reply()).build.complete


@pytest.mark.parametrize(
    ("adapter", "expected"),
    [
        (cli_reply(chosen_candidate_id="cand-X"), "cand-X"),
        (cli_reply(evidence_ids=["frame-X"]), "frame-X"),
        (cli_reply(evidence_ids=["unrelated"]), "unrelated"),
        (cli_reply(evidence_ids=[]), "не подтверждён"),
        (cli_reply(evidence_ids="frame-A"), "схему"),
        (cli_reply(alternatives=["cand-X"]), "alternatives"),
        (cli_reply(status="maybe"), "схему"),
        (cli_reply(status="missing"), "схему"),
        (cli_reply(height_mm=2800), "схему"),
        (cli_code("print('{')"), "не JSON"),
        (cli_code("print('[]')"), "схему"),
        (cli_code("raise SystemExit(3)"), "кодом 3"),
        (cli_code("import time; time.sleep(30)", 0.3), "не ответил"),
        (CliResolverAdapter(("/nonexistent/resolver",)), "не выполнен"),
    ],
)
def test_cli_resolver_is_fail_closed(
    adapter: CliResolverAdapter, expected: str
) -> None:
    output = run(zone("S"), resolver=adapter)

    [item] = output.build.review_queue
    assert item.status == "error"
    assert expected in item.reason
    assert output.build.elements == ()
    assert not output.build.complete


def test_element_key_includes_project_building_and_storey() -> None:
    parts = ("project", "building", "level", "slab", "П-1")
    assert make_element_key(*parts) == "project:building:level:slab:П-1"
    for index in range(len(parts)):
        invalid = list(parts)
        invalid[index] = " "
        with pytest.raises(ValueError):
            make_element_key(*invalid)


def test_stable_global_id_is_valid_ifc_guid() -> None:
    first = stable_global_id("zone-S")

    assert first == stable_global_id("zone-S")
    assert first != stable_global_id("zone-T")
    assert len(first) == 22
    assert set(first) <= set(IFC_ALPHABET)
    assert first[0] in "0123"

    value = 0
    for char in first:
        value = value * 64 + IFC_ALPHABET.index(char)
    assert value < 2**128
    assert (value >> 76) & 0xF == 5  # версия UUID сохранилась при кодировании


def test_contracts_reject_invalid_values() -> None:
    sheet, _ = FakeExtractor().extract()
    assert sheet.dropped_curves == sheet.raster_images == 0
    with pytest.raises(ValueError, match="dropped_curves"):
        replace(sheet, dropped_curves=-1)
    with pytest.raises(ValueError, match="raster_images"):
        replace(sheet, raster_images=-1)
    evidence = EVIDENCES["plan-S"]
    with pytest.raises(ValueError, match="page"):
        replace(evidence, page=0)
    with pytest.raises(ValueError, match="bbox_pt"):
        replace(evidence, bbox_pt=(30.0, 20.0, 10.0, 40.0))
    with pytest.raises(ValueError, match="конечным"):
        replace(evidence, bbox_pt=(0.0, 0.0, math.inf, 1.0))
    with pytest.raises(ValueError, match="конечным"):
        Segment2D(math.nan, 0.0, 1.0, 1.0, "plan-S")
    with pytest.raises(ValueError, match="top_mm"):
        replace(FRAME_A, top_mm=-3000, thickness_mm=0)
    with pytest.raises(ValueError, match="thickness_mm"):
        replace(FRAME_A, thickness_mm=2700)
    with pytest.raises(ValueError, match="chosen_candidate_id"):
        ResolutionDecision("zone-S", "resolved", None, ("plan-S",), "нет выбора")
    with pytest.raises(ValueError, match="chosen_candidate_id"):
        ResolutionDecision("zone-S", "missing", "cand-A", ("plan-S",), "лишний выбор")
