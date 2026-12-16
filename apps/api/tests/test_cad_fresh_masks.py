"""Линейные маски CLI через проверку, публикацию и обе проекции. Только синтетика."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import monolith_handler as worker
from app.cad_worker.handler import CadError
from app.cad_worker.site_benchmark import benchmark
from app.contracts.cad_monolith import MonolithPageFile, MonolithPagesFile
from app.models import DocumentRevision
from app.services import cad_floor_joints, cad_mask_site, cad_monolith_estimates, cad_site_auto
from app.services.cad_monolith_regions import SheetRegionContext, check_plan_masks


def _fresh(page: int, first: int, count: int) -> MonolithPageFile:
    axes = {
        "x_pt": {"8/1": 60, "8/2": 75, "8/3": 90},
        "y_pt": {"8/A": 10, "8/B": 25, "8/C": 40},
        "rotation_deg": 90,
    }
    scale = {
        "status": "confirmed",
        "source": "axis_grid",
        "mm_per_pt": 100,
        "engine_status": "dimension_checks_passed",
    }
    outer = [(10, 10), (110, 10), (110, 100), (10, 100), (10, 10)]
    inner = [(20, 20), (22, 20), (22, 30), (20, 30), (20, 20)]
    column = [(35, 40), (40, 40), (40, 45), (35, 45), (35, 40)]
    floors = list(range(first, first + count))
    title = f"{first} этажа на отм. +{3 * first},000"
    if count > 1:
        title = f"{first}–{floors[-1]} этажей на отм. +{3 * first},000 … +{3 * floors[-1]},000"
    return MonolithPageFile.model_validate(
        {
            "page": page,
            "status": "ok",
            "axes": axes,
            "scale": scale,
            "sheet": {
                "kind": "combined",
                "mode": "vector_hatch",
                "title": f"План несущих конструкций {title}",
            },
            "elements": [
                {"id": kind, "class": kind, "polygons_pt": [part], "details": {"roi": 1}}
                for kind, part in (
                    ("slab", [outer, inner]),
                    ("slab_hole", [inner[::-1]]),
                    ("vertical", [column]),
                )
            ],
            "diagnostics": {
                "page_size_pt": [140, 120],
                "rotation": 0,
                "region_candidates": [
                    {
                        "roi": 1,
                        "bounds_norm": [0, 0, 0.9, 0.95],
                        "axes": axes,
                        "building_axes": {"8": axes},
                        "line_confirmed_marks": ["8/1", "8/2", "8/3", "8/A", "8/B", "8/C"],
                    }
                ],
                "view_scales": {"1.8": scale},
                "plan_evidence": {
                    "roi": 1,
                    "source": "table" if count > 1 else "plan",
                    "floors": floors,
                    "tops_mm": {str(n): n * 3000 for n in floors},
                    "thickness_mm": [200],
                    "labels_pt": [[60, 80, 80, 90]],
                    "line_rows": [
                        {
                            "top_mm": n * 3000,
                            "bounds_pt": [58, y, 82, y + 10],
                            "labels": [[n, [40, y, 55, y + 10]]],
                        }
                        for j, n in enumerate(floors)
                        for y in [68 - 12 * j]
                    ],
                },
            },
        }
    )


def _document(*pages: MonolithPageFile) -> MonolithPagesFile:
    return MonolithPagesFile(generator_version="synthetic", pages=list(pages))


def test_fresh_projection_survives_publication(tmp_path: Path) -> None:
    doc = _document(_fresh(2, 4, 3), _fresh(4, 7, 1))
    body = doc.model_dump(by_alias=True)
    body["source"] = {"pages": [2, 4], "pdf_sha256": "a" * 64}
    path = tmp_path / "monolith_pages.json"
    path.write_text(json.dumps(body))
    for page in doc.pages:
        original = page.model_copy(deep=True)
        original.diagnostics.view_scales.clear()
        original.diagnostics.region_candidates.clear()
        original.diagnostics.plan_evidence = None
        assert worker._line_pages(_document(original), {}) == {page.page: original}
        ctx = SheetRegionContext(page.page, [], [[0, 0, 1, 0.1]], [])
        assert not worker._line_pages(_document(original), {page.page: ctx})
        worker._check_line_view(page, original)
        original.elements[-1].details["outside"] = True
        with pytest.raises(CadError):
            worker._check_line_view(page, original)
        original.elements[-1].details.pop("outside")
        original.elements[-1].polygons_pt[0][0][2][0] += 1
        with pytest.raises(CadError):
            worker._check_line_view(page, original)
        assert check_plan_masks(page, None)[0]
        assert all(e.details["view"] == f"{page.page}.1" for e in page.elements)
    sha = worker._sync_auto_masks(tmp_path, doc)["sha256"]
    (tmp_path / "masks.json").write_bytes(path.read_bytes())
    (tmp_path / "case.json").write_text(json.dumps({"pdf": "a" * 64, "masks": sha}))
    report = benchmark(tmp_path, tmp_path / "out")
    assert (report["levels"], report["links"], report["reused_views"]) == (4, 3, 2)
    raw = json.loads((tmp_path / "out/raw.json").read_bytes())
    assert raw["levels"][2]["link"] == [7, 20800]
    assert all(not level["accepted"] for level in raw["levels"])
    assert raw["scales_mm_per_pt"] == {"2.1.8": 100, "4.1.8": 100}
    assert raw["levels"][0]["slabs_m"][0][0][0] == [11, -1]
    assert len(raw["levels"][0]["slabs_m"][0]) == 2
    assert doc.pages[0].diagnostics.rotation == 0


@pytest.mark.parametrize(
    "defect", ["row", "title", "incomplete", "hole", "axis", "outside", "roi", "label", "vertical"]
)
def test_ambiguous_line_view_rejected(defect: str) -> None:
    page = _fresh(3, 1, 3)
    region = page.diagnostics.region_candidates[0]
    ev = page.diagnostics.plan_evidence
    assert ev
    if defect == "row":
        ev.line_rows[1].labels = ev.line_rows[2].labels
    elif defect == "incomplete":
        ev.line_rows.pop(1)
    elif defect == "title":
        page.sheet.title = "План несущих конструкций 1 и 3 этажей на отм. +3,000 и +9,000"
    elif defect == "hole":
        page.elements[1].polygons_pt[0][0][1][0] += 1
    elif defect == "axis":
        region.line_confirmed_marks.pop()
    elif defect == "label":
        # Смещаем вырез под центр марки, сохраняя согласие обоих представлений.
        for ring in (page.elements[0].polygons_pt[0][1], page.elements[1].polygons_pt[0][0]):
            for pt in ring:
                pt[0] += 49
                pt[1] += 60
    elif defect == "vertical":
        page.diagnostics.vertical_classes["vertical"] = {"kind": "perimeter_review"}
    elif defect == "roi":
        region.bounds_norm[2] = 0.6
    else:
        page.elements[2].details["outside"] = True
    check_plan_masks(page, None)
    draft = cad_site_auto.build(_document(page), uuid4(), uuid4(), "b" * 64)
    assert not draft.scenes and set(draft.excluded) == {3}


@pytest.mark.parametrize("cause", ["intermediate", "axis_pair", "no_vertical"])
def test_preview_and_scene_hold_the_same_interval(cause: str) -> None:
    doc = _document(*[_fresh(i, i, 1) for i in range(1, 4)])
    if cause == "intermediate":
        special = _fresh(4, 4, 1)
        special.sheet.title = "Технический этаж на отм. +7,500"
        special.diagnostics.plan_evidence = None
        doc.pages.append(special)
    elif cause == "no_vertical":
        page = doc.pages[1]
        page.sheet.mode = "vector_fill"
        page.diagnostics.rotation = 90
        page.diagnostics.page_size_pt.reverse()
        page.elements.pop()
    else:
        # Каждый вид в 20 мм от опоры, но 40 мм между соседями.
        for page, offset in zip(doc.pages[1:], [0.2, -0.2], strict=True):
            view = page.diagnostics.region_candidates[0]
            for axes in (page.axes, view.axes, view.building_axes["8"]):
                assert axes
                axes.x_pt["8/3"] = 90 + offset
    for page in doc.pages:
        check_plan_masks(page, None)
    revision = DocumentRevision(
        id=uuid4(), document_id=uuid4(), source_filename="p.pdf", source_sha256="b" * 64
    )
    digest = "c" * 64
    draft = cad_site_auto.build(doc, revision.id, uuid4(), digest)
    rows, skipped, _ = cad_monolith_estimates.plan_rows(doc, {1, 2, 3, 4})
    preview = cad_mask_site.project_floors(doc, revision, digest, rows, skipped)
    assert preview
    assert [r.vertical_top_mm for r in preview.floors] == [5800, None, None]
    assert [r.vertical_top_mm for r in draft.scenes["8"].levels] == [5800, None, None]


async def test_prisms_do_not_restore_a_held_interval(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    page = _fresh(1, 1, 3)
    check_plan_masks(page, None)
    doc = _document(page)
    rows, skipped, _ = cad_monolith_estimates.plan_rows(doc, {1})
    revision = DocumentRevision(
        id=uuid4(), document_id=uuid4(), source_filename="p.pdf", source_sha256="b" * 64
    )
    preview = cad_mask_site.project_floors(doc, revision, "c" * 64, rows, skipped)
    assert preview
    preview.floors[1].vertical_top_mm = None
    result = await cad_floor_joints.automatic_prisms(db_session, preview)
    assert result and result.floors[0].gross_m3 == pytest.approx(0.7)
    assert result.floors[1].upper_view is None
    assert result.floors[1].gap_mm is result.floors[1].gross_m3 is None


def test_axis_supplement_cannot_move_a_grid() -> None:
    local = _fresh(1, 1, 1)
    view = local.diagnostics.region_candidates[0]
    view.building_axes.clear()
    names = view.line_confirmed_marks
    view.line_confirmed_marks = []
    checked = view.model_copy(deep=True, update={"line_confirmed_marks": names})
    page = MonolithPageFile.model_validate(
        {
            "page": 1,
            "sheet": {},
            "status": "ok",
            "diagnostics": {"view_fallback": "unassigned_grid", "axis_checks": [checked]},
        }
    )
    worker._check_view_scales(page, local)
    checked.bounds_norm[0] += 0.1
    with pytest.raises(CadError):
        worker._check_view_scales(page, local)
