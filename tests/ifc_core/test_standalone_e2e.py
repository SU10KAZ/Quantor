"""Встраивание без портала на синтетических листах и реальных файлах IFC4."""

import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import ifcopenshell
import pymupdf as fitz
import pytest

from tools.ifc_core import (
    CliResolverAdapter,
    DeterministicResolver,
    EvidenceRef,
    IfcOpenShellVerifier,
    PipelineOutput,
    ResolvedElement,
    StepIfcWriter,
    VerificationReport,
    explain_quantity,
    extract_pdf_page,
    render_crop_png,
    run_pdf,
    stable_global_id,
)
from tools.ifc_core._rv12_entities import RV12_ENTITIES

_new_pdf: Callable[[], fitz.Document] = fitz.open
_font: Callable[[str], fitz.Font] = fitz.Font
_LEVELS = ("+3,600", "+3,400")


def _draw_slab(
    page: fitz.Page,
    *,
    x: int = 20,
    segments: int = 4,
    opening: bool = False,
    mark: str = "Пм-1",
    levels: tuple[str, ...] = _LEVELS,
) -> None:
    # 400 × 300 pt при 10 мм/pt, сквозной вырез 100 × 100 pt.
    corners = [(x, 20), (x + 400, 20), (x + 400, 320), (x, 320), (x, 20)]
    for i, (a, b) in enumerate(pairwise(corners)):
        if i < segments - 4:
            mid = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            page.draw_line(a, mid)
            page.draw_line(mid, b)
        else:
            page.draw_line(a, b)
    if opening:
        page.draw_rect((x + 40, 100, x + 140, 200))
    if mark:
        insert_font: Callable[[str, None, bytes], int] = page.insert_font
        insert_font("Label", None, _font("helv").buffer)
        page.insert_text((x + 185, 120), mark, fontname="Label")
    for index, level in enumerate(levels):
        page.insert_text((x + 185, 150 + 25 * index), level)


def _drawing(
    path: Path,
    *,
    segments: int = 4,
    opening: bool = False,
    mark: str = "Пм-1",
    levels: tuple[str, ...] = _LEVELS,
    title: str = "R1",
) -> Path:
    with _new_pdf() as doc:
        page: fitz.Page = doc.new_page(width=440, height=340)
        _draw_slab(page, segments=segments, opening=opening, mark=mark, levels=levels)
        metadata: Callable[[dict[str, str]], None] = doc.set_metadata
        metadata({"title": title})
        doc.save(path)
    return path


def _run(pdf: Path, revision: str = "R1") -> PipelineOutput:
    return run_pdf(
        pdf,
        [0],
        revision,
        DeterministicResolver(),
        pdf.parent / "out",
        scale_mm_per_pt=10,
    )


def test_embedded_without_portal(tmp_path: Path) -> None:
    pdf = _drawing(tmp_path / "drawing.pdf")
    root = Path(__file__).resolve().parents[2]
    libraries = [
        Path(module.__file__).parent.parent
        for module in (fitz, ifcopenshell)
        if module.__file__
    ]
    script = """
import os, sys
from pathlib import Path
from tools.ifc_core import run_pdf, DeterministicResolver

assert 'apps/api' not in os.environ['PYTHONPATH']
out = run_pdf(Path(sys.argv[1]), [0], 'R1', DeterministicResolver(), Path.cwd(),
              scale_mm_per_pt=10)
assert out.build.complete, (out.build.review_queue, out.verification)
assert out.quantities[0].verified
assert not {'app', 'fastapi', 'sqlalchemy'} & {m.split('.')[0] for m in sys.modules}
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(pdf)],
        cwd=tmp_path,
        env={"PYTHONPATH": os.pathsep.join(map(str, [root, *libraries]))},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("segments", "opening", "volume"), [(4, False, 2.4), (5, True, 2.2), (8, True, 2.2)]
)
def test_reference_view_geometry(
    tmp_path: Path, segments: int, opening: bool, volume: float
) -> None:
    pdf = _drawing(tmp_path / "drawing.pdf", segments=segments, opening=opening)
    output = _run(pdf)
    assert output.build.complete, output.verification
    assert output.build.ifc_path
    model = ifcopenshell.open(output.build.ifc_path)
    assert (
        "ViewDefinition [ReferenceView_V1.2]"
        in model.header.file_description.description
    )
    assert {entity.is_a().upper() for entity in model} <= RV12_ENTITIES
    (slab,) = model.by_type("IfcSlab")
    (element,) = output.build.elements
    assert slab.GlobalId == element.global_id
    assert (element.bottom_mm, element.top_mm) == (3400, 3600)
    plan = element.plan_polygon_mm
    assert plan.outer == ((200, 3200), (4200, 3200), (4200, 200), (200, 200))
    assert len(plan.holes) == len(slab.HasOpenings) == int(opening)
    assert len(plan.evidence_ids) == segments + int(opening)
    report = output.verification
    assert isinstance(report, VerificationReport) and report.ok
    assert report.checked_elements == 1
    assert report.measured_volumes_m3[slab.GlobalId] == pytest.approx(volume)
    (line,) = output.quantities
    assert line.verified and line.complete
    assert line.net_volume_m3 == pytest.approx(volume)


def test_l_shaped_slab_keeps_long_arm_at_top_in_ifc(tmp_path: Path) -> None:
    pdf = tmp_path / "asymmetric.pdf"
    with _new_pdf() as doc:
        page: fitz.Page = doc.new_page(width=500, height=400)
        corners = [(10, 20), (410, 20), (410, 80), (90, 80), (90, 320), (10, 320)]
        for a, b in pairwise([*corners, corners[0]]):
            page.draw_line(a, b)
        page.insert_text((25, 50), "0.000 / +0.200")
        doc.save(pdf)
    result = _run(pdf)
    assert result.build.complete and result.build.ifc_path
    model = ifcopenshell.open(result.build.ifc_path)
    (curve,) = model.by_type("IfcIndexedPolyCurve")
    assert set(curve.Points.CoordList) == {
        (100, 3800),
        (4100, 3800),
        (4100, 3200),
        (900, 3200),
        (900, 800),
        (100, 800),
    }


def test_floor_levels_are_not_a_slab(tmp_path: Path) -> None:
    pdf = _drawing(tmp_path / "storeys.pdf", levels=("0.000", "+3.000"))
    result = _run(pdf)
    assert not result.build.complete and not result.build.elements
    assert result.build.ifc_path is None
    (item,) = result.build.review_queue
    assert item.status == "missing"
    assert {"0.000", "+3.000"} <= {
        result.evidences[key].source_text for key in item.evidence_ids
    }


@pytest.mark.parametrize("thickness", [200, 250])
def test_explicit_thickness_filters_pairs(tmp_path: Path, thickness: int) -> None:
    note = f"h={thickness}"
    pdf = _drawing(tmp_path / "thickness.pdf", levels=("0.000", "+0.200", note))
    result = _run(pdf)
    if thickness == 200:
        assert result.build.complete
        (element,) = result.build.elements
        assert (element.bottom_mm, element.top_mm) == (0, 200)
        ids = element.evidence_ids
    else:
        assert not result.build.complete and not result.build.elements
        (item,) = result.build.review_queue
        ids = item.evidence_ids
    assert note in {result.evidences[key].source_text for key in ids}


def test_thickness_is_scoped_to_mark_and_limited(tmp_path: Path) -> None:
    pdf = tmp_path / "marks.pdf"
    with _new_pdf() as doc:
        page: fitz.Page = doc.new_page(width=880, height=340)
        _draw_slab(page, mark="П-1 h=200")
        _draw_slab(page, x=460, mark="П-2 h=300", levels=("0.000", "+0.300"))
        doc.save(pdf)
    assert _run(pdf).build.complete
    result = run_pdf(
        pdf, [0], "R1", DeterministicResolver(), tmp_path, max_slab_thickness_mm=200
    )
    (slab,) = result.build.elements
    assert slab.mark == "П-1"
    (item,) = result.build.review_queue
    assert item.element_key == "slab:П-2" and not result.build.complete


@pytest.mark.parametrize("with_text", [False, True])
def test_unaccounted_second_sheet_blocks_completion(
    tmp_path: Path, with_text: bool
) -> None:
    pdf = tmp_path / "sheets.pdf"
    with _new_pdf() as doc:
        _draw_slab(doc.new_page(width=440, height=340))
        page: fitz.Page = doc.new_page()
        if with_text:
            page.insert_text((40, 30), "unrelated")
        doc.save(pdf)
    result = run_pdf(pdf, [0, 1], "R1", DeterministicResolver(), tmp_path)
    assert not result.build.complete and len(result.build.elements) == 1
    (line,) = result.quantities
    assert line.verified and not line.complete
    (item,) = result.build.review_queue
    digest = next(iter(result.evidences.values())).document_sha256
    assert item.element_key == f"sheet:{digest[:12]}:2"
    assert item.status == "missing" and item.evidence_ids == ()
    assert item.reason == "Лист не учтён: не найдено кандидатов или связанных отметок"


@pytest.mark.parametrize("raster", [False, True])
def test_sheet_with_unprocessed_media_is_incomplete(
    tmp_path: Path, raster: bool
) -> None:
    pdf = tmp_path / "media.pdf"
    with _new_pdf() as doc:
        page: fitz.Page = doc.new_page(width=440, height=340)
        _draw_slab(page)
        if raster:
            insert_image: Callable[..., int] = page.insert_image
            insert_image((40, 50, 60, 70), stream=b"P6\n1 1\n255\n\x00\x00\x00")
        else:
            page.draw_bezier((40, 50), (60, 70), (80, 20), (100, 40))
        doc.save(pdf)
    sheet = extract_pdf_page(pdf)
    assert sheet.dropped_curves == int(not raster)
    assert sheet.raster_images == int(raster)
    result = _run(pdf)
    assert not result.build.complete and len(result.build.elements) == 1
    (item,) = result.build.review_queue
    assert item.element_key == f"sheet:{sheet.document_sha256[:12]}:1:media"
    assert item.status == "error" and item.evidence_ids == ()


def test_frame_does_not_swallow_slab_or_promote_its_hole(tmp_path: Path) -> None:
    pdf = tmp_path / "frame.pdf"
    with _new_pdf() as doc:
        page: fitz.Page = doc.new_page(width=440, height=340)
        page.draw_rect((0, 17, 440, 323))  # Ровно 90% площади листа.
        _draw_slab(page, opening=True)
        doc.save(pdf)
    result = _run(pdf)
    assert result.build.complete
    (slab,) = result.build.elements
    assert len(slab.plan_polygon_mm.holes) == 1
    assert result.quantities[0].net_volume_m3 == pytest.approx(2.2)


def test_distant_label_is_not_used_by_default(tmp_path: Path) -> None:
    pdf = tmp_path / "far.pdf"
    with _new_pdf() as doc:
        page: fitz.Page = doc.new_page(width=1200, height=340)
        page.draw_rect((20, 20, 120, 100))
        insert_font: Callable[[str, None, bytes], int] = page.insert_font
        insert_font("Label", None, _font("helv").buffer)
        page.insert_text((800, 50), "П-1", fontname="Label")
        page.insert_text((800, 80), "0.000 / +0.200")
        doc.save(pdf)
    result = _run(pdf)
    assert not result.build.complete and not result.build.elements
    (item,) = result.build.review_queue
    assert item.element_key == "slab:1:1"
    extended = run_pdf(
        pdf, [0], "R1", DeterministicResolver(), tmp_path, max_label_distance_pt=800
    )
    assert extended.build.complete and extended.build.elements[0].mark == "П-1"


def test_project_key_separates_identical_marks(tmp_path: Path) -> None:
    pdf = _drawing(tmp_path / "shared.pdf")
    ids = set()
    for project in ("p1", "p2"):
        result = run_pdf(
            pdf,
            [0],
            "R1",
            DeterministicResolver(),
            tmp_path,
            project_key=project,
            element_key_prefix="floor",
        )
        assert result.build.complete and result.build.ifc_path
        (slab,) = result.build.elements
        assert slab.element_key == f"{project}:floor:ПМ-1"
        (written,) = ifcopenshell.open(result.build.ifc_path).by_type("IfcSlab")
        assert written.GlobalId == slab.global_id
        ids.add(slab.global_id)
    assert len(ids) == 2


@pytest.mark.parametrize("second", ["П-2", "Пм-1"])
def test_marks_and_shared_level_on_selected_page(tmp_path: Path, second: str) -> None:
    pdf = tmp_path / "plans.pdf"
    with _new_pdf() as doc:
        _draw_slab(doc.new_page(width=440, height=340), mark="П-3")
        page: fitz.Page = doc.new_page(width=880, height=340)
        _draw_slab(page)
        _draw_slab(page, x=460, mark=second, levels=("+3,400", "+3,700"))
        doc.save(pdf)
    output = run_pdf(
        pdf, [1], "R1", DeterministicResolver(), tmp_path, scale_mm_per_pt=10
    )
    assert {e.page for e in output.evidences.values()} == {2}
    if second == "Пм-1":
        assert not output.build.complete and not output.quantities
        assert [item.status for item in output.build.review_queue] == ["conflict"] * 2
        return
    assert output.build.complete, output.build.review_queue
    assert [(e.mark, e.bottom_mm, e.top_mm) for e in output.build.elements] == [
        ("Пм-1", 3400, 3600),
        ("П-2", 3400, 3700),
    ]
    first_line, second_line = output.quantities
    assert set(first_line.evidence_ids).isdisjoint(second_line.evidence_ids)
    assert [q.net_volume_m3 for q in output.quantities] == pytest.approx([2.4, 3.6])


@pytest.mark.parametrize("mark", ["Пм-1", ""])
def test_global_id_across_revisions(tmp_path: Path, mark: str) -> None:
    pdf = _drawing(tmp_path / "first.pdf", mark=mark)
    first = _run(pdf)
    repeat = _run(pdf)
    updated = _drawing(tmp_path / "updated.pdf", title="R2", mark=mark)
    revised = _run(updated, "R2")
    assert first.build == repeat.build
    assert first.build.build_id != revised.build.build_id
    assert (
        next(iter(first.evidences.values())).document_sha256
        != next(iter(revised.evidences.values())).document_sha256
    )
    (element,) = first.build.elements
    gid = element.global_id
    assert len(gid) == 22 and gid == stable_global_id(element.element_key)
    assert element.mark == (mark or element.element_key)
    for output in first, repeat, revised:
        assert output.build.complete
        assert output.build.elements[0].global_id == gid
        assert output.build.ifc_path
        assert (
            ifcopenshell.open(output.build.ifc_path).by_type("IfcSlab")[0].GlobalId
            == gid
        )


def test_explanation_and_crop(tmp_path: Path) -> None:
    pdf = _drawing(tmp_path / "drawing.pdf")
    output = _run(pdf)
    (line,) = output.quantities
    text = explain_quantity(line.line_id, output)
    assert line.formula in text and "12.000000 м² × 0.200 м" in text
    assert f"GlobalId {line.global_id}" in text and "3400..3600 мм" in text
    sources = [output.evidences[key] for key in line.evidence_ids]
    assert all(isinstance(e, EvidenceRef) and e.id in text for e in sources)
    assert {e.source_text for e in sources} == {None, "Пм-1", *_LEVELS}
    label = next(e for e in sources if e.source_text == "Пм-1")
    png = render_crop_png(pdf, label.page - 1, label.bbox_pt)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    decode: Callable[[bytes], fitz.Pixmap] = fitz.Pixmap
    crop = decode(png)
    assert crop.width > 0 and crop.height > 0


@pytest.mark.parametrize(
    ("levels", "status"),
    [
        ((), "missing"),
        (("+3,600",), "missing"),
        (("+3,600", "+3.600"), "missing"),
        ((*_LEVELS, "+3,800"), "ambiguous"),
    ],
)
def test_missing_or_conflicting_levels(
    tmp_path: Path, levels: tuple[str, ...], status: str
) -> None:
    output = _run(_drawing(tmp_path / "drawing.pdf", levels=levels))
    (item,) = output.build.review_queue
    assert item.status == status
    assert len(item.alternatives) == (3 if status == "ambiguous" else 0)
    assert set(levels) <= {
        output.evidences[key].source_text for key in item.evidence_ids
    }
    assert not output.build.complete
    assert output.build.ifc_path is None and output.verification is None
    assert not output.quantities


@pytest.mark.parametrize("move", [False, True])
def test_tampered_geometry_has_valid_hash_but_is_unverified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: bool
) -> None:
    write = StepIfcWriter.write

    def tamper(
        self: StepIfcWriter, elements: Sequence[ResolvedElement], build_id: str
    ) -> tuple[str, str]:
        (element,) = elements
        polygon = element.plan_polygon_mm
        shifted = tuple((x + 100, y) for x, y in polygon.holes[0])
        altered = replace(polygon, holes=(shifted,) if move else ())
        return write(self, [replace(element, plan_polygon_mm=altered)], build_id)

    monkeypatch.setattr(StepIfcWriter, "write", tamper)
    output = _run(_drawing(tmp_path / "drawing.pdf", opening=True))
    report = output.verification
    assert report and not report.ok and report.ifc_sha256 == output.build.ifc_sha256
    assert report.checked_elements == 1
    (line,) = output.quantities
    assert report.measured_volumes_m3[line.global_id] == pytest.approx(
        2.2 if move else 2.4
    )
    issue = "профиль" if move else "сквозных"
    assert any(issue in message for message in report.issues)
    assert not output.build.complete and not line.verified and not line.complete


def test_wrong_hash_stops_before_mesh_read(tmp_path: Path) -> None:
    build = _run(_drawing(tmp_path / "drawing.pdf")).build
    assert build.ifc_path and build.ifc_sha256
    with Path(build.ifc_path).open("ab") as stream:
        stream.write(b"\n")
    report = IfcOpenShellVerifier().verify(
        build.ifc_path, build.ifc_sha256, build.elements
    )
    assert not report.ok and report.ifc_sha256 != build.ifc_sha256
    assert report.checked_elements == 0 and not report.measured_volumes_m3
    assert "SHA-256" in report.issues[0]


def test_adapters_preserve_supplied_global_id(tmp_path: Path) -> None:
    (element,) = _run(_drawing(tmp_path / "drawing.pdf")).build.elements
    supplied = replace(element, global_id="1PYAAAAAAAAAAAAAAAAAAA")
    writer = StepIfcWriter(tmp_path)
    path, digest = writer.write([supplied], "custom")
    report = IfcOpenShellVerifier().verify(path, digest, [supplied])
    assert report.ok and set(report.measured_volumes_m3) == {supplied.global_id}
    assert ifcopenshell.open(path).by_type("IfcSlab")[0].GlobalId == supplied.global_id
    with pytest.raises(ValueError, match="build_id"):
        writer.write([supplied], "../other")


def test_cli_resolver_round_trip(tmp_path: Path) -> None:
    pdf = _drawing(tmp_path / "drawing.pdf")
    script = """
import json, sys
request = json.load(sys.stdin)
element = request["element"]
pair, = request["elevation_candidates"]
assert pair["thickness_mm"] == pair["top_mm"] - pair["bottom_mm"] == 200
assert pair["mark"] == element["mark"]
assert set(pair["evidence_ids"]) <= {e["id"] for e in request["evidences"]}
print(json.dumps({
    "element_key": element["element_key"], "status": "resolved",
    "chosen_candidate_id": pair["id"], "evidence_ids": pair["evidence_ids"],
    "reason": "CLI",
}))
"""
    resolver = CliResolverAdapter((sys.executable, "-c", script))
    output = run_pdf(
        pdf,
        [0],
        "R1",
        resolver,
        tmp_path,
        scale_mm_per_pt=10,
        element_key_prefix="pilot",
        build_id="external",
        view_definition="CoordinationView",
    )
    assert output.build.complete, output.build.review_queue
    (element,) = output.build.elements
    assert element.decision.reason == "CLI" and element.element_key == "pilot:ПМ-1"
    assert output.quantities[0].verified
    assert output.quantities[0].net_volume_m3 == pytest.approx(2.4)
    path = tmp_path / "external.ifc"
    assert output.build.ifc_path == str(path)
    assert "ViewDefinition [CoordinationView]" in path.read_text(encoding="ascii")
