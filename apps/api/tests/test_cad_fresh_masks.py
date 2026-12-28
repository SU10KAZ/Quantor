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
from app.contracts.cad_monolith import (
    MonolithDepthGroup,
    MonolithElementFile,
    MonolithOpeningReview,
    MonolithPageFile,
    MonolithPagesFile,
    MonolithStairPair,
)
from app.models import DocumentRevision
from app.services import (
    cad_floor_contact,
    cad_floor_joints,
    cad_mask_site,
    cad_monolith_estimates,
    cad_site_auto,
    cad_site_passport,
    cad_slab_preview,
    cad_stairs,
    cad_volume_assembly,
)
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


def _control_grid(page: MonolithPageFile) -> None:
    region = page.diagnostics.region_candidates[0]
    for axes in (page.axes, region.axes, region.building_axes["8"]):
        assert axes
        axes.x_pt["8/4"] = 105
        axes.y_pt["8/D"] = 55
    region.line_confirmed_marks.extend(["8/4", "8/D"])


def test_plain_grid_requires_identity_and_control_axes() -> None:
    ref = _fresh(1, 1, 1)
    _control_grid(ref)
    other = _fresh(2, 2, 1)
    _control_grid(other)
    diag = other.diagnostics
    diag.view_fallback = "unassigned_grid"
    local = diag.region_candidates.pop()
    diag.axis_checks = [local]
    local.building_axes.clear()
    diag.view_scales.clear()
    for axes in (local.axes, other.axes):
        assert axes
        axes.x_pt = {n[2:]: x + 3 for n, x in axes.x_pt.items()}
        axes.y_pt = {n[2:]: y for n, y in axes.y_pt.items()}
    local.line_confirmed_marks = [n[2:] for n in local.line_confirmed_marks]

    def passport() -> cad_site_passport.Plan:
        return cad_site_passport.collect(_document(ref, other), uuid4(), "b" * 64, ()).plans[2]

    assert not passport().grids
    other.sheet.title = "План 2 этажа корпуса № 8"
    assert not passport().grids and passport().disputed_grid == "8"
    other.sheet.title = "Корпус 8. Технический этаж на отм. +6,000"
    assert passport().grid_anchors == [1] and passport().grids == ["8"]
    assert cad_site_passport.collect(_document(ref, other), uuid4(), "b" * 64, ()).intermediate(
        "8", 5000, 7000
    ) == [2]
    for title in ("Корпус №8 и 9", "Корпус 8, 9", "Корпус 8.1", "Корпус 8 секция 3"):
        other.sheet.title = title
        assert not passport().grids
    other.sheet.title = "Корпус 8"
    ref.sheet.title = "Корпус 9"
    assert not passport().grids
    ref.sheet.title = "Корпус 8"
    assert diag.view_fallback == "unassigned_grid" and not local.building_axes
    assert local.axes and other.axes
    other.axes.x_pt["4"] = local.axes.x_pt["4"] = 108.26
    assert not passport().grids


@pytest.mark.parametrize("reverse", [True, False])
def test_plain_grid_checks_each_span_and_all_sheets(reverse: bool) -> None:
    pages = [_fresh(i, i, 1) for i in range(1, 5)]
    for p in pages:
        _control_grid(p)
        if p.page <= 2:
            continue
        p.sheet.title = f"План конструкций {p.page} этажа корпуса № 8"
        diag = p.diagnostics
        diag.view_fallback = "unassigned_grid"
        local = diag.region_candidates.pop()
        diag.axis_checks = [local]
        local.building_axes.clear()
        diag.view_scales.clear()
        for axes in (local.axes, p.axes):
            assert axes
            axes.x_pt = {n[2:]: x + p.page for n, x in axes.x_pt.items()}
            axes.y_pt = {n[2:]: y for n, y in axes.y_pt.items()}
        local.line_confirmed_marks = [n[2:] for n in local.line_confirmed_marks]

    def passport() -> cad_site_passport.Passport:
        doc = _document(*(pages[::-1] if reverse else pages))
        return cad_site_passport.collect(doc, uuid4(), "b" * 64, ())

    assert all(passport().plans[i].grid_anchors == [1, 2] for i in (3, 4))
    for title in ("План 4 этажа корпуса № 8 и № 9", "План 4 этажа корпуса № 8.1"):
        pages[3].sheet.title = title
        assert not passport().plans[4].grids
    pages[3].sheet.title = "Корпус 8. Технический этаж на отм. +6,000"
    for axes in (pages[2].axes, pages[2].diagnostics.axis_checks[0].axes):
        assert axes
        axes.x_pt["2"] += 0.2
        axes.x_pt["3"] -= 0.2
    # Каждая ось в пределах 20 мм от опоры, но один пролёт короче на 40 мм.
    disputed = passport()
    assert all(not disputed.plans[i].grids for i in (3, 4))
    assert disputed.intermediate("8", 5000, 7000) == [4]
    for axes in (pages[2].axes, pages[2].diagnostics.axis_checks[0].axes):
        assert axes
        axes.x_pt["3"] += 0.2
    assert passport().plans[3].grids == ["8"]
    for axes in (pages[3].axes, pages[3].diagnostics.axis_checks[0].axes):
        assert axes
        axes.x_pt["2"] -= 0.2
    result = passport()
    assert all(not result.plans[i].grids and result.plans[i].grid_hold for i in (3, 4))
    assert result.intermediate("8", 5000, 7000) == [4]
    assert not result.intermediate("9", 5000, 7000)


def test_multiple_columns_must_agree_and_never_share_a_row() -> None:
    page = _fresh(1, 3, 1)
    ev = page.diagnostics.plan_evidence
    assert ev and check_plan_masks(page, None)[0]
    ev.labels_pt.append((80, 80, 100, 90))
    for i, bounds in enumerate(ev.labels_pt):
        mark = {"top_mm": 9000, "bounds_pt": [58 + 20 * i, 68, 82 + 20 * i, 78]}
        ev.depth_groups.append(
            MonolithDepthGroup.model_validate(
                {
                    "bounds_pt": bounds,
                    "thickness_mm": 200,
                    "owners": ["slab"],
                    "rows": [{**mark, "labels": []}],
                    "nearby": [mark],
                }
            )
        )
    ev.line_rows = []
    assert len(cad_monolith_estimates.plan_rows(_document(page), {1})[0]) == 1
    second = ev.depth_groups[1]
    second.nearby[0].top_mm += 10
    assert not cad_monolith_estimates.plan_rows(_document(page), {1})[0]
    second.nearby[0].top_mm -= 10
    second.owners.append("stairs")
    assert not cad_monolith_estimates.plan_rows(_document(page), {1})[0]
    second.owners.pop()
    second.bounds_pt = ev.labels_pt[1] = (65, 80, 82, 90)
    second.rows = ev.depth_groups[0].rows
    second.nearby = ev.depth_groups[0].nearby
    assert not cad_monolith_estimates.plan_rows(_document(page), {1})[0]


def _volume(
    floor: int,
    delta: float = 0,
    *,
    grid: str = "8",
    shift: float = 0,
    count: int = 1,
    inner: float = 0,
) -> cad_volume_assembly.Volume:
    page = _fresh(1, floor, count)
    _control_grid(page)
    region = page.diagnostics.region_candidates[0]
    for axes in (page.axes, region.axes, region.building_axes["8"]):
        assert axes
        axes.x_pt["8/4"] += delta
        axes.x_pt["8/2"] += inner
        axes.x_pt["8/3"] -= inner
        axes.x_pt = {grid + n[1:]: x + shift for n, x in axes.x_pt.items()}
        axes.y_pt = {grid + n[1:]: y for n, y in axes.y_pt.items()}
    region.building_axes = {grid: region.building_axes["8"]}
    region.line_confirmed_marks = [grid + n[1:] for n in region.line_confirmed_marks]
    page.diagnostics.view_scales = {f"1.{grid}": page.diagnostics.view_scales["1.8"]}
    assert check_plan_masks(page, None)[0]
    doc = _document(page)
    revision = DocumentRevision(
        id=uuid4(), document_id=uuid4(), source_filename="p.pdf", source_sha256=uuid4().hex * 2
    )
    digest, job = uuid4().hex * 2, uuid4()
    rows, skipped, _ = cad_monolith_estimates.plan_rows(doc, {1})
    preview = cad_mask_site.project_floors(doc, revision, digest, rows, skipped)
    draft = cad_site_auto.build(doc, revision.id, job, digest)
    assert preview and draft.scenes
    return cad_volume_assembly.Volume(job, preview, {1: page}, draft)


@pytest.mark.parametrize("inner", [0.125, 0.126, 0.2, -0.2])
def test_volume_checks_opposing_axis_errors_in_each_span(inner: float) -> None:
    low, high = _volume(2), _volume(3, shift=2, inner=inner)
    other = [_volume(f, grid="9") for f in (2, 3)]
    for pair in ([low, high], [high, low]):
        scenes, holds = cad_volume_assembly.assemble([*pair, *other])
        if inner == 0.125:  # 100 мм/pt, ровно 25 мм допуска на пролёт.
            assert not holds and [s.grid for s in scenes] == ["8", "9"]
            assert scenes[0].levels[0].vertical_top_mm == 8800
        else:
            assert [s.grid for s in scenes] == ["9"] and set(holds) == {"8"}
            assert "пролёты" in holds["8"]


def test_volume_checks_span_between_two_non_reference_views() -> None:
    # Оба пролёта отличаются от опорного на 20 мм, друг от друга на 40 мм.
    volumes = [_volume(2), _volume(3, inner=0.1), _volume(4, inner=-0.1)]
    scenes, holds = cad_volume_assembly.assemble(volumes)
    assert not scenes and "пролёты" in holds["8"]


def test_volume_projection_keeps_independent_grids_and_pdf_origins() -> None:
    low, high = _volume(2), _volume(3, shift=2)
    other = [_volume(f, grid="9") for f in (2, 3)]
    scenes, holds = cad_volume_assembly.assemble([*other, high, low])
    assert not holds and [s.grid for s in scenes] == ["8", "9"]
    first, second = scenes
    assert not first.views.keys() & second.views.keys()
    view = first.views[first.levels[1].view]
    assert view.job_id == high.job and view.offset_mm == pytest.approx((200, 0))
    x, y = view.geometry.slabs_m[0][0][0]
    assert (x, y) == pytest.approx((11.2, -1))
    assert view.pdf_turn == -90
    u = (1000 * x - view.offset_mm[0]) / view.mm_per_pt
    v = (view.offset_mm[1] - 1000 * y) / view.mm_per_pt
    assert (v, view.size_pt[0] - u) == pytest.approx((10, 10))
    high.draft.scenes["8"].levels[0].thickness_mm = 250
    scenes, holds = cad_volume_assembly.assemble([low, high, *other])
    assert [s.grid for s in scenes] == ["9"] and set(holds) == {"8"}


@pytest.mark.parametrize(
    "defect",
    [
        "floor",
        "index",
        "depth",
        "excluded",
        "digest",
        "missing",
        "page",
        "source",
        "hold",
        "mark",
        "title",
        "origin",
    ],
)
def test_volume_checks_local_source_before_reprojection(defect: str) -> None:
    low, high = _volume(2), _volume(3)
    assert low.preview
    plan = low.draft.passport.plans[1]
    if defect == "floor":
        plan.floors = [4]
    elif defect == "index":
        low.draft.passport.grids["8"].plans[2] = [4]
    elif defect == "depth":
        plan.thickness_mm = [220]
    elif defect == "mark":
        plan.marks_mm = [3100]
    elif defect == "title":
        plan.title = "План 1 этажа на отм. +3,100"
    elif defect == "origin":
        low.preview.floors[0].level_source = "table"
    elif defect == "excluded":
        plan.excluded = "Конфликт паспорта"
    elif defect == "digest":
        low.preview.snapshot_sha256 = "0" * 64
    elif defect == "missing":
        low.pages.clear()
    elif defect == "page":
        low.pages[1].page = 3
    elif defect == "source":
        # Обе проекции согласны друг с другом, но контур исходного листа уже другой.
        low.pages[1].elements[-1].polygons_pt[0][0][2][0] += 2
    else:
        low.preview.floors[0].contact_hold = "Нет контакта"
    other = [_volume(f, grid="9") for f in (2, 3)]
    scenes, holds = cad_volume_assembly.assemble([low, high, *other])
    assert [s.grid for s in scenes] == ["9"] and set(holds) == {"8"}
    assert low.preview.floors[0].vertical_top_mm is None


def test_volume_checks_interior_floors_against_table_with_abbreviated_title() -> None:
    low, high = _volume(2, count=3), _volume(5)
    assert low.preview and low.draft.passport.plans[1].marks_mm == [6000, 12000]
    scenes, holds = cad_volume_assembly.assemble([low, high])
    assert not holds and [r.floor for r in scenes[0].levels] == [2, 3, 4, 5]
    assert scenes[0].levels[2].vertical_top_mm == 14800
    low.preview.floors[1].level_source = "plan"
    assert not cad_volume_assembly.assemble([low, high])[0]


def test_different_publications_can_have_the_same_local_page() -> None:
    lower, upper = _volume(2), _volume(3)
    scenes, holds = cad_volume_assembly.assemble([upper, lower])
    assert not holds and len(scenes) == 1
    scene = scenes[0]
    assert [r.vertical_top_mm for r in scene.levels] == [8800, None]
    assert len(scene.views) == 2 and all(v.view == "1.1" for v in scene.views.values())
    assert lower.preview and lower.preview.floors[0].vertical_top_mm is None
    assert not cad_volume_assembly.assemble([lower, _volume(2)])[0]
    assert not cad_volume_assembly.assemble([lower, _volume(4)])[0]
    assert not cad_volume_assembly.assemble([lower, _volume(3, 0.26)])[0]
    extra = _volume(6)
    special = extra.draft.passport.plans[1]
    special.special = ["technical"]
    special.marks_mm = [7500]
    assert not cad_volume_assembly.assemble([lower, upper, extra])[0]
    upper.draft.scenes["8"].views["1.1"].slabs_m.clear()
    assert not cad_volume_assembly.assemble([lower, upper])[0]
    other = _volume(3)
    other.draft.scenes["8"].job_id = uuid4()
    assert not cad_volume_assembly.assemble([lower, other])[0]
    other = _volume(3)
    other.draft.passport.grids["8"].declared = [3]
    lower.draft.passport.grids["8"].declared = [4]
    assert not cad_volume_assembly.assemble([lower, other])[0]


def test_selector_binds_identity_and_rejects_duplicate_or_invalid_pages(tmp_path: Path) -> None:
    path = tmp_path / "selection.json"
    data = {
        "schema": "cad_monolith.selection.v1",
        "generator_version": "v",
        "pdf_sha256": "a",
        "params_sha256": "b",
        "pages": [1, 4],
    }
    path.write_text(json.dumps(data))
    assert worker._selected_plans(path, "a", "b", "v") == [1, 4]
    for change in (
        {"pdf_sha256": "x"},
        {"params_sha256": "x"},
        {"pages": [1, 1]},
        {"pages": [True]},
        {"pages": [4, 1]},
        {"pages": [0]},
    ):
        path.write_text(json.dumps({**data, **change}))
        with pytest.raises(CadError):
            worker._selected_plans(path, "a", "b", "v")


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


def _stair_page() -> MonolithPageFile:
    page = _fresh(1, 2, 2)
    page.elements.append(
        MonolithElementFile(
            id="steps",
            element_class="stairs",
            details={"roi": 1},
            polygons_pt=[[[[65, 30], [77, 30], [77, 57], [65, 57], [65, 30]]]],
        )
    )
    page.diagnostics.opening_reviews.append(
        MonolithOpeningReview(
            kind="stairs",
            strong_sides=0,
            witnesses=2,
            ring_pt=[(50, 30), (77, 30), (77, 57), (50, 57), (50, 30)],
        )
    )
    page.diagnostics.stair_pairs.append(
        MonolithStairPair(
            axis=1,
            lower_span_pt=(50, 62),
            upper_span_pt=(65, 77),
            lower_pt=list(range(57, 29, -3)),
            upper_pt=list(range(30, 58, 3)),
            inferred=[3, 4],
            back_pt=18,
        )
    )
    assert check_plan_masks(page, None)[0]
    return page


@pytest.mark.parametrize("transpose", [False, True])
def test_stair_needs_its_own_run_and_review_zone(transpose: bool) -> None:
    page = _stair_page()
    diag = page.diagnostics
    pair = diag.stair_pairs[0]
    zone = diag.opening_reviews[0]
    run = page.elements[-1]
    ring = run.polygons_pt[0][0]
    if transpose:
        pair.axis = 0
        zone.ring_pt = [(y, x) for x, y in zone.ring_pt]
        for point in ring:
            point.reverse()
    assert cad_stairs._bound_pairs(page) == [pair]
    zone.stair_hold = "count"
    assert not cad_stairs._bound_pairs(page)
    zone.stair_hold = None
    diag.opening_reviews.append(zone.model_copy())
    assert not cad_stairs._bound_pairs(page)
    diag.opening_reviews.pop()
    run.details["view"] = "2.1"
    assert not cad_stairs._bound_pairs(page)
    run.details["view"] = "1.1"
    other = run.model_copy(deep=True)
    other.id = "nearby"
    page.elements.append(other)
    assert not cad_stairs._bound_pairs(page)
    for point in other.polygons_pt[0][0]:
        point[1 - pair.axis] += 5
    assert cad_stairs._bound_pairs(page) == [pair]
    run.details["vertical_overlap"] = True
    assert not cad_stairs._bound_pairs(page)
    run.details["vertical_overlap"] = False
    # Конец исходного ряда между ступенями; поперечные границы совпадают.
    for point in ring:
        if point[pair.axis] == 57:
            point[pair.axis] = 56
    assert not cad_stairs._bound_pairs(page)


async def test_stair_uses_grid_rotation_and_linked_slab_tops(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    page = _stair_page()
    doc = _document(page)
    revision = DocumentRevision(
        id=uuid4(), document_id=uuid4(), source_filename="p.pdf", source_sha256="b" * 64
    )
    rows, skipped, _ = cad_monolith_estimates.plan_rows(doc, {1})
    preview = cad_mask_site.project_floors(doc, revision, "c" * 64, rows, skipped)
    assert preview
    await cad_floor_contact.check(db_session, preview)
    (stair,) = preview.stairs
    assert (stair.floor, stair.top_mm, stair.accepted) == (2, 9000, False)
    assert stair.lower_m[0][0] == pytest.approx((6.3, -5))
    assert stair.upper_m[-1][1] == pytest.approx((6.3, -7.7))
    assert stair.landing_m[-1] == pytest.approx((10.2, -5))
    assert preview.floors[0].vertical_top_mm == 8800
    preview.shapes_m["1.1"][0].append(preview.verticals_m["1.1"][0].polygons_m[0][0][::-1])
    await cad_floor_contact.check(db_session, preview)
    assert not preview.stairs and preview.floors[0].contact_hold


def test_rebuild_does_not_restore_held_or_orphaned_interval() -> None:
    scenes, _ = cad_volume_assembly.assemble([_volume(f) for f in (2, 3, 4)])
    low, middle, _ = scenes[0].levels
    low.contact_hold = "Нет контакта"
    low.vertical_top_mm = None
    assert middle.vertical_top_mm is not None
    result = cad_slab_preview.floor_preview(
        DocumentRevision(
            id=uuid4(), document_id=uuid4(), source_filename="p.pdf", source_sha256="b" * 64
        ),
        "c" * 64,
        "d" * 64,
        [middle, low],
        {},
        {},
        {},
    )
    assert [r.vertical_top_mm for r in result.floors] == [None, None]
    assert result.floors[0].contact_hold == "Нет контакта"


async def test_contact_requires_unique_positive_interval(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    scenes, _ = cad_volume_assembly.assemble([_volume(2), _volume(3)])
    for defect in ("last", "zero", "reverse", "upper_copy", "lower_copy", "held"):
        trial = scenes[0].model_copy(deep=True)
        low, high = trial.levels
        if defect == "last":
            trial.levels.pop()
        elif defect in ("zero", "reverse"):
            low.vertical_top_mm = low.top_mm - int(defect == "reverse")
            high.top_mm = low.vertical_top_mm + high.thickness_mm
        elif defect == "held":
            low.contact_hold = "Прежний отказ"
        else:
            trial.levels.append((high if defect == "upper_copy" else low).model_copy())
        await cad_floor_contact.check(db_session, trial)
        assert all(r.vertical_top_mm is None for r in trial.levels), defect
        assert low.contact_hold
        if defect == "held":
            assert low.contact_hold == "Прежний отказ"
    await cad_floor_contact.check(db_session, scenes[0])
    assert scenes[0].levels[0].vertical_top_mm == 8800


async def test_contact_on_both_plates_including_holes(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    scenes, holds = cad_volume_assembly.assemble([_volume(f) for f in (2, 3, 4)])
    assert not holds
    (scene,) = scenes
    low, middle, high = scene.levels
    upper = scene.views[middle.view].geometry
    lower = scene.views[low.view].geometry
    column = lower.verticals_m[0][0]
    # Вырез в плите 3 повторяет след колонны этажа 2. Вертикаль 3 смещена.
    upper.slabs_m[0].append(column[::-1])
    upper.verticals_m[0][0] = [(x + 1, y) for x, y in column]
    await cad_floor_contact.check(db_session, scene)
    assert low.vertical_top_mm is None and low.contact_hold
    assert "Плита этажа 3, след 1: нет пересечения" in low.contact_hold
    assert middle.vertical_top_mm == high.top_mm - high.thickness_mm
    assert not cad_volume_assembly.contact_hold(scene)
    # Нельзя вернуть высоту после отказа при повторной проверке.
    upper.slabs_m[0].pop()
    upper.verticals_m.append([[(x + 100, y) for x, y in column]])
    await cad_floor_contact.check(db_session, scene)
    assert [level.vertical_top_mm for level in scene.levels] == [None, None, None]
    assert "Плита этажа 3, след 2" in (cad_volume_assembly.contact_hold(scene) or "")


async def test_contact_buffer_is_not_a_substitute_for_support(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    scenes, _ = cad_volume_assembly.assemble([_volume(2), _volume(3)])
    (scene,) = scenes
    low, high = scene.levels
    for level in scene.levels:
        scene.views[level.view].geometry.slabs_m = [[[(0, 0), (2, 0), (2, 2), (0, 2), (0, 0)]]]
    for x, right, reason in [
        (-0.024, 1, None),
        (-0.026, 1, "более 25 мм"),
        (-0.020, 0, "нет пересечения"),
        (-0.020, -0.010, "нет пересечения"),
        (0.5, 0.5, "нет корректных"),
    ]:
        trial = scene.model_copy(deep=True)
        trial.views[low.view].geometry.verticals_m = [
            [[(x, 0.5), (right, 0.5), (right, 1), (x, 1), (x, 0.5)]]
        ]
        await cad_floor_contact.check(db_session, trial)
        row = trial.levels[0]
        if reason:
            assert row.vertical_top_mm is None and reason in (row.contact_hold or "")
        else:
            assert row.vertical_top_mm == high.top_mm - high.thickness_mm
            assert not row.contact_hold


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
    view = preview.floors[0].view
    preview.verticals_m[view][0].polygons_m = [[preview.shapes_m[view][0][1]]]
    assert await cad_floor_joints.automatic_prisms(db_session, preview) is None
    assert preview.floors[0].contact_hold and preview.floors[0].vertical_top_mm is None
    assert not preview.floors[1].contact_hold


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


@pytest.mark.parametrize("building", [None, "9"])
def test_skipped_view_keeps_the_neighbour_and_carries_no_masks(building: str | None) -> None:
    local = _fresh(1, 1, 1)
    second = local.diagnostics.region_candidates[0].model_copy(deep=True, update={"roi": 2})
    second.building_axes = {building: second.axes} if building and second.axes else {}
    local.diagnostics.region_candidates.append(second)
    page = local.model_copy(deep=True, update={"scale": None})
    with pytest.raises(CadError):
        worker._check_view_scales(page, local)
    page.diagnostics.view_skipped = {"2": "ambiguous_scale"}
    worker._check_view_scales(page, local)
    notes = " ".join(check_plan_masks(page, None)[1])
    assert "Вид 1.2 не построен: есть несколько несовместимых масштабов" in notes
    page.elements[0].details["roi"] = 2
    with pytest.raises(CadError):
        worker._check_view_scales(page, local)


def _region_views(*bounds: list[float]) -> MonolithPagesFile:
    """Ответ шага осей: только сетки видов, без масок и масштаба."""
    page = _fresh(1, 1, 1).model_copy(update={"elements": [], "totals": {}, "scale": None})
    page.sheet.mode = "axes_only"
    view = page.diagnostics.region_candidates[0]
    page.diagnostics.region_candidates = [
        view.model_copy(deep=True, update={"roi": i, "bounds_norm": part})
        for i, part in enumerate(bounds, 1)
    ]
    return MonolithPagesFile.model_validate(
        {
            "schema": "cad_monolith.pages.v1",
            "generator_version": "cad_monolith.v0.2",
            "pages": [page.model_dump(mode="json", by_alias=True)],
        }
    )


def test_region_divided_into_columns_replaces_the_frame() -> None:
    whole = {1: [[0.0, 0.1, 0.8, 0.7], [0.8, 0.1, 1.0, 0.7]]}
    views = [[0.0, 0.1, 0.4, 0.7], [0.4, 0.1, 0.8, 0.7], [0.8, 0.1, 1.0, 0.7]]
    document = _region_views(*views)
    # Прежние рамки ответу не соответствуют: без замены сверка осей его отклоняет.
    with pytest.raises(CadError):
        worker._check_region_axes(document, whole)
    divided = worker._divided_regions(document, whole)
    assert divided == {1: views}
    assert worker._check_region_axes(document, whole | divided) == [1]


@pytest.mark.parametrize(
    "views",
    [
        pytest.param([[0.0, 0.1, 0.8, 0.7]], id="рамка целая"),
        pytest.param([[0.0, 0.1, 0.3, 0.7], [0.4, 0.1, 0.8, 0.7]], id="щель"),
        pytest.param([[0.0, 0.1, 0.5, 0.7], [0.4, 0.1, 0.8, 0.7]], id="наложение"),
        pytest.param([[0.0, 0.1, 0.4, 0.7], [0.4, 0.1, 0.7, 0.7]], id="край потерян"),
        pytest.param([[0.0, 0.1, 0.4, 0.7], [0.4, 0.1, 0.9, 0.7]], id="выход за рамку"),
        pytest.param([[0.0, 0.1, 0.4, 0.6], [0.4, 0.1, 0.8, 0.7]], id="другая высота"),
        pytest.param(
            [[0.0, 0.1, 0.4, 0.7], [0.4, 0.1, 0.8, 0.7], [0.8, 0.1, 0.9, 0.7]], id="лишний вид"
        ),
    ],
)
def test_region_columns_must_cover_the_frame_exactly(views: list[list[float]]) -> None:
    assert worker._divided_regions(_region_views(*views), {1: [[0.0, 0.1, 0.8, 0.7]]}) == {}
