"""Повторный запуск КР из портала: замена снимка, защита принятых листов, версия движка."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_monolith import CadMonolithSheetMasksRead
from app.core.config import Settings
from app.domain import JobStatus, RegionShape
from app.models import DocumentRevision, Job, Region, Sheet
from app.models.cad_monolith import CadMonolithSheet
from app.services import cad, cad_mask_import, cad_monolith
from app.services import cad_frame_review as frame_review
from app.services.cad_monolith_regions import is_recomputed_note
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_monolith_worker import (
    _base_url,
    _run_worker,
    _set_mode,
    _write_pins,
    monolith_settings,
    monolith_tools,
)
from tests.test_cad_qa import BROKEN_PDF, _upload
from tests.test_cad_slab_preview import _snapshot

__all__ = ["monolith_tools"]

VERSION = "cad_monolith.v0.2"
AUTO = {"stage_mode": "auto_masks"}


def _bundle(pdf: str, pages: int, version: str) -> bytes:
    """Срез с поэтажным расчётом плит: по одному виду на страницу."""
    source = json.loads(_snapshot())
    template = source["document"]["pages"][0]
    view = source["slabs"]["views"]["3.1"]
    document = []
    views = {}
    for n in range(1, pages + 1):
        key = f"{n}.1"
        page = json.loads(json.dumps(template))
        page["page"] = n
        page["elements"][0]["id"] = key
        page["elements"][0]["details"]["view"] = key
        document.append(page)
        floors = [{"floor": n + 2, "top_mm": (n + 2) * 3200, "checked": True}]
        views[key] = {**view, "floors": floors}
    source["slabs"] = {**source["slabs"], "pdf": pdf, "views": views}
    source |= {"pdf": pdf, "document": {"generator_version": version, "pages": document}}
    return json.dumps(source).encode()


async def _snapshot_volume(
    session: AsyncSession,
    storage: FakeObjectStorage,
    api: AsyncClient,
    settings: Settings,
    *,
    pages: int = 1,
    version: str = "cad_monolith.v0.1",
) -> tuple[str, str, Job]:
    """Том, опубликованный командой CAD снимком: запись идёт штатным импортом."""
    project_id, revision_id = await _upload(api, BROKEN_PDF)
    revision = await session.get(DocumentRevision, uuid.UUID(revision_id))
    assert revision is not None
    session.add_all([Sheet(revision_id=revision.id, page_index=n) for n in range(2)])
    await session.flush()
    await cad_mask_import.publish(
        session,
        storage,
        settings,
        uuid.UUID(project_id),
        revision.id,
        _bundle(revision.source_sha256, pages, version),
        None,
    )
    await session.commit()
    report = (await api.get(f"{_base_url(project_id, revision_id)}/sheets")).json()
    job = await session.get(Job, uuid.UUID(report["published_job_id"]))
    assert job is not None
    return project_id, revision_id, job


def _settings(tools: Path, tmp_path: Path) -> Settings:
    settings = monolith_settings(tools, tmp_path)
    _write_pins(tmp_path, tools / "params" / "v1.json", supports_axes_only=True)
    return settings


async def _shown(api: AsyncClient, project_id: str, base: str, job: Job) -> dict[str, Any]:
    """Всё, что владелец видит по тому: листы, маски, «Здание» и предварительный объём."""
    report = (await api.get(f"{base}/sheets")).json()
    building = await api.get(f"/api/v1/projects/{project_id}/cad/building3d/masks")
    estimate = await api.get(f"{base}/slab-estimate?job_id={job.id}")
    masks = await api.get(f"{base}/sheets/1/masks")
    assert {building.status_code, estimate.status_code, masks.status_code} == {200}
    return {
        "sheets": report["sheets"],
        "published": report["published_job_id"],
        "mode": report["published_stage_mode"],
        "building": building.json(),
        "estimate": estimate.json(),
        "masks": masks.json(),
    }


async def test_snapshot_survives_failures_and_is_replaced_only_by_linked_run(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, snapshot = await _snapshot_volume(
            db_session, fake_storage, api, settings
        )
        base = _base_url(project_id, revision_id)
        before = await _shown(api, project_id, base, snapshot)
        assert before["mode"] == "mask_snapshot"
        assert before["building"]["preview"]["total_m3"] > 0
        assert before["sheets"][0]["has_mask_3d"]
        objects = dict(fake_storage.objects)

        for body in (
            AUTO,
            {"force": True},
            {"stage_mode": "axes_only"},
            {**AUTO, "previous_job_id": str(uuid.uuid4())},
        ):
            assert (await api.post(f"{base}/jobs", json=body)).status_code == 409

        # Замечание человека, оставленное на снимке.
        note = await api.patch(
            f"{base}/sheets/1",
            json={
                "mask_status": "needs_review",
                "expected_updated_at": before["sheets"][0]["updated_at"],
                "qa_notes": ["Проверить узел"],
            },
        )
        assert note.status_code == 200
        before = await _shown(api, project_id, base, snapshot)

        linked = {**AUTO, "previous_job_id": str(snapshot.id)}
        for _ in range(2):
            _set_mode(monolith_tools, "fail")
            queued = await api.post(f"{base}/jobs", json=linked)
            assert queued.status_code == 202, queued.text
            assert (await api.post(f"{base}/jobs", json=linked)).status_code == 409
            assert await _shown(api, project_id, base, snapshot) == before
            failed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
            assert failed.status is JobStatus.FAILED
            assert await _shown(api, project_id, base, snapshot) == before

        _set_mode(monolith_tools, "extended")
        queued = await api.post(f"{base}/jobs", json=linked)
        rebuilt = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert rebuilt.status is JobStatus.SUCCEEDED, rebuilt.error_message
        report = (await api.get(f"{base}/sheets")).json()
        assert report["published_job_id"] == str(rebuilt.id)
        assert report["published_stage_mode"] == "auto_masks"
        assert report["generator_version"] == report["current_generator_version"] == VERSION
        assert [s["mask_status"] for s in report["sheets"]] == ["needs_review"] * 2
        assert "Проверить узел" in report["sheets"][0]["qa_notes"]
        masks = (await api.get(f"{base}/sheets/1/masks")).json()
        assert masks["elements"][0]["element_class"] == "wall"
        assert masks["generator_version"] == VERSION

        # Расчёт плит снимка к новым маскам не относится и сам не переносится.
        building = await api.get(f"/api/v1/projects/{project_id}/cad/building3d/masks")
        assert building.json()["preview"] is None
        assert (await api.get(f"{base}/slab-estimate?job_id={snapshot.id}")).status_code == 409

        # Снимок остаётся в базе и хранилище, но основой нового запуска быть уже не может.
        await db_session.refresh(snapshot)
        assert snapshot.status is JobStatus.SUCCEEDED
        assert objects.items() <= fake_storage.objects.items()
        assert (await api.post(f"{base}/jobs", json=linked)).status_code == 409


async def test_snapshot_refresh_needs_masks_on_every_previous_page(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, snapshot = await _snapshot_volume(
            db_session, fake_storage, api, settings, pages=2
        )
        base = _base_url(project_id, revision_id)
        before = await _shown(api, project_id, base, snapshot)
        _set_mode(monolith_tools, "closed")
        body = {**AUTO, "previous_job_id": str(snapshot.id)}
        queued = await api.post(f"{base}/jobs", json=body)
        failed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert failed.status is JobStatus.FAILED
        assert "на страницах 2." in (failed.error_message or "")
        assert await _shown(api, project_id, base, snapshot) == before


async def test_snapshot_refresh_with_recognized_plan_regions(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    """Боевой случай: у листов тома есть рамки планов, оси читаются отдельным проходом."""
    settings = _settings(monolith_tools, tmp_path)
    _write_pins(
        tmp_path,
        monolith_tools / "params" / "v1.json",
        supports_axes_only=True,
        supports_plan_regions=True,
    )
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, snapshot = await _snapshot_volume(
            db_session, fake_storage, api, settings
        )
        sheet = await db_session.scalar(
            select(Sheet).where(Sheet.revision_id == uuid.UUID(revision_id), Sheet.page_index == 0)
        )
        assert sheet is not None
        db_session.add(
            Region(
                sheet_id=sheet.id,
                external_block_id="plan",
                ordinal=1,
                block_type="image",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.0, 0.0, 0.8, 0.8],
                raw_content_md="План стен",
                legacy_metadata={"type": "план"},
            )
        )
        await db_session.commit()
        base = _base_url(project_id, revision_id)
        _set_mode(monolith_tools, "closed")
        body = {**AUTO, "previous_job_id": str(snapshot.id)}
        queued = await api.post(f"{base}/jobs", json=body)
        rebuilt = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert rebuilt.status is JobStatus.SUCCEEDED, rebuilt.error_message
        report = (await api.get(f"{base}/sheets")).json()
        assert report["published_job_id"] == str(rebuilt.id)
        # Второй лист без рамок не исключается: его тоже читают по PDF.
        assert [s["page_index"] for s in report["sheets"]] == [1, 2]
        masks = (await api.get(f"{base}/sheets/1/masks")).json()
        assert masks["generator_version"] == VERSION
        assert masks["region_grids"][0]["axes"]["x_pt"] == {"1": 100.0, "2": 400.0}


@pytest.mark.parametrize("moment", ["before", "during"])
async def test_accepted_sheet_is_never_overwritten(
    moment: str,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, snapshot = await _snapshot_volume(
            db_session, fake_storage, api, settings
        )
        base = _base_url(project_id, revision_id)
        body = {**AUTO, "previous_job_id": str(snapshot.id)}
        sheet = (await api.get(f"{base}/sheets")).json()["sheets"][0]
        accept = {"mask_status": "approved", "expected_updated_at": sheet["updated_at"]}
        if moment == "before":
            assert (await api.patch(f"{base}/sheets/1", json=accept)).status_code == 200
            refused = await api.post(f"{base}/jobs", json=body)
            assert refused.status_code == 409
            assert "принятые листы" in refused.text
            return
        _set_mode(monolith_tools, "extended")
        queued = await api.post(f"{base}/jobs", json=body)
        assert (await api.patch(f"{base}/sheets/1", json=accept)).status_code == 200
        accepted = await _shown(api, project_id, base, snapshot)
        failed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert failed.status is JobStatus.FAILED
        assert await _shown(api, project_id, base, snapshot) == accepted
        assert accepted["sheets"][0]["mask_status"] == "approved"


async def test_version_belongs_to_the_publication_of_the_open_masks(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job = await _snapshot_volume(
            db_session, fake_storage, api, settings
        )
        url = f"{_base_url(project_id, revision_id)}/sheets/1/masks"
        assert job.finished_at is not None

        async def origin() -> tuple[object, object, bool]:
            response = await api.get(url)
            assert response.status_code == 200, response.text
            data = response.json()
            built = data["masks_built_at"]
            return (
                data["generator_version"],
                data["current_generator_version"],
                built is not None and datetime.fromisoformat(built) == job.finished_at,
            )

        # Новый снимок несёт версию документа, прежние снимки — нет.
        assert await origin() == ("cad_monolith.v0.1", VERSION, True)
        payload = dict(job.payload)
        job.payload = {k: v for k, v in payload.items() if k != "generator_version"}
        await db_session.commit()
        assert await origin() == (None, VERSION, True)
        job.payload = {**payload, "generator_version": "чужой текст"}
        await db_session.commit()
        assert await origin() == (None, VERSION, True)

        # Контуры, перенесённые из более ранней публикации, версией задания не помечаются.
        result = dict(payload["cad_result"])
        job.payload = {**payload, "cad_result": {**result, "legacy_view_pages": [1]}}
        await db_session.commit()
        assert await origin() == (None, VERSION, False)
        report = (await api.get(url.removesuffix("/1/masks"))).json()
        assert report["generator_version"] is None and report["masks_built_at"]

        # Файл масок записала другая публикация.
        job.payload = payload
        await db_session.commit()
        assert await origin() == ("cad_monolith.v0.1", VERSION, True)
        sheet = await db_session.get(
            CadMonolithSheet,
            uuid.UUID((await api.get(url.removesuffix("/1/masks"))).json()["sheets"][0]["id"]),
        )
        assert sheet is not None and sheet.polygons_storage_key
        own = sheet.polygons_storage_key
        foreign = own.replace(str(job.id), str(uuid.uuid4()))
        await fake_storage.put_bytes(
            foreign, fake_storage.objects[own], content_type="application/json"
        )
        sheet.polygons_storage_key = foreign
        await db_session.commit()
        assert await origin() == (None, VERSION, False)

        # Недоступный пин не мешает смотреть маски.
        sheet.polygons_storage_key = own
        await db_session.commit()
        await asyncio.to_thread(Path(settings.cad_engine_pins).unlink)
        assert await origin() == ("cad_monolith.v0.1", None, True)


def test_version_label_does_not_invalidate_frame_reports() -> None:
    source = frame_review.Source(
        workspace=uuid.uuid4(),
        project=uuid.uuid4(),
        revision=uuid.uuid4(),
        pdf="a" * 64,
        publication=uuid.uuid4(),
        page=1,
        updated=datetime(2026, 12, 16, tzinfo=UTC),
        frames=[],
        exclude=[],
        identity="cad-frame:test",
    )
    masks = CadMonolithSheetMasksRead(
        revision_id=source.revision,
        page_index=1,
        sheet_kind="horizontal",
        mask_status="needs_review",
        page_size_pt=[100, 100],
        rotation=0,
        window_pt=None,
        elements=[],
    )
    plain = source.cli_input(masks)
    marked = masks.model_copy(
        update={
            "generator_version": VERSION,
            "current_generator_version": "cad_monolith.v0.3",
            "masks_built_at": source.updated,
        }
    )
    assert source.cli_input(marked) == plain
    assert "generator_version" not in json.loads(plain)["page"]


def test_recorded_version_accepts_only_engine_like_text() -> None:
    assert cad_monolith.recorded_version("cad_monolith.v0.20") == "cad_monolith.v0.20"
    for raw in (None, 20, "", "v 0.20", "x" * 49):
        assert cad_monolith.recorded_version(raw) is None


async def _auto_volume(
    session: AsyncSession,
    storage: FakeObjectStorage,
    api: AsyncClient,
    settings: Settings,
    tools: Path,
    mode: str = "closed",
) -> tuple[str, str, Job]:
    """Том, построенный авторазбором из портала."""
    project_id, revision_id = await _upload(api, BROKEN_PDF)
    _set_mode(tools, mode)
    base = _base_url(project_id, revision_id)
    queued = await api.post(f"{base}/jobs", json=AUTO)
    job = await _run_worker(session, storage, settings, queued.json()["job_id"])
    assert job.status is JobStatus.SUCCEEDED, job.error_message
    return project_id, base, job


def _new_version(tools: Path, tmp_path: Path, version: str, x: int) -> None:
    """Следующий выпуск движка: другая версия в пине и другой край стены."""
    script = tools / "run_monolith.py"
    text = script.read_text(encoding="utf-8")
    pins = tmp_path / "pins.json"
    old = json.loads(pins.read_text(encoding="utf-8"))["generators"]["cad_monolith"][
        "generator_version"
    ]
    script.write_text(
        text.replace(f'else "{old}"', f'else "{version}"').replace(
            'if mode == "changed_closed":',
            f'pages[0]["elements"][0]["polygons_pt"][0][0][1][0] = {x}\n'
            'if mode == "changed_closed":',
        ),
        encoding="utf-8",
    )
    pins.write_text(pins.read_text(encoding="utf-8").replace(old, version), encoding="utf-8")


async def test_auto_volume_is_replaced_again_and_again_with_new_outlines(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, base, job = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        # Ранний том: часть листов числится перенесённой без пересчёта.
        result = cad.result_of(job)
        job.payload = {**job.payload, "cad_result": {**result, "legacy_view_pages": [1]}}
        await db_session.commit()
        report = (await api.get(f"{base}/sheets")).json()
        assert report["generator_version"] is None and report["edited_sheets"] == 0
        sheet = report["sheets"][0]
        frame = {
            "bbox_norm": [0.1, 0.1, 0.2, 0.2],
            "comment": "Край стены",
            "snapshot_id": str(job.id),
        }
        for body in (
            {"mask_status": "needs_review", "qa_notes": ["Проверить узел"]},
            {"mask_status": "needs_review", "add_frame": frame},
            {"mask_status": "ready"},
        ):
            edit = await api.patch(
                f"{base}/sheets/1", json={**body, "expected_updated_at": sheet["updated_at"]}
            )
            assert edit.status_code == 200, edit.text
            sheet = edit.json()

        for version, x in (("cad_monolith.v0.20", 90), ("cad_monolith.v0.21", 80)):
            _new_version(monolith_tools, tmp_path, version, x)
            shown = (await api.get(f"{base}/sheets")).json()
            assert shown["edited_sheets"] == 1
            stale = await api.get(f"{base}/sheets/1/masks")
            assert stale.json()["generator_version"] != version
            body = {**AUTO, "previous_job_id": str(job.id)}
            queued = await api.post(f"{base}/jobs", json=body)
            assert queued.status_code == 202, queued.text
            previous, job = (
                job,
                await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"]),
            )
            assert job.status is JobStatus.SUCCEEDED, job.error_message
            result = cad.result_of(job)
            assert result["legacy_view_pages"] == [] and "binding_sha256" not in result
            assert result["polygons_sha256"]["1"] != cad.result_of(previous)["polygons_sha256"]["1"]

            masks = (await api.get(f"{base}/sheets/1/masks")).json()
            assert masks["elements"][0]["polygons_pt"][0][0][1] == [x, 10]
            assert masks["generator_version"] == masks["current_generator_version"] == version
            report = (await api.get(f"{base}/sheets")).json()
            assert report["published_job_id"] == str(job.id)
            assert report["generator_version"] == version
            (row, _) = report["sheets"]
            assert row["mask_status"] == "needs_review"
            assert "Проверить узел" in row["qa_notes"]
            assert row["review_frames"][0]["snapshot_id"] != str(job.id)

            # «Здание» и расчёт относятся только к новой публикации.
            building = await api.get(f"/api/v1/projects/{project_id}/cad/building3d/masks")
            (source,) = building.json()["sources"]
            assert (source["job_id"], source["sha256"]) == (
                str(job.id),
                result["monolith_pages_sha256"],
            )
            estimate = f"{base}/slab-estimate?job_id="
            assert (await api.get(f"{estimate}{previous.id}")).status_code == 409
            assert (await api.get(f"{estimate}{job.id}")).status_code == 200
            assert (await api.post(f"{base}/jobs", json=body)).status_code == 409


@pytest.mark.parametrize("moment", ["approved", "accepted_during", "noted_during"])
async def test_auto_volume_keeps_human_decisions(
    moment: str,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, base, job = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        sheet = (await api.get(f"{base}/sheets")).json()["sheets"][0]
        change: dict[str, object] = {"mask_status": "approved"}
        if moment == "noted_during":
            change = {"mask_status": "needs_review", "qa_notes": ["Проверить узел"]}
        change["expected_updated_at"] = sheet["updated_at"]
        body = {**AUTO, "previous_job_id": str(job.id)}
        _set_mode(monolith_tools, "changed_closed")
        if moment == "approved":
            assert (await api.patch(f"{base}/sheets/1", json=change)).status_code == 200
            assert (await api.post(f"{base}/jobs", json=body)).status_code == 409
            return
        queued = await api.post(f"{base}/jobs", json=body)
        assert (await api.patch(f"{base}/sheets/1", json=change)).status_code == 200
        before = await _shown(api, project_id, base, job)
        failed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert failed.status is JobStatus.FAILED
        assert "изменились во время" in (failed.error_message or "")
        assert await _shown(api, project_id, base, job) == before


@pytest.mark.parametrize("failure", ["fail", "closed"])
async def test_auto_volume_stays_when_new_masks_are_incomplete(
    failure: str,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, base, job = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools, "extended"
        )
        before = await _shown(api, project_id, base, job)
        _set_mode(monolith_tools, failure)
        body = {**AUTO, "previous_job_id": str(job.id)}
        queued = await api.post(f"{base}/jobs", json=body)
        failed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert failed.status is JobStatus.FAILED
        if failure == "closed":
            assert "Нет новых контуров на страницах 2." in (failed.error_message or "")
        assert await _shown(api, project_id, base, job) == before


@pytest.mark.parametrize("mark", [None, "undone", "legacy", "note", "frame", "status"])
async def test_empty_sheet_outside_the_new_selection_leaves_unless_a_person_marked_it(
    mark: str | None,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    """Прежний движок взял лист без контуров, новый его планом не считает."""
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, base, job = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        empty = (await api.get(f"{base}/sheets")).json()["sheets"][1]
        assert (empty["page_index"], empty["has_masks"]) == (2, False)
        row = await db_session.scalar(
            select(CadMonolithSheet).where(CadMonolithSheet.page_index == 2)
        )
        assert row is not None
        engine = empty["qa_notes"]
        assert engine and empty["marks"] == []
        shown_marks = {
            "note": ["Это не план"],
            "frame": ["Рамка №1: Узел"],
            "status": ["Статус «Контуры готовы»"],
            # Пометки прежних публикаций не записаны отдельно: решает человек.
            "legacy": [note for note in engine if not is_recomputed_note(note)],
        }.get(mark or "", [])
        if mark in ("undone", "legacy", "note"):
            # Человек дописывает к пометкам движка своё, а потом может и убрать.
            for notes in [[*engine, "Это не план"], engine][: 1 if mark == "note" else 2]:
                body = {
                    "mask_status": "needs_review",
                    "expected_updated_at": empty["updated_at"],
                    "qa_notes": notes,
                }
                edit = await api.patch(f"{base}/sheets/2", json=body)
                assert edit.status_code == 200, edit.text
                empty = edit.json()
        elif mark == "status":
            body = {"mask_status": "ready", "expected_updated_at": empty["updated_at"]}
            assert (await api.patch(f"{base}/sheets/2", json=body)).status_code == 200
        elif mark == "frame":
            row.review_frames = [{"bbox_norm": [0.1, 0.1, 0.2, 0.2], "comment": "Узел"}]
            await db_session.commit()
        if mark == "legacy":
            result = {k: v for k, v in cad.result_of(job).items() if k != "auto_notes"}
            job.payload = {**job.payload, "cad_result": result}
            await db_session.commit()
        before = await _shown(api, project_id, base, job)
        assert before["sheets"][1]["marks"] == shown_marks
        # Убранное замечание — не отметка: предупреждать о нём перед повтором незачем.
        report = (await api.get(f"{base}/sheets")).json()
        assert report["edited_sheets"] == int(bool(shown_marks))

        script = monolith_tools / "run_monolith.py"
        text = script.read_text(encoding="utf-8")
        script.write_text(
            text.replace("if args.pages:\n", "pages = pages[:1]\nif args.pages:\n", 1),
            encoding="utf-8",
        )
        body = {**AUTO, "previous_job_id": str(job.id)}
        queued = await api.post(f"{base}/jobs", json=body)
        rebuilt = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        if shown_marks:
            assert rebuilt.status is JobStatus.FAILED
            assert "листы с замечаниями на страницах 2." in (rebuilt.error_message or "")
            assert "«Снять отметки»" in (rebuilt.error_message or "")
            assert await _shown(api, project_id, base, job) == before

            body = {
                "mask_status": "needs_review",
                "expected_updated_at": before["sheets"][1]["updated_at"],
                "clear_marks": True,
            }
            cleared = await api.patch(f"{base}/sheets/2", json=body)
            assert cleared.status_code == 200, cleared.text
            assert cleared.json()["marks"] == []
            # Пометки движка остаются до следующего построения.
            left = [note for note in engine if note not in shown_marks]
            assert cleared.json()["qa_notes"] == left
            body = {**AUTO, "previous_job_id": str(job.id)}
            queued = await api.post(f"{base}/jobs", json=body)
            rebuilt = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert rebuilt.status is JobStatus.SUCCEEDED, rebuilt.error_message
        after = await _shown(api, project_id, base, rebuilt)
        assert [s["page_index"] for s in after["sheets"]] == [1]

        # Реестр и публикация снова об одних листах: следующий повтор не блокируется.
        body = {**AUTO, "previous_job_id": str(rebuilt.id)}
        queued = await api.post(f"{base}/jobs", json=body)
        again = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert again.status is JobStatus.SUCCEEDED, again.error_message


async def test_rebuild_drops_outdated_notes_of_the_engine_and_keeps_human_ones(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        _, base, job = await _auto_volume(db_session, fake_storage, api, settings, monolith_tools)
        sheet = (await api.get(f"{base}/sheets")).json()["sheets"][0]
        stale = [
            "Проверьте оси отдельных видов",
            "Не найден устойчивый замкнутый периметр плиты",
            "Вид не построен: нет масок по локальным сеткам",
            "Вид 1.1: не найдена плита",
        ]
        human = ["Вид 1.1: не найдена плита у лифта, дорисовать", "Оси сверены"]
        body = {
            "mask_status": "needs_review",
            "expected_updated_at": sheet["updated_at"],
            "qa_notes": [*stale, *human],
        }
        assert (await api.patch(f"{base}/sheets/1", json=body)).status_code == 200
        queued = await api.post(f"{base}/jobs", json={**AUTO, "previous_job_id": str(job.id)})
        rebuilt = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert rebuilt.status is JobStatus.SUCCEEDED, rebuilt.error_message
        notes = (await api.get(f"{base}/sheets")).json()["sheets"][0]["qa_notes"]
        assert not set(stale) & set(notes) and set(human) <= set(notes)


async def test_snapshot_import_remembers_sheets_a_person_marked(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    """Авторазбор, замечание человека, снимок команды CAD, снова авторазбор."""
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, base, job = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools, "extended"
        )
        sheet = (await api.get(f"{base}/sheets")).json()["sheets"][0]
        body = {
            "mask_status": "ready",
            "expected_updated_at": sheet["updated_at"],
            "qa_notes": ["Проверить узел"],
        }
        assert (await api.patch(f"{base}/sheets/1", json=body)).status_code == 200

        revision = await db_session.get(DocumentRevision, uuid.UUID(job.payload["revision_id"]))
        assert revision is not None
        db_session.add_all([Sheet(revision_id=revision.id, page_index=n) for n in range(2)])
        await db_session.flush()
        await cad_mask_import.publish(
            db_session,
            fake_storage,
            settings,
            uuid.UUID(project_id),
            revision.id,
            _bundle(revision.source_sha256, 2, "cad_monolith.v0.1"),
            cad.result_of(job)["monolith_pages_sha256"],
        )
        await db_session.commit()
        report = (await api.get(f"{base}/sheets")).json()
        assert report["published_stage_mode"] == "mask_snapshot"
        assert report["edited_sheets"] == 1
        assert "Проверить узел" in report["sheets"][0]["qa_notes"]

        body = {**AUTO, "previous_job_id": report["published_job_id"]}
        queued = await api.post(f"{base}/jobs", json=body)
        rebuilt = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert rebuilt.status is JobStatus.SUCCEEDED, rebuilt.error_message
        assert rebuilt.payload["edited_pages"] == [1]
        report = (await api.get(f"{base}/sheets")).json()
        assert report["edited_sheets"] == 1
        assert "Проверить узел" in report["sheets"][0]["qa_notes"]


async def test_first_snapshot_of_a_volume_has_no_marked_sheets(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, snapshot = await _snapshot_volume(
            db_session, fake_storage, api, settings
        )
        assert snapshot.payload["edited_pages"] == []
        base = _base_url(project_id, revision_id)
        assert (await api.get(f"{base}/sheets")).json()["edited_sheets"] == 0


async def test_marks_are_cleared_only_on_a_sheet_without_outlines(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        _, base, _ = await _auto_volume(db_session, fake_storage, api, settings, monolith_tools)
        built, empty = (await api.get(f"{base}/sheets")).json()["sheets"]
        body = {"mask_status": "needs_review", "clear_marks": True}
        shown = {**body, "expected_updated_at": built["updated_at"]}
        assert (await api.patch(f"{base}/sheets/1", json=shown)).status_code == 409
        for bad in (
            body,
            {**body, "expected_updated_at": empty["updated_at"], "qa_notes": []},
            {**body, "expected_updated_at": empty["updated_at"], "mask_status": "ready"},
        ):
            assert (await api.patch(f"{base}/sheets/2", json=bad)).status_code == 422


@pytest.mark.parametrize("recognized", [False, True])
async def test_volume_names_a_recognized_plan_without_masks(
    recognized: bool,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    """Движок вид листа не определил: план это или разрез, говорит распознавание."""
    settings = _settings(monolith_tools, tmp_path)
    script = monolith_tools / "run_monolith.py"
    text = script.read_text(encoding="utf-8")
    unknown = 'pages[1].update(sheet={}, status="sheet_kind_unknown")\n'
    script.write_text(
        text.replace("if args.pages:\n", f"{unknown}if args.pages:\n", 1), encoding="utf-8"
    )
    async with build_api(make_context(), settings=settings) as api:
        _, base, job = await _auto_volume(db_session, fake_storage, api, settings, monolith_tools)
        if recognized:
            result = {**cad.result_of(job), "region_axis_pages": [2]}
            job.payload = {**job.payload, "cad_result": result}
            await db_session.commit()
        estimate = (await api.get(f"{base}/slab-estimate?job_id={job.id}")).json()
        volumes = estimate["sheet_volumes"]
        assert volumes["unmasked_pages"] == ([2] if recognized else [])
        assert volumes["other_pages"] == ([] if recognized else [2])
        named = [gap["reason"] for gap in volumes["not_counted"] if gap["page"] == 2]
        assert len(named) == int(recognized)
