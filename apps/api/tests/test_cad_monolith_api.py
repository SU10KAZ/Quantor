"""API полистового статуса конструктива КР и масок монолита."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.workspace import DEV_WORKSPACE_ID
from app.domain import DocumentKind, Role
from app.main import create_app
from app.models import CadMonolithSheet, Document, DocumentRevision, Project, Workspace
from tests.conftest import FakeObjectStorage, clean_settings, make_context

FLAG_ON = clean_settings(environment="test", feature_flags="cad.export=true")
FLAG_OFF = clean_settings(environment="test", feature_flags="")


def _url(project_id: uuid.UUID | str, revision_id: uuid.UUID | str, tail: str = "") -> str:
    return f"/api/v1/projects/{project_id}/revisions/{revision_id}/cad/monolith{tail}"


async def _seed_revision(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID = DEV_WORKSPACE_ID,
    name: str = "КР Монолит",
) -> tuple[Project, DocumentRevision]:
    project = Project(workspace_id=workspace_id, name=name)
    session.add(project)
    await session.flush()

    doc = Document(
        project_id=project.id,
        display_name=f"{name}.pdf",
        discipline="КР",
        document_kind=DocumentKind.PDF,
    )
    session.add(doc)
    await session.flush()

    revision = DocumentRevision(
        document_id=doc.id,
        source_filename=f"{name}.pdf",
        source_mime="application/pdf",
        source_size=1024,
        source_sha256="a" * 64,
        storage_key=f"test/{uuid.uuid4()}/source.pdf",
    )
    session.add(revision)
    await session.commit()
    return project, revision


def test_routes_and_operation_ids_are_in_openapi() -> None:
    paths = create_app(clean_settings()).openapi()["paths"]
    base = "/api/v1/projects/{project_id}/revisions/{revision_id}/cad/monolith"
    assert paths[f"{base}/jobs"]["post"]["operationId"] == "create_cad_monolith_job"
    assert paths[f"{base}/sheets"]["get"]["operationId"] == "read_cad_monolith_sheets"
    assert (
        paths[f"{base}/sheets/{{page_index}}/masks"]["get"]["operationId"]
        == "read_cad_monolith_sheet_masks"
    )
    assert paths[f"{base}/sheets/{{page_index}}"]["patch"]["operationId"] == (
        "update_cad_monolith_sheet"
    )


async def test_flag_off_closes_all_routes(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    async with build_api(make_context(), settings=FLAG_OFF) as api:
        r_list = await api.get(_url(project_id, revision_id, "/sheets"))
        r_masks = await api.get(_url(project_id, revision_id, "/sheets/1/masks"))
        r_patch = await api.patch(
            _url(project_id, revision_id, "/sheets/1"),
            json={"mask_status": "approved"},
        )
        assert r_list.status_code == 403
        assert r_masks.status_code == 403
        assert r_patch.status_code == 403
        assert r_list.json()["detail"]["code"] == "FEATURE_DISABLED"


async def test_list_sheets_counts_and_ordering(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, revision = await _seed_revision(db_session)

    async with build_api(make_context(), settings=FLAG_ON) as api:
        empty = await api.get(_url(project.id, revision.id, "/sheets"))
        assert empty.status_code == 200
        empty_body = empty.json()
        assert empty_body["revision_id"] == str(revision.id)
        assert empty_body["total_sheets"] == 0
        assert empty_body["ready_count"] == 0
        assert empty_body["review_count"] == 0
        assert empty_body["approved_count"] == 0
        assert empty_body["failed_count"] == 0
        assert empty_body["sheets"] == []
        assert empty_body["latest_job"] is None
        assert empty_body["active_profile"] is None
        stages = empty_body["pipeline_stages"]
        assert stages is not None
        assert stages["reconciliation_frozen"] is True
        assert stages["reconciliation_unlocked"] is False
        assert [s["key"] for s in stages["stages"]] == [
            "scale_axes",
            "template_run",
            "ai_refine",
            "reconciliation",
        ]
        assert stages["stages"][3]["status"] == "frozen"

    db_session.add_all(
        [
            CadMonolithSheet(
                workspace_id=DEV_WORKSPACE_ID,
                project_id=project.id,
                revision_id=revision.id,
                page_index=3,
                sheet_kind="horizontal",
                extraction_mode="vector_fill",
                mask_status="approved",
                building_keys=["building_1"],
                title="Плита перекрытия на отм. +3.600",
                elevation_m=3.6,
                counts={"slab": 1},
                areas_m2={"slab": 412.5},
                polygons_storage_key=f"cad/monolith/{revision.id}/p3.json",
                qa_notes=["проверено"],
            ),
            CadMonolithSheet(
                workspace_id=DEV_WORKSPACE_ID,
                project_id=project.id,
                revision_id=revision.id,
                page_index=1,
                sheet_kind="vertical",
                extraction_mode="vector_hatch",
                mask_status="ready",
                building_keys=["building_1", "building_2"],
                title="План вертикальных конструкций 1 этажа",
                elevation_m=0.0,
                counts={"column": 12, "wall": 8},
                areas_m2={"column": 4.8, "wall": 22.1},
                polygons_storage_key=f"cad/monolith/{revision.id}/p1.json",
                qa_notes=[],
            ),
            CadMonolithSheet(
                workspace_id=DEV_WORKSPACE_ID,
                project_id=project.id,
                revision_id=revision.id,
                page_index=2,
                sheet_kind="foundation",
                extraction_mode="revit_raster_tiles",
                mask_status="needs_review",
                building_keys=[],
                title=None,
                elevation_m=-3.2,
                counts={},
                areas_m2={},
                polygons_storage_key=None,
                qa_notes=["низкий контраст штриховки"],
            ),
            CadMonolithSheet(
                workspace_id=DEV_WORKSPACE_ID,
                project_id=project.id,
                revision_id=revision.id,
                page_index=4,
                sheet_kind="unknown",
                extraction_mode="vector_legend",
                mask_status="failed",
                building_keys=[],
                polygons_storage_key=None,
                qa_notes=["нет легенды"],
            ),
        ]
    )
    await db_session.commit()

    async with build_api(make_context(), settings=FLAG_ON) as api:
        response = await api.get(_url(project.id, revision.id, "/sheets"))
        assert response.status_code == 200
        body = response.json()
        assert body["total_sheets"] == 4
        assert body["ready_count"] == 1
        assert body["review_count"] == 1
        assert body["approved_count"] == 1
        assert body["failed_count"] == 1
        assert [s["page_index"] for s in body["sheets"]] == [1, 2, 3, 4]
        assert body["sheets"][0]["has_masks"] is True
        assert body["sheets"][0]["counts"] == {"column": 12, "wall": 8}
        assert body["sheets"][1]["has_masks"] is False
        assert body["sheets"][2]["elevation_m"] == 3.6


async def test_read_masks_from_storage_and_404_cases(
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    build_api: Callable[..., AsyncClient],
) -> None:
    project, revision = await _seed_revision(db_session)
    storage_key = f"cad/monolith/{revision.id}/page_1.json"
    missing_key = f"cad/monolith/{revision.id}/page_2_missing.json"

    payload = {
        "page_size_pt": [1190.55, 841.89],
        "rotation": 90,
        "window_pt": [50.0, 50.0, 1140.0, 790.0],
        "elements": [
            {
                "id": "el_1",
                "element_class": "column",
                "area_m2": 0.36,
                "polygons_pt": [[[[10.0, 10.0], [20.0, 10.0], [20.0, 20.0], [10.0, 20.0]]]],
                "details": {"mark": "К-1", "thickness_mm": 600},
            }
        ],
    }
    await fake_storage.put_bytes(
        storage_key,
        json.dumps(payload).encode("utf-8"),
        content_type="application/json",
    )

    db_session.add_all(
        [
            CadMonolithSheet(
                workspace_id=DEV_WORKSPACE_ID,
                project_id=project.id,
                revision_id=revision.id,
                page_index=1,
                sheet_kind="vertical",
                extraction_mode="vector_hatch",
                mask_status="ready",
                polygons_storage_key=storage_key,
            ),
            CadMonolithSheet(
                workspace_id=DEV_WORKSPACE_ID,
                project_id=project.id,
                revision_id=revision.id,
                page_index=2,
                sheet_kind="vertical",
                extraction_mode="vector_hatch",
                mask_status="ready",
                polygons_storage_key=missing_key,
            ),
            CadMonolithSheet(
                workspace_id=DEV_WORKSPACE_ID,
                project_id=project.id,
                revision_id=revision.id,
                page_index=3,
                sheet_kind="horizontal",
                extraction_mode="vector_fill",
                mask_status="pending",
                polygons_storage_key=None,
            ),
        ]
    )
    await db_session.commit()

    async with build_api(make_context(), settings=FLAG_ON) as api:
        ok = await api.get(_url(project.id, revision.id, "/sheets/1/masks"))
        assert ok.status_code == 200
        body = ok.json()
        assert body["revision_id"] == str(revision.id)
        assert body["page_index"] == 1
        assert body["sheet_kind"] == "vertical"
        assert body["mask_status"] == "ready"
        assert body["page_size_pt"] == [1190.55, 841.89]
        assert body["rotation"] == 90
        assert body["window_pt"] == [50.0, 50.0, 1140.0, 790.0]
        assert len(body["elements"]) == 1
        assert body["elements"][0]["id"] == "el_1"
        assert body["elements"][0]["element_class"] == "column"
        assert body["elements"][0]["details"] == {"mark": "К-1", "thickness_mm": 600}
        assert body["axes"] is None
        assert body["scale_confirmed"] is False
        assert body["plan_regions_norm"] == []

        # Ключ указан, но объекта в MinIO нет -> 404.
        assert (await api.get(_url(project.id, revision.id, "/sheets/2/masks"))).status_code == 404
        # Ключ отсутствует -> 404.
        assert (await api.get(_url(project.id, revision.id, "/sheets/3/masks"))).status_code == 404
        # Листа нет в БД -> 404.
        assert (await api.get(_url(project.id, revision.id, "/sheets/99/masks"))).status_code == 404


async def test_patch_sheet_status_and_qa_notes(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, revision = await _seed_revision(db_session)
    db_session.add(
        CadMonolithSheet(
            workspace_id=DEV_WORKSPACE_ID,
            project_id=project.id,
            revision_id=revision.id,
            page_index=1,
            sheet_kind="combined",
            extraction_mode="vector_hatch",
            mask_status="ready",
            counts={"wall": 2},
            polygons_storage_key=f"cad/monolith/{revision.id}/p1.json",
            qa_notes=["исходная заметка"],
        )
    )
    await db_session.commit()

    async with build_api(make_context(), settings=FLAG_ON) as api:
        # Без qa_notes: статус меняется, заметки сохраняются.
        first = await api.patch(
            _url(project.id, revision.id, "/sheets/1"),
            json={"mask_status": "needs_review"},
        )
        assert first.status_code == 200
        assert first.json()["mask_status"] == "needs_review"
        assert first.json()["qa_notes"] == ["исходная заметка"]

        # С qa_notes: обновляются и статус, и заметки.
        second = await api.patch(
            _url(project.id, revision.id, "/sheets/1"),
            json={"mask_status": "approved", "qa_notes": ["проверено инженером"]},
        )
        assert second.status_code == 200
        assert second.json()["mask_status"] == "approved"
        assert second.json()["qa_notes"] == ["проверено инженером"]

        # Несуществующий лист -> 404.
        missing = await api.patch(
            _url(project.id, revision.id, "/sheets/7"),
            json={"mask_status": "approved"},
        )
        assert missing.status_code == 404

        # Недопустимый статус в PATCH -> 422.
        invalid = await api.patch(
            _url(project.id, revision.id, "/sheets/1"),
            json={"mask_status": "failed"},
        )
        assert invalid.status_code == 422


async def test_frame_comments_are_scoped_to_sheet_and_survive_reopening(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, revision = await _seed_revision(db_session)
    for page in (1, 2):
        db_session.add(
            CadMonolithSheet(
                workspace_id=DEV_WORKSPACE_ID,
                project_id=project.id,
                revision_id=revision.id,
                page_index=page,
                sheet_kind="combined",
                extraction_mode="vector_hatch",
                counts={"slab": 1},
                polygons_storage_key=f"cad/monolith/{revision.id}/p{page}.json",
                qa_notes=["Диагностика"],
            )
        )
    await db_session.commit()
    url = _url(project.id, revision.id, "/sheets")
    async with build_api(make_context(), settings=FLAG_ON) as api:
        version = (await api.get(url)).json()["sheets"][0]["updated_at"]
        body = {"mask_status": "needs_review", "expected_updated_at": version}
        frame = {"bbox_norm": [0, 0.15, 1, 0.9], "comment": "  Пропущен проём  "}
        for invalid in (
            {"comment": "  "},
            {"bbox_norm": [0, 0, 0, 1]},
            {"bbox_norm": [0, 0, 1, 1.1]},
            {"bbox_norm": [True, 0, 1, 1]},
            {"resolved": True},
        ):
            request = {**body, "add_frame": {**frame, **invalid}}
            assert (await api.patch(f"{url}/1", json=request)).status_code == 422
        for text in ("  Пропущен проём  ", "Проверить край"):
            request = {**body, "add_frame": {**frame, "comment": text}}
            result = await api.patch(f"{url}/1", json=request)
            assert result.is_success, result.text
            body["expected_updated_at"] = result.json()["updated_at"]
        first, second = (await api.get(url)).json()["sheets"]
        assert not second["review_frames"]
        assert first["qa_notes"] == ["Диагностика"]
        frames = first["review_frames"]
        assert [f["comment"] for f in frames] == ["Пропущен проём", "Проверить край"]
        assert not any(f["resolved"] for f in frames)
        for status in ("approved", "needs_review"):
            result = await api.patch(f"{url}/1", json={**body, "mask_status": status})
            assert result.is_success
            body["expected_updated_at"] = result.json()["updated_at"]
            assert result.json()["review_frames"] == [dict(f, resolved=True) for f in frames]


async def test_viewer_reads_but_cannot_patch_and_foreign_workspace_is_404(
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    project, revision = await _seed_revision(db_session)
    other_project, _other_revision = await _seed_revision(db_session, name="Другой проект")
    storage_key = f"cad/monolith/{revision.id}/p1.json"
    await fake_storage.put_bytes(
        storage_key,
        json.dumps({"page_size_pt": [841.89, 595.28], "rotation": 0, "elements": []}).encode(),
        content_type="application/json",
    )
    db_session.add(
        CadMonolithSheet(
            workspace_id=DEV_WORKSPACE_ID,
            project_id=project.id,
            revision_id=revision.id,
            page_index=1,
            sheet_kind="vertical",
            extraction_mode="vector_hatch",
            mask_status="ready",
            polygons_storage_key=storage_key,
        )
    )
    await db_session.commit()

    viewer = make_context(Role.VIEWER, platform_admin=False)
    async with build_api(viewer, settings=FLAG_ON) as reader:
        assert (await reader.get(_url(project.id, revision.id, "/sheets"))).status_code == 200
        assert (
            await reader.get(_url(project.id, revision.id, "/sheets/1/masks"))
        ).status_code == 200
        assert (
            await reader.patch(
                _url(project.id, revision.id, "/sheets/1"),
                json={"mask_status": "approved"},
            )
        ).status_code == 403
        # Ревизия не принадлежит другому проекту -> 404.
        assert (await reader.get(_url(other_project.id, revision.id, "/sheets"))).status_code == 404

    foreign_ctx = make_context(platform_admin=False, workspace_id=second_workspace.id)
    async with build_api(foreign_ctx, settings=FLAG_ON) as foreign:
        assert (await foreign.get(_url(project.id, revision.id, "/sheets"))).status_code == 404
        assert (
            await foreign.get(_url(project.id, revision.id, "/sheets/1/masks"))
        ).status_code == 404
        assert (
            await foreign.patch(
                _url(project.id, revision.id, "/sheets/1"),
                json={"mask_status": "approved"},
            )
        ).status_code == 404
