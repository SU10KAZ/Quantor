"""Рамка → задание проверки → отдельный отчёт. Реальные PDF в тесты не входят."""

import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import HANDLERS, frame_review
from app.contracts.cad_frame_review import CadFrameReviewRead, FrameReport
from app.core.workspace import DEV_WORKSPACE_ID
from app.domain import JobStatus, JobType, Role
from app.models import CadMonolithSheet, Job, Sheet
from app.services import cad_frame_review, cad_monolith, jobs
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_monolith_api import FLAG_OFF, FLAG_ON, _seed_revision, _url

PDF = b"%PDF-1.4 synthetic input"
RING = [[10, 10], [50, 10], [90, 10], [90, 90], [10, 90], [10, 10]]
MASK = json.dumps(
    {
        "page_size_pt": [100, 100],
        "window_pt": None,
        "plan_regions_norm": [[0, 0, 1, 1]],
        "elements": [
            {
                "element_class": "foundation",
                "id": "A",
                "polygons_pt": [[RING]],
                "details": {"roi": 1, "view": "1.1"},
            }
        ],
    }
).encode()


async def setup_sheet(
    session: AsyncSession, storage: FakeObjectStorage
) -> tuple[str, Job, CadMonolithSheet]:
    project, revision = await _seed_revision(session)
    revision.source_sha256 = hashlib.sha256(PDF).hexdigest()
    session.add(Sheet(revision_id=revision.id, page_index=0))
    publication = Job(
        id=uuid.uuid4(),
        project_id=project.id,
        workspace_id=DEV_WORKSPACE_ID,
        job_type=JobType.CAD_MONOLITH,
        status=JobStatus.SUCCEEDED,
        attempt=1,
        payload={
            "revision_id": str(revision.id),
            "stage_mode": "auto_masks",
            "cad_result": {
                "attempt": 1,
                "input_sha256": revision.source_sha256,
                "polygons_sha256": {"1": hashlib.sha256(MASK).hexdigest()},
                "model_pages": [1],
            },
        },
    )
    key = cad_monolith.masks_storage_key(
        DEV_WORKSPACE_ID, project.id, revision.id, publication.id, 1, 1
    )
    sheet = CadMonolithSheet(
        project_id=project.id,
        workspace_id=DEV_WORKSPACE_ID,
        revision_id=revision.id,
        page_index=1,
        sheet_kind="foundation",
        extraction_mode="revit_raster_tiles",
        counts={"foundation": 1},
        mask_status="needs_review",
        polygons_storage_key=key,
    )
    session.add_all([publication, sheet])
    await session.commit()
    await storage.put_bytes(key, MASK, content_type="application/json")
    await storage.put_bytes(revision.storage_key, PDF, content_type="application/pdf")
    return _url(project.id, revision.id, "/sheets/1"), publication, sheet


async def test_scope_and_manual_run(
    db_session: AsyncSession, fake_storage: FakeObjectStorage, build_api: Callable[..., AsyncClient]
) -> None:
    url, publication, sheet = await setup_sheet(db_session, fake_storage)
    url += "/frame-review"
    sheet.review_frames = [
        {"snapshot_id": str(publication.id), "comment": "Обводка", "bbox_norm": [0, 0, 1, 1]}
    ]
    await db_session.commit()
    await db_session.refresh(sheet)
    body = {"snapshot_id": str(publication.id), "expected_updated_at": sheet.updated_at.isoformat()}
    async with build_api(make_context(), settings=FLAG_OFF) as api:
        assert (await api.get(url)).status_code == 403
        assert (await api.post(url, json=body)).status_code == 403
    async with build_api(make_context(Role.VIEWER), settings=FLAG_ON) as api:
        assert (await api.get(url)).json()["status"] == "idle"
        assert (await api.post(url, json=body)).status_code == 403
    async with build_api(make_context(), settings=FLAG_ON) as api:
        other = url.replace(str(sheet.revision_id), str(uuid.uuid4()))
        assert (await api.get(other)).status_code == 404
        assert (await api.post(other, json=body)).status_code == 404
        stale = {**body, "snapshot_id": str(uuid.uuid4())}
        assert (await api.post(url, json=stale)).is_error
        assert (await api.post(url, json={**body, "entries": []})).status_code == 422
        assert (await api.get(url)).json()["status"] == "idle"
        for _ in range(2):
            assert (await api.post(url, json=body)).json()["status"] == "queued"
        assert len(list(await db_session.scalars(select(Job)))) == 2


async def test_replaced_volume_hides_previous_outline(
    db_session: AsyncSession, fake_storage: FakeObjectStorage, build_api: Callable[..., AsyncClient]
) -> None:
    """После замены тома вариант обводки прежних контуров не показывается и не запускается."""
    url, old, sheet = await setup_sheet(db_session, fake_storage)
    url += "/frame-review"
    sheet.review_frames = [
        {"snapshot_id": str(old.id), "comment": "Обводка", "bbox_norm": [0, 0, 1, 1]}
    ]
    await db_session.commit()
    await db_session.refresh(sheet)
    body = {"snapshot_id": str(old.id), "expected_updated_at": sheet.updated_at.isoformat()}
    async with build_api(make_context(), settings=FLAG_ON) as api:
        assert (await api.post(url, json=body)).json()["status"] == "queued"
        new = Job(
            id=uuid.uuid4(),
            project_id=old.project_id,
            workspace_id=old.workspace_id,
            job_type=JobType.CAD_MONOLITH,
            status=JobStatus.SUCCEEDED,
            attempt=1,
            created_at=old.created_at + timedelta(minutes=1),
            payload={**old.payload, "previous_job_id": str(old.id), "replace_masks": True},
        )
        db_session.add(new)
        sheet.polygons_storage_key = cad_monolith.masks_storage_key(
            DEV_WORKSPACE_ID, sheet.project_id, sheet.revision_id, new.id, 1, 1
        )
        await db_session.commit()
        await fake_storage.put_bytes(
            sheet.polygons_storage_key, MASK, content_type="application/json"
        )
        await db_session.refresh(sheet)
        assert (await api.get(url)).json()["status"] == "unavailable"
        body["expected_updated_at"] = sheet.updated_at.isoformat()
        assert (await api.post(url, json=body)).is_error


@pytest.mark.parametrize(
    "failure",
    [
        "",
        "pdf",
        "mask",
        "frame",
        "lease",
        "stale",
        "oversize",
        "during_read",
        "input",
        "disabled",
        "detached",
        "duplicate",
        "stair",
    ],
)
async def test_frame_lifecycle(
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    build_api: Callable[..., AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    url, publication, sheet = await setup_sheet(db_session, fake_storage)
    report_url = url + "/frame-review"
    if failure == "stair":
        key = sheet.polygons_storage_key
        assert key
        data = json.loads(MASK)
        data["elements"].append(
            {
                "id": "stair",
                "element_class": "stair_review",
                "polygons_pt": [[[[35, 12], [50, 12], [50, 15], [35, 12]]]],
            }
        )
        fake_storage.objects[key] = json.dumps(data).encode()
        publication.payload = {
            **publication.payload,
            "cad_result": {
                **publication.payload["cad_result"],
                "polygons_sha256": {"1": hashlib.sha256(fake_storage.objects[key]).hexdigest()},
            },
        }
        await db_session.commit()
    frame = {
        "snapshot_id": str(publication.id),
        "comment": "Проверить грань",
        "bbox_norm": [0.3, 0.05, 0.7, 0.2],
    }
    original_objects = dict(fake_storage.objects)
    async with build_api(make_context(), settings=FLAG_ON) as api:
        assert (await api.get(report_url)).json()["status"] == "unavailable"
        response = await api.patch(
            url,
            json={
                "add_frame": frame,
                "mask_status": "needs_review",
                "expected_updated_at": sheet.updated_at.isoformat(),
            },
        )
        assert response.is_success, response.text
        assert (await api.get(report_url)).json()["status"] == "queued"
        version = response.json()["updated_at"]
        job = await jobs.claim(
            db_session,
            worker_id="test",
            job_types=[JobType.CAD_OUTLINE_REVIEW.value],
            lease_seconds=60,
        )
        assert job and job.payload["snapshot_id"] == str(publication.id)
        assert "comment" not in json.dumps(job.payload)
        await db_session.commit()
        assert (await api.get(report_url)).json()["status"] == "running"
        if failure in ("pdf", "mask"):
            key = next(
                k for k in original_objects if k.endswith(".pdf" if failure == "pdf" else ".json")
            )
            fake_storage.objects[key] += b" "

        async def run(
            session: AsyncSession,
            task: Job,
            owner: str,
            attempt: int,
            argv: list[str],
            **kwargs: object,
        ) -> tuple[int, bytes]:
            assert failure not in ("pdf", "mask", "disabled")
            root = Path(argv[-1])
            data = json.loads((root / "input.json").read_bytes())
            assert (root / "input.pdf").read_bytes() == PDF
            assert data["frames"][0]["comment"] == frame["comment"]
            if failure == "lease":
                task.worker_id = "other"
                await session.commit()
            if failure == "stale":
                sheet.qa_notes = ["Изменён лист"]
                await session.commit()
            proposal = {
                "schema": "review.geometry.v1",
                "check": "geometry-verified",
                "source": "test",
                "pdf": data["pdf"],
                "publication": data["job"],
                "revision": str(sheet.revision_id),
                "updatedAt": version,
                "page": 1,
                "size": [100, 100],
                "rotation": 0,
                "index": 0,
                "frame": [0, 0, 1, 1] if failure == "frame" else frame["bbox_norm"],
                "maskId": "A",
                "kind": "foundation",
                "original": [RING],
                "variant": [[RING[0], [40, 10], [50, 11], [60, 10], *RING[2:]]],
            }
            entry = {"review_only": True, "accepted": False, "proposal": proposal}
            if failure == "detached":
                proposal["variant"] = [[RING[0], [40, 11], [50, 11], [60, 10], *RING[2:]]]
            if failure == "duplicate":
                proposal["variant"] = [[RING[0], [40, 10], [40, 10], [60, 10], *RING[2:]]]
            raw = json.dumps({"entries": [entry], "holds": []}).encode()
            (root / "review.json").write_bytes(
                raw + (b" " * 1048576 if failure == "oversize" else b"")
            )
            return 0, b""

        monkeypatch.setattr(frame_review, "_run_while_owned", run)
        await HANDLERS[job.job_type](
            db_session,
            job,
            fake_storage,
            clean_settings(
                cad_engine_python="test",
                feature_flags="cad.export=false" if failure == "disabled" else "cad.export=true",
            ),
        )
        await db_session.commit()
        if failure == "input":
            job.payload = {**job.payload, "input_sha256": "0" * 64}
            await db_session.commit()
        if failure == "during_read":
            stream = fake_storage.iter_stream

            async def close_in_parallel(
                key: str, *, chunk_size: int = 1024 * 1024
            ) -> AsyncIterator[bytes]:
                async for chunk in stream(key, chunk_size=chunk_size):
                    yield chunk
                if key.endswith("/review.json"):
                    async with AsyncSession(db_session.bind) as writer:
                        await writer.execute(
                            update(CadMonolithSheet)
                            .where(CadMonolithSheet.id == sheet.id)
                            .values(mask_status="approved")
                        )
                        await writer.commit()

            monkeypatch.setattr(fake_storage, "iter_stream", close_in_parallel)
        result = (await api.get(report_url)).json()
        if failure:
            assert result["status"] == {
                "lease": "running",
                "stale": "idle",
                "during_read": "unavailable",
            }.get(failure, "failed")
            assert not result["entries"]
            return
        assert result["status"] == "ready"
        assert result["entries"][0]["proposal"]["schema"] == "review.geometry.v1"
        assert all(fake_storage.objects[k] == v for k, v in original_objects.items())
        assert len(fake_storage.objects) == len(original_objects) + 1
        assert sheet.mask_status == "needs_review"
        assert sheet.review_frames == [{**frame, "edge_ids": []}]
        key = next(k for k in fake_storage.objects if k.endswith("/review.json"))
        fake_storage.objects[key] += b" "
        assert (await api.get(report_url)).json()["status"] == "failed"
        closed = await api.patch(
            url, json={"mask_status": "approved", "expected_updated_at": version}
        )
        assert closed.is_success
        assert (await api.get(report_url)).json()["status"] == "unavailable"


@pytest.mark.parametrize("indices", [[0, 0], [1], [64], [-1], [0, 2]])
def test_incomplete_or_duplicate_results(indices: list[int]) -> None:
    with pytest.raises(ValidationError):
        FrameReport.model_validate(
            {"entries": [], "holds": [{"index": i, "reason": "ambiguous"} for i in indices]}
        )


@pytest.mark.parametrize("width", [15.99999, 16, 16.00001, 20, 25, 25.00001])
def test_hole_overlap_in_pdf_points(width: float) -> None:
    def rectangle(w: float) -> list[tuple[float, float]]:
        return [(0, 0), (0, 10), (w, 10), (w, 0), (0, 0)]

    if 16 <= width <= 25 and width != 20:
        cad_frame_review._check_overlap(rectangle(20), rectangle(width))
    else:
        with pytest.raises(ValueError):
            cad_frame_review._check_overlap(rectangle(20), rectangle(width))


def test_only_ready_has_payload() -> None:
    with pytest.raises(ValidationError):
        CadFrameReviewRead.model_validate(
            {"status": "idle", "entries": [], "holds": [{"index": 0, "reason": "excluded"}]}
        )
    with pytest.raises(ValidationError):
        CadFrameReviewRead(status="ready", entries=[], holds=[])


@pytest.mark.parametrize(
    "change",
    [
        "reverse",
        "start",
        "wrong_ring",
        "missing_owner",
        "material",
        "numeric",
        "diagonal",
        "double",
        "nonfinite",
        "unclosed",
        "extra",
        "too_many",
    ],
)
def test_hole_report(change: str) -> None:
    ring = [[20, 20], [20, 40], [40, 40], [40, 20], [20, 20]]
    owner = list(reversed(ring))
    if change == "start":
        owner = ring[1:] + ring[1:2]
    if change == "wrong_ring":
        owner = [*ring[:2], [40, 41], *ring[3:]]
    variant = [[20, 20], [20, 39], [40, 39], [40, 20], [20, 20]]
    if change == "diagonal":
        variant[1], variant[2] = variant[2], variant[1]
    if change == "nonfinite":
        variant[2] = [float("inf"), 39]
    if change == "unclosed":
        variant[-1] = [25, 20]
    proposal = {
        "schema": "review.hole.v1",
        "check": "geometry-verified",
        "source": "test",
        "pdf": "b" * 64,
        "publication": str(uuid.uuid4()),
        "revision": str(uuid.uuid4()),
        "updatedAt": "2026-01-01T00:00:00.123456Z",
        "page": 1,
        "size": [100, 100],
        "rotation": 0,
        "index": 0,
        "frame": [0.1, 0.1, 0.5, 0.5],
        "comment": "Вырез",
        "maskId": "hole",
        "kind": "slab_hole",
        "original": [ring],
        "variant": [variant],
        "risks": ["material"] if change == "material" else ["ink", "seam"],
        "owner": {"id": "slab", "ring": 1, "original": [RING, owner]},
    }
    if change == "missing_owner":
        del proposal["owner"]
    if change == "extra":
        proposal["approve"] = True
    entry = {
        "proposal": proposal,
        "review_only": True,
        "accepted": 0 if change == "numeric" else False,
    }
    entries = [entry]
    if change == "double":
        entries.append({**entry, "proposal": {**proposal, "index": 1}})
    if change == "too_many":
        entries *= 65
    raw = json.dumps({"entries": entries, "holds": []})
    if change in {"reverse", "start"}:
        assert FrameReport.model_validate_json(raw).entries[0].proposal.mask_id == "hole"
    else:
        with pytest.raises(ValidationError):
            FrameReport.model_validate_json(raw)
