"""Сценарий здания: площадь с вырезом, типовые этажи, доступ и версия PDF."""

import hashlib
import json
import uuid
from collections.abc import Callable
from io import BytesIO

import pytest
from httpx import AsyncClient
from openpyxl import load_workbook
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.contracts.cad_monolith import MonolithPlanEvidence, MonolithScaleMeta
from app.contracts.cad_slab_preview import CadBaseSlabRead, CadSlabEstimateRead
from app.domain import JobStatus, JobType
from app.models import CadMonolithSheet, Document, DocumentRevision, Sheet, Workspace
from app.services import cad_floor_joints
from app.services.cad_mask_import import MaskSet, _verticals, publish
from app.services.cad_monolith_estimates import _isolated_slabs, _line_candidate, _plans, _suggested
from app.services.cad_slab_export import workbook
from app.services.cad_slab_preview import assemble
from tests.conftest import FakeObjectStorage, make_context
from tests.doc_questions_support import add_pdf, make_project
from tests.test_cad_monolith_api import FLAG_OFF, FLAG_ON, _seed_revision
from tests.test_cad_queue import add_job
from tests.test_performance import count_queries


def _data(**changes: object) -> bytes:
    view = {
        "grid": "1",
        "grid_count": 1,
        "mask_sha256": "b" * 64,
        "axes_ok": True,
        "scale_ok": True,
        "mm_per_pt": 100,
        "offset_mm": [250, 300],
        "control_m2": 11,
        "section": 9,
        "thickness_mm": [200],
        "floors": [{"floor": i, "top_mm": i * 3200, "checked": True} for i in [3, 4]],
        "rings_pt": [
            [
                [[0, 0], [40, 0], [40, 30], [0, 30], [0, 0]],
                [[10, 10], [20, 10], [20, 20], [10, 20], [10, 10]],
            ]
        ],
    }
    return json.dumps(
        {
            "version": "slab_inputs.v1",
            "pdf": "a" * 64,
            "snapshot": "c" * 64,
            "evidence": "d" * 64,
            "alignment": "e" * 64,
            "views": {
                "3.1": {**view, **changes},
                "4.1": {**view, "grid_count": 2},
                "5.1": {**view, "axes_ok": False},
                "6.1": {**view, "scale_ok": False},
                "7.1": {**view, "section": None},
                "8.1": {**view, "thickness_mm": [200, 300]},
            },
        }
    ).encode()


def _snapshot(**changes: object) -> bytes:
    slabs = json.loads(_data(**changes))
    pages = []
    for key, view in slabs["views"].items():
        axes = {"x_pt": {"1": 10}, "y_pt": {"A": 10}}
        grids = {str(i + 1): axes for i in range(view["grid_count"])}
        region = {
            "roi": 1,
            "bounds_norm": [0, 0, 1, 1],
            "axes": axes,
            "building_axes": grids,
            "line_confirmed_marks": ["1", "A"],
            "marker_warnings": [] if view["axes_ok"] else ["Повтор марки"],
        }
        element = {
            "id": key,
            "element_class": "slab",
            "polygons_pt": view["rings_pt"],
            "details": {"view": key, "mask_sha256": view["mask_sha256"]},
        }
        pages.append(
            {
                "page": int(key.split(".")[0]),
                "status": "ready",
                "sheet": {"kind": "horizontal"},
                "axes": {"coord_base": {"buildings": grids}},
                "diagnostics": {"page_size_pt": [100, 100], "region_candidates": [region]},
                "elements": [element],
                "totals": {"slab": {"n": 1}},
            }
        )
    return json.dumps(
        {
            "pdf": slabs["pdf"],
            "snapshot": slabs["snapshot"],
            "slabs": slabs,
            "document": {"generator_version": "1", "pages": pages},
        }
    ).encode()


async def test_excluded_volume_not_suggested_for_first_run(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
) -> None:
    project, revision = await _seed_revision(db_session)
    doc = await db_session.get(Document, revision.document_id)
    assert doc is not None
    doc.include_in_calc_override = False
    await db_session.flush()
    async with build_api(make_context(), settings=FLAG_ON) as client:
        (volume,) = (
            await client.get(f"/api/v1/projects/{project.id}/cad/building3d/monolith")
        ).json()
        assert not volume["suggested"] and volume["can_start"]


async def test_slab_building(
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    project, revision = await _seed_revision(db_session)
    db_session.add_all([Sheet(revision_id=revision.id, page_index=i) for i in range(9)])
    await db_session.flush()
    url = f"/api/v1/projects/{project.id}/cad/building3d/masks"
    volumes = f"/api/v1/projects/{project.id}/cad/building3d/monolith"
    async with build_api(make_context(), settings=FLAG_OFF) as client:
        assert (await client.get(url)).status_code == 403
        assert (await client.get(volumes)).status_code == 403
    async with build_api(make_context(), settings=FLAG_ON) as client:
        (candidate,) = (await client.get(volumes)).json()
        assert candidate["suggested"] and candidate["can_start"]
        assert (await client.get(url)).json()["preview"] is None
        args = (db_session, fake_storage, FLAG_ON, project.id, revision.id)
        bad = json.loads(_snapshot())
        bad["document"]["pages"][0]["elements"][0]["polygons_pt"][0][0][1][0] += 1
        with pytest.raises(ValueError, match="не совпадает"):
            await publish(*args, json.dumps(bad).encode(), None)
        await publish(*args, _snapshot(), None, dry_run=True)
        assert (await client.get(url)).json()["sources"] == []
        first = await publish(*args, _snapshot(), None)
        assert await publish(*args, _snapshot(), None) == first
        with pytest.raises(ValueError, match="активный"):
            await publish(*args, _snapshot(section=10), None)
        response = (await client.get(url)).json()
        sheets = response["sources"][0]["sheets"]
        assert len(sheets) == 6 and all(s["mask_status"] == "needs_review" for s in sheets)
        assert [s["page_index"] for s in sheets if not s["has_axes"]] == [5]
        assert sheets[2]["building_keys"] == ["1"]
        result = response["preview"]
        assert not result["accepted"]
        assert result["total_m3"] == pytest.approx(4.4)
        assert [f["floor"] for f in result["floors"]] == [3, 4]
        assert result["floors"][0]["holes"] == 1
        assert result["shapes_m"]["3.1"][0][0][2] == [4.25, -2.7]
        assert set(result["excluded"]) == {"4.1", "5.1", "6.1", "7.1", "8.1"}
        base = f"/api/v1/projects/{project.id}/revisions/{revision.id}/cad/monolith"
        (current,) = (await client.get(volumes)).json()
        assert not current["can_start"] and current["sheet_count"] == 6
        job_id = current["published_job_id"]
        report = await client.get(f"{base}/slab-estimate?job_id={job_id}")
        assert report.json()["subtotal_m3"] == pytest.approx(4.4)
        assert len(report.json()["excluded"]) == 5
        export = {"publications": {str(revision.id): job_id}}
        book = await client.post(f"{volumes}.xlsx", json=export)
        assert book.status_code == 200
        workbook = load_workbook(BytesIO(book.content))
        assert workbook["Предварительно"]["D2"].value == pytest.approx(4.4)
        assert workbook["Плиты"]["J3"].value == pytest.approx(2.2)
        assert workbook["Исключения"].max_row == 6
        assert (await client.post(f"{base}/jobs", json={"force": True})).status_code == 409
        note = {
            "mask_status": "needs_review",
            "expected_updated_at": sheets[0]["updated_at"],
            "qa_notes": ["3.1: проём"],
        }
        updated = await client.patch(f"{base}/sheets/3", json=note)
        assert updated.status_code == 200 and updated.json()["has_axes"]
        assert (await client.patch(f"{base}/sheets/3", json=note)).status_code == 409
        warning = await client.patch(
            f"{base}/sheets/5",
            json={"mask_status": "needs_review", "expected_updated_at": sheets[2]["updated_at"]},
        )
        assert warning.status_code == 200 and not warning.json()["has_axes"]
        new = DocumentRevision(
            document_id=revision.document_id,
            source_mime="application/pdf",
            source_filename="new.pdf",
            storage_key=str(uuid.uuid4()),
            source_size=5,
            source_sha256="b" * 64,
        )
        db_session.add(new)
        await db_session.commit()
        assert (await client.get(url)).json()["sources"] == []
        assert (await client.post(f"{volumes}.xlsx", json=export)).status_code == 409
        (current,) = (await client.get(volumes)).json()
        assert current["revision_id"] == str(new.id) and current["can_start"]
    foreign = make_context(platform_admin=False, workspace_id=second_workspace.id)
    async with build_api(foreign, settings=FLAG_ON) as client:
        assert (await client.get(url)).status_code == 404
        assert (await client.get(volumes)).status_code == 404
        assert (await client.post(f"{volumes}.xlsx", json=export)).status_code == 404


async def test_building_masks_batches_revisions_during_refresh(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    fake_storage: FakeObjectStorage,
    build_api: Callable[..., AsyncClient],
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=FLAG_ON) as client:
        project_id = uuid.UUID(await make_project(client))
        url = f"/api/v1/projects/{project_id}/cad/building3d/masks"
        expected: list[tuple[str, str]] = []
        counts: list[int] = []
        for n in range(1, 17):
            revision = await add_pdf(db_session, fake_storage, str(project_id), f"КР-{n}.pdf")
            for page in (3, 1):
                db_session.add(
                    CadMonolithSheet(
                        workspace_id=workspace_id,
                        project_id=project_id,
                        revision_id=revision.id,
                        page_index=page,
                        sheet_kind="horizontal",
                        extraction_mode="vector_fill",
                    )
                )
            snapshot_id = uuid.UUID(int=n)
            add_job(
                db_session,
                workspace_id=workspace_id,
                project_id=project_id,
                job_type=JobType.CAD_MONOLITH,
                status=JobStatus.SUCCEEDED,
                id=snapshot_id,
                minutes=(n - 1) // 2,  # При одном времени порядок задаёт UUID.
                attempt=1,
                payload={
                    "revision_id": str(revision.id),
                    "stage_mode": "mask_snapshot",
                    "cad_result": {
                        "attempt": 1,
                        "input_sha256": revision.source_sha256,
                        "mask_inputs_sha256": "b" * 64,
                        "processed_pages": [1, 3],
                        "axes_pages": [3],
                    },
                },
            )
            refresh = add_job(
                db_session,
                workspace_id=workspace_id,
                project_id=project_id,
                job_type=JobType.CAD_MONOLITH,
                status=JobStatus.QUEUED if n % 2 else JobStatus.FAILED,
                minutes=40 - n,
                payload={
                    "revision_id": str(revision.id),
                    "stage_mode": "auto_masks",
                    "previous_job_id": str(snapshot_id),
                },
            )
            expected.insert(0, (str(snapshot_id), str(revision.id)))
            if n in (1, 16):
                await db_session.commit()
                await client.get(url)  # Прогрев кеша флагов перед каждым замером.
                with count_queries(db_engine) as statements:
                    response = await client.get(url)
                counts.append(len(statements))
                assert response.status_code == 200, response.text
                sources = response.json()["sources"]
                assert [(s["job_id"], s["revision_id"]) for s in sources] == expected
                for source in sources:
                    assert [s["page_index"] for s in source["sheets"]] == [1, 3]
                    assert [s["has_axes"] for s in source["sheets"]] == [False, True]
        assert 0 < counts[0] == counts[1] <= 12, counts

        # Ссылка на снимок другого тома не разрешает показать последнюю удачную попытку.
        refresh.payload = {**refresh.payload, "previous_job_id": expected[-1][0]}
        await db_session.commit()
        assert (await client.get(url)).status_code == 409


def test_directed_estimate_uses_local_scale_holes_and_excludes_conflicts() -> None:
    def page(n: int, title: int = 0, owner: str | None = "s") -> dict[str, object]:
        scale = {"status": "confirmed", "source": "dimension_chains", "mm_per_pt": 100}
        return {
            "page": n,
            "status": "ok",
            "sheet": {"kind": "horizontal"},
            "diagnostics": {
                "directed_roi": 2,
                "view_scales": {"1": {**scale, "mm_per_pt": 10}, "2": scale},
                "slab_frames": {
                    "title_levels_mm": [title],
                    "unmatched": 0,
                    "frames": [
                        {
                            "element_id": owner,
                            "bounds_pt": [3, 3, 7, 7],
                            "top_mm": 0,
                            "thickness_mm": 200,
                        }
                    ],
                },
            },
            "elements": [
                {
                    "class": "slab",
                    "id": "s",
                    "details": {"roi": 2, "view": f"{n}.2"},
                    "polygons_pt": json.loads(_data())["views"]["3.1"]["rings_pt"],
                }
            ],
        }

    def run(*pages: dict[str, object]) -> tuple[list[float], dict[str, str]]:
        raw = json.dumps({"generator_version": "test", "pages": pages}).encode()
        numbers = list(range(1, len(pages) + 1))
        rows, excluded, _ = _plans(raw, hashlib.sha256(raw).hexdigest(), numbers, set(numbers))
        return [r.volume_m3 for r in rows], excluded

    amounts, excluded = run(page(1), page(2, title=100), page(3, owner=None))
    assert amounts == pytest.approx([2.2])
    assert set(excluded) == {"2", "3"}
    amounts, excluded = run(page(1), page(2))
    assert not amounts and set(excluded) == {"1", "2"}

    zones = json.loads(json.dumps(page(1, owner="other")))
    zones["elements"].append(
        {
            "id": "other",
            "class": "review",
            "details": {"view": "1.2", "roi": 2, "reason": "adjacent_fill", "origin": "slab"},
            "polygons_pt": [[[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]]],
        }
    )
    zones["elements"][0]["polygons_pt"] = [[[[10, 0], [30, 0], [30, 10], [10, 10], [10, 0]]]]
    marks = zones["diagnostics"]["slab_frames"]
    marks["frames"].append(marks["frames"][0].copy())
    raw = json.dumps({"generator_version": "test", "pages": [zones]}).encode()
    included, reasons, review = _plans(raw, hashlib.sha256(raw).hexdigest(), [1], {1})
    assert not included and "1" in reasons
    assert [(r.mask_id, r.volume_m3) for r in review] == [("other", 0.2)]
    marks["frames"][1]["thickness_mm"] = 350
    raw = json.dumps({"generator_version": "test", "pages": [zones]}).encode()
    assert not _plans(raw, hashlib.sha256(raw).hexdigest(), [1], {1})[2]


def test_isolated_view_with_unverified_axes_needs_independent_area_and_scale() -> None:
    bundle = MaskSet.model_validate_json(_snapshot())
    assert bundle.slabs
    assert not _isolated_slabs(bundle)
    bundle.slabs.views["5.1"].floors.pop()
    (row,) = _isolated_slabs(bundle)
    assert row.view == "5.1" and row.volume_m3 == pytest.approx(2.2)
    view = bundle.slabs.views[row.view]
    view.control_m2 = 12
    assert not _isolated_slabs(bundle)
    view.control_m2 = 11
    view.scale_ok = False
    assert not _isolated_slabs(bundle)


def test_verticals_match_rotated_slab_and_stop_at_missing_level() -> None:
    snapshot = json.loads(
        _snapshot(floors=[{"floor": i, "top_mm": i * 3200, "checked": True} for i in [3, 4, 6]])
    )
    page = snapshot["document"]["pages"][0]
    page["diagnostics"]["rotation"] = 90
    slab = page["elements"][0]
    for ring in slab["polygons_pt"][0]:
        for point in ring:
            point[:] = [point[1], 100 - point[0]]
    for kind in ("wall", "review"):
        page["elements"].append({**slab, "id": kind, "element_class": kind})
        page["totals"][kind] = {"n": 1}
    raw = json.dumps(snapshot).encode()
    bundle = MaskSet.model_validate_json(raw)
    assert bundle.slabs
    revision = DocumentRevision(
        id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_filename="plans.pdf",
        source_mime="application/pdf",
        source_sha256="a" * 64,
    )
    preview = assemble(bundle.slabs.model_dump_json().encode(), revision)
    digest = hashlib.sha256(raw).hexdigest()
    walls = _verticals(raw, digest, preview)
    assert list(walls) == ["3.1"]
    assert len(walls["3.1"]) == 1
    assert walls["3.1"][0].polygons_m == preview.shapes_m["3.1"]
    assert [f.vertical_top_mm for f in preview.floors] == [12600, None, None]
    assert preview.total_m3 == pytest.approx(6.6)
    with pytest.raises(ValueError, match="Повреждён"):
        _verticals(raw + b" ", digest, preview)
    page["elements"][1]["details"] = {"view": "3.1", "mask_sha256": "f" * 64}
    raw = json.dumps(snapshot).encode()
    with pytest.raises(ValueError, match="другого вида"):
        _verticals(raw, hashlib.sha256(raw).hexdigest(), preview)


def test_ambiguous_or_corrupt_slabs_are_rejected() -> None:
    revision = DocumentRevision(source_mime="application/pdf", source_sha256="a" * 64)
    for data in [
        _data(control_m2=12),
        _data(accepted=True),
        _data(floors=[{"floor": 2, "top_mm": 5000, "checked": True}] * 2),
        _data(
            floors=[
                {"floor": 2, "top_mm": 5000, "checked": True},
                {"floor": 3, "top_mm": 5150, "checked": True},
            ]
        ),
        _data(floors=[{"floor": 2, "top_mm": 5000, "checked": False}]),
    ]:
        with pytest.raises(ValueError):
            assemble(data, revision)
    revision.source_sha256 = "f" * 64
    with pytest.raises(ValueError, match="другого PDF"):
        assemble(_data(), revision)


def test_suggest_plans_without_reports_or_detail_books() -> None:
    assert _suggested(None, "", "П-КР2.ГЧ.К1.pdf")
    assert _suggested("КЖ", "", "Перекрытия.pdf")
    assert not _suggested("АР", "", "КР2.pdf")
    for name in ("КР2-Ф-РПЗ-1", "КР2.ПЗ", "КР3.РР", "КЖ1.2_Узлы_и_детали"):
        assert not _suggested(None, "", name + ".pdf")


def test_linework_needs_one_level_in_title_and_matching_tag() -> None:
    bundle = MaskSet.model_validate_json(_snapshot())
    page = bundle.document.pages[0]
    page.sheet.kind = "combined"
    page.sheet.title = "На отм. −3,200"
    page.scale = MonolithScaleMeta(confirmed=True, source="axis_grid", mm_per_pt=100)
    slab = page.elements[0]
    proof = {"source": "linework", "snapshot": bundle.snapshot, "view": "3.1"}
    mark = {"mm": 200, "tops": ["−3,200"]}
    slab.details = {**proof, "experimental": False, "tags": [{**mark, "zone": None, "lines": []}]}
    label = slab.model_copy(
        update={"element_class": "depth_label", "details": {**proof, **mark, "state": "inside"}}
    )
    page.elements.append(label)
    row = _line_candidate(page, bundle.snapshot)
    assert not isinstance(row, str) and row.volume_m3 == pytest.approx(2.2) and row.top_mm == -3200
    page.sheet.title = "На отм. +3,200"
    assert isinstance(_line_candidate(page, bundle.snapshot), str)
    label.details["tops"] = ["+3,200", "+6,400"]
    assert isinstance(_line_candidate(page, bundle.snapshot), str)


async def test_joint_union_upper_capital_and_gap(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    snapshot = json.loads(
        _snapshot(floors=[{"floor": n, "top_mm": n * 3200, "checked": True} for n in (3, 4, 6)])
    )
    page = snapshot["document"]["pages"][0]
    slab = page["elements"][0]
    for kind, width in [("wall", 5), ("column", 3), ("capital", 10)]:
        page["elements"].append(
            {
                "id": kind,
                "class": kind,
                "details": {
                    **slab["details"],
                    "mm": 500,
                    "evidence": {"mm": 500, "status": "capital"},
                },
                "polygons_pt": [[[[0, 0], [width, 0], [width, 10], [0, 10], [0, 0]]]],
            }
        )
    bundle = MaskSet.model_validate_json(json.dumps(snapshot))
    assert bundle.slabs
    revision = DocumentRevision(
        id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_filename="p.pdf",
        source_mime="application/pdf",
        source_sha256=bundle.pdf,
    )
    preview = assemble(bundle.slabs.model_dump_json().encode(), revision)
    joints = await cad_floor_joints.calculate(db_session, bundle, preview)
    assert joints and joints.capital_extra_m3 == pytest.approx(0.9)
    assert joints.floors[0].gross_m3 == pytest.approx(1.5)
    assert joints.overlap_m3 == pytest.approx(0.15)
    assert joints.vertical_net_m3 == pytest.approx(1.35)
    assert [r.gap_mm for r in joints.floors] == [3000, None, None]
    assert joints.floors[1].vertical_net_m3 is None
    assert not joints.gross_only and joints.gross_m3 == pytest.approx(1.5)
    raw = json.dumps(snapshot).encode()
    preview.verticals_m = _verticals(raw, hashlib.sha256(raw).hexdigest(), preview)
    prisms = await cad_floor_joints.automatic_prisms(db_session, preview)
    assert prisms and prisms.gross_only and prisms.gross_m3 == pytest.approx(1.5)
    assert prisms.capital_extra_m3 is prisms.vertical_net_m3 is prisms.overlap_m3 is None
    assert prisms.upper_net_m3 is None
    assert [r.gross_m3 for r in prisms.floors] == [pytest.approx(1.5), None, None]
    assert prisms.floors[0].vertical_count == 2
    estimate = CadSlabEstimateRead(
        revision_id=revision.id,
        job_id=uuid.uuid4(),
        source_sha256=bundle.pdf,
        inputs_sha256=preview.inputs_sha256,
        mode="floor_assembly",
        accepted=False,
        rows=[],
        excluded={},
        subtotal_m3=None,
        joints=prisms,
    )
    book = load_workbook(BytesIO(workbook([("test.pdf", estimate)])))
    assert book["Предварительно"]["P2"].value == pytest.approx(1.5)
    assert book["Предварительно"]["Q2"].value == 1
    assert all(book["Предварительно"][key].value is None for key in ("K2", "L2", "M2", "O2"))
    assert all(book["Примыкания"][key].value is None for key in ("E2", "F2", "L2", "M2", "K3"))
    elements = bundle.document.pages[0].elements
    elements.append(elements[-1].model_copy(update={"id": "extra"}))
    with pytest.raises(ValueError, match="пересечения"):
        await cad_floor_joints.calculate(db_session, bundle, preview)


def test_monolith_plan_evidence_validation() -> None:
    valid = MonolithPlanEvidence(
        roi=1, floors=[3, 4], thickness_mm=[220], tops_mm={"3": 9450, "4": 13050}
    )
    assert valid.floors == [3, 4] and valid.tops_mm["3"] == 9450
    for bad in (
        {"roi": 1, "floors": [0]},
        {"roi": 1, "floors": [3, 3]},
        {"roi": 1, "floors": [True]},
        {"roi": 1, "thickness_mm": [5]},
        {"roi": 1, "tops_mm": {"0": 1000}},
        {"roi": 1, "tops_mm": {"-1": 1000}},
        {"roi": 1, "tops_mm": {"1": 1000.5}},
        {"roi": 1, "tops_mm": {"1": True}},
        {"roi": 1, "tops_mm": {"1": float("nan")}},
    ):
        with pytest.raises(ValidationError):
            MonolithPlanEvidence.model_validate(bad)


def test_grid_plan_estimate_and_excel_export() -> None:
    rings = json.loads(_data())["views"]["3.1"]["rings_pt"]

    def grid_page(
        n: int,
        *,
        grid: str = "1",
        extra_grids: tuple[str, ...] = (),
        floors: list[int] | None = None,
        thickness_mm: list[int] | None = None,
        tops_mm: dict[str, int] | None = None,
        warnings: list[str] | None = None,
        kind: str = "combined",
    ) -> dict[str, object]:
        axis = {"x_pt": {"1": 0.0}, "y_pt": {"А": 0.0}, "rotation_deg": 0}
        building_axes = dict.fromkeys((grid, *extra_grids), axis)
        scale = {"status": "confirmed", "source": "axis_grid", "mm_per_pt": 100.0}
        return {
            "page": n,
            "status": "ok",
            "sheet": {"kind": kind, "title": f"План этажа {n}"},
            "diagnostics": {
                "view_scales": {f"1.{g}": scale for g in building_axes},
                "region_candidates": [
                    {
                        "roi": 1,
                        "bounds_norm": [0.0, 0.0, 1.0, 1.0],
                        "axes": axis,
                        "building_axes": building_axes,
                        "line_confirmed_marks": ["1", "А"],
                        "marker_warnings": warnings or [],
                    }
                ],
                "plan_evidence": {
                    "roi": 1,
                    "floors": floors if floors is not None else [3],
                    "thickness_mm": thickness_mm if thickness_mm is not None else [220],
                    "tops_mm": tops_mm if tops_mm is not None else {"3": 9450},
                },
            },
            "elements": [
                {
                    "id": "1-slab-0",
                    "class": "slab",
                    "details": {"roi": 1, "view": f"{n}.1"},
                    "polygons_pt": rings,
                },
                {
                    "id": "1-wall-0",
                    "class": "wall",
                    "details": {"roi": 1, "view": f"{n}.1"},
                    "polygons_pt": [[[[0, 0], [2, 0], [2, 5], [0, 5], [0, 0]]]],
                },
            ],
        }

    pages = [
        grid_page(1, grid="1", floors=[3], tops_mm={"3": 9450}),
        grid_page(2, grid="1", floors=[7, 8], tops_mm={"7": 23850, "8": 27450}),
        grid_page(3, grid="2", floors=[3], tops_mm={"3": 9450}),
        grid_page(4, grid="2", floors=[11], tops_mm={"11": 38250}, warnings=["В/2: повтор"]),
        grid_page(5, grid="1", floors=[12], thickness_mm=[250, 350], tops_mm={"12": 41850}),
        grid_page(6, grid="1", extra_grids=("2",), floors=[13], tops_mm={"13": 45450}),
        grid_page(7, grid="1", floors=[14], tops_mm={}),
        grid_page(8, grid="1", floors=[15, 16], tops_mm={"15": 52650, "16": 52650}),
    ]
    raw = json.dumps({"generator_version": "test", "pages": pages}).encode()
    sha = hashlib.sha256(raw).hexdigest()
    nums = list(range(1, len(pages) + 1))
    rows, excluded, review = _plans(raw, sha, nums, set(nums))

    assert [(r.page, r.grid, r.floor, r.top_mm) for r in rows] == [
        (1, "1", 3, 9450),
        (2, "1", 7, 23850),
        (2, "1", 8, 27450),
        (3, "2", 3, 9450),
    ]
    assert all(
        r.area_m2 == pytest.approx(11.0) and r.volume_m3 == pytest.approx(2.42) for r in rows
    )
    assert [(r.page, r.grid, r.floor, r.volume_m3) for r in review] == [
        (4, "2", 11, pytest.approx(2.42))
    ]
    assert excluded == {
        "4": "Замечания к осям",
        "5": "Несколько толщин: проверьте границы зон",
        "6": "Несколько сеток: проверьте масштаб и границы корпусов",
        "7": "Нет единой проверенной отметки",
        "8": "Нет единой проверенной отметки",
    }

    est = CadSlabEstimateRead(
        revision_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        source_sha256="a" * 64,
        inputs_sha256=sha,
        mode="single_plan",
        accepted=False,
        rows=rows,
        excluded=excluded,
        subtotal_m3=sum(r.volume_m3 for r in rows),
        review_plans=review,
    )
    book = load_workbook(BytesIO(workbook([("veer.pdf", est)])))
    assert "Плиты" in book.sheetnames and "Контуры вне суммы" in book.sheetnames
    assert book["Плиты"].max_row == 5
    assert book["Контуры вне суммы"].max_row == 2

    dup_pages = [
        grid_page(1, grid="1", floors=[3], tops_mm={"3": 9450}),
        grid_page(2, grid="1", floors=[3, 4], tops_mm={"3": 9450, "4": 13050}),
    ]
    dup_raw = json.dumps({"generator_version": "test", "pages": dup_pages}).encode()
    dup_rows, dup_excl, _ = _plans(dup_raw, hashlib.sha256(dup_raw).hexdigest(), [1, 2], {1, 2})
    assert not dup_rows
    assert dup_excl == {"1": "Повтор этажа в корпусе", "2": "Повтор этажа в корпусе"}

    control = json.loads(
        json.dumps(
            [
                grid_page(1, floors=[4, 5], tops_mm={"4": 12400, "5": 15500}),
                grid_page(2, floors=[6], tops_mm={"6": 18600}),
                grid_page(3, floors=[7], tops_mm={"7": 21700}),
            ]
        )
    )
    for page, source in zip(control, ("table", "section", "plan"), strict=True):
        page["diagnostics"]["plan_evidence"]["source"] = source
    control[1]["diagnostics"]["plan_evidence"]["section"] = {
        "page": 8,
        "grid": "1",
        "anchor_floors": [5, 7],
        "labels_pt": [[10, 30, 25, 40], [80, 30, 95, 40]],
        "pairs_pt": [
            [[10, 50, 25, 60], [10, 70, 25, 80]],
            [[50, 50, 65, 60], [50, 70, 65, 80]],
        ],
    }

    def calculate() -> tuple[list[CadBaseSlabRead], dict[str, str]]:
        raw = json.dumps({"generator_version": "test", "pages": control}).encode()
        inc, exc, _ = _plans(raw, hashlib.sha256(raw).hexdigest(), [1, 2, 3], {1, 2, 3})
        return inc, exc

    resolved, excluded = calculate()
    assert not excluded and [r.floor for r in resolved] == [4, 5, 6, 7]
    middle = resolved[2]
    assert (middle.level_source, middle.section_page, middle.top_mm) == ("section", 8, 18600)
    sheet = load_workbook(
        BytesIO(workbook([("test.pdf", est.model_copy(update={"rows": resolved}))]))
    )["Плиты"]
    assert (sheet["K4"].value, sheet["L4"].value) == ("Сечения и разрез", 8)
    proof = control[1]["diagnostics"]["plan_evidence"]["section"]
    proof["grid"] = "2"
    assert set(calculate()[1]) == {"2"}
    proof["grid"] = "1"
    control[0]["diagnostics"]["plan_evidence"]["conflict"] = True
    assert set(calculate()[1]) == {"1", "2"}
    control[0]["diagnostics"]["plan_evidence"]["conflict"] = False
    control[2]["sheet"]["title_elevations"] = [{"value_m": 21.5}]
    assert set(calculate()[1]) == {"2", "3"}
    del control[2]["sheet"]["title_elevations"]
    control[2]["diagnostics"]["region_candidates"].append(
        {"roi": 2, "bounds_norm": [0.1, 0.1, 0.3, 0.3], "axes": None, "building_axes": {}}
    )
    assert set(calculate()[1]) == {"2", "3"}
    control[2]["diagnostics"]["region_candidates"].pop()
    control[2]["scale"] = control[2]["diagnostics"]["view_scales"].pop("1.1")
    assert set(calculate()[1]) == {"2", "3"}


async def test_outside_grid_vertical_has_no_volume(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    snapshot = json.loads(
        _snapshot(floors=[{"floor": n, "top_mm": n * 3200, "checked": True} for n in (3, 4)])
    )
    page = snapshot["document"]["pages"][0]
    slab = page["elements"][0]
    for name, width, extra in [("wall", 5, {}), ("column", 10, {"outside_grid": True})]:
        page["elements"].append(
            {
                "id": name,
                "class": name,
                "details": {**slab["details"], **extra},
                "polygons_pt": [[[[0, 0], [width, 0], [width, 10], [0, 10], [0, 0]]]],
            }
        )
    raw = json.dumps(snapshot).encode()
    bundle = MaskSet.model_validate_json(raw)
    assert bundle.slabs
    revision = DocumentRevision(
        id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_filename="p.pdf",
        source_mime="application/pdf",
        source_sha256=bundle.pdf,
    )
    preview = assemble(bundle.slabs.model_dump_json().encode(), revision)
    preview.verticals_m = _verticals(raw, hashlib.sha256(raw).hexdigest(), preview)
    assert [v.id for v in preview.verticals_m["3.1"]] == ["wall"]
    joints = await cad_floor_joints.calculate(db_session, bundle, preview)
    assert joints and joints.floors[0].vertical_count == 1
    assert joints.floors[0].gross_m3 == pytest.approx(1.5)
    prisms = await cad_floor_joints.automatic_prisms(db_session, preview)
    assert prisms and prisms.gross_m3 == pytest.approx(1.5)
    # Только вертикали вне сетки: объёма нет вовсе.
    page["elements"] = [e for e in page["elements"] if e["id"] != "wall"]
    bundle = MaskSet.model_validate_json(json.dumps(snapshot))
    assert await cad_floor_joints.calculate(db_session, bundle, preview) is None
