"""Какие готовые маски получает сценарий видов как соседние тома (край плиты)."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import JobStatus, JobType
from app.models import DocumentRevision, Job, Project
from app.services import cad, cad_monolith, cad_monolith_neighbours
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_qa import _upload


def _pdf(mark: int) -> bytes:
    return b"%PDF-1.7\n" + str(mark).encode() * 512


async def _add(api: AsyncClient, project: str, mark: int, name: str) -> str:
    reply = await api.post(
        f"/api/v1/projects/{project}/uploads",
        files={"file": (name, _pdf(mark), "application/pdf")},
    )
    assert reply.is_success, reply.text
    return str(reply.json()["revision"]["id"])


async def _publish(
    session: AsyncSession,
    storage: FakeObjectStorage,
    project: str,
    revision: str,
    *,
    mode: str = "auto_masks",
    status: JobStatus = JobStatus.SUCCEEDED,
    previous: Job | None = None,
) -> Job:
    owner = await session.get(Project, uuid.UUID(project))
    assert owner is not None
    raw = json.dumps({"revision": revision, "mode": mode}).encode()
    digest = hashlib.sha256(raw).hexdigest()
    name = cad_monolith.MONOLITH_PAGES_JSON
    job = Job(
        id=uuid.uuid4(),
        job_type=JobType.CAD_MONOLITH,
        workspace_id=owner.workspace_id,
        project_id=owner.id,
        status=status,
        attempt=1,
    )
    key = cad.artifact_storage_key(uuid.UUID(revision), job.id, 1, name)
    payload: dict[str, Any] = {"revision_id": revision, "stage_mode": mode}
    if status is JobStatus.SUCCEEDED:
        payload["cad_result"] = {
            "attempt": 1,
            "monolith_pages_sha256": digest,
            "artifacts": [{"name": name, "key": key, "sha256": digest}],
        }
        await storage.put_bytes(key, raw, content_type="application/json")
    if previous is not None:
        payload["previous_job_id"] = str(previous.id)
    job.payload = payload
    session.add(job)
    await session.commit()
    return job


async def _fetch(
    session: AsyncSession, storage: FakeObjectStorage, job: Job, revision: str, folder: Path
) -> list[cad_monolith_neighbours.NeighbourMasks]:
    own = await session.get(DocumentRevision, uuid.UUID(revision))
    assert own is not None
    return await cad_monolith_neighbours.fetch(session, storage, job, own, folder)


async def test_only_current_auto_masks_of_other_volumes_are_neighbours(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tmp_path: Path,
) -> None:
    async with build_api(make_context()) as api:
        project, own = await _upload(api, _pdf(1), "КР1.pdf")
        good = await _add(api, project, 2, "КР2.pdf")
        copy = await _add(api, project, 1, "КР1 копия.pdf")
        imported = await _add(api, project, 3, "КР3.pdf")
        await _add(api, project, 4, "КР4.pdf")
        elsewhere, foreign = await _upload(api, _pdf(5), "Чужой.pdf")

    job = await _publish(db_session, fake_storage, project, own, status=JobStatus.RUNNING)
    published = await _publish(db_session, fake_storage, project, good)
    await _publish(db_session, fake_storage, project, copy)
    await _publish(db_session, fake_storage, project, imported, mode="mask_snapshot")
    await _publish(db_session, fake_storage, elsewhere, foreign)

    (found,) = await _fetch(db_session, fake_storage, job, own, tmp_path)
    assert found.source() == {
        "revision_id": good,
        "job_id": str(published.id),
        "sha256": published.payload["cad_result"]["monolith_pages_sha256"],
    }
    assert json.loads(found.path.read_bytes())["revision"] == good

    # Пока сосед пересчитывается, свидетель — его прежняя публикация.
    await _publish(
        db_session, fake_storage, project, good, status=JobStatus.RUNNING, previous=published
    )
    (again,) = await _fetch(db_session, fake_storage, job, own, tmp_path)
    assert again.job_id == str(published.id)


async def test_broken_neighbour_is_skipped(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tmp_path: Path,
) -> None:
    async with build_api(make_context()) as api:
        project, own = await _upload(api, _pdf(1), "КР1.pdf")
        changed = await _add(api, project, 2, "КР2.pdf")
        lost = await _add(api, project, 3, "КР3.pdf")
        good = await _add(api, project, 4, "КР4.pdf")
    job = await _publish(db_session, fake_storage, project, own, status=JobStatus.RUNNING)
    for revision in (changed, lost, good):
        published = await _publish(db_session, fake_storage, project, revision)
        key = published.payload["cad_result"]["artifacts"][0]["key"]
        if revision == changed:
            fake_storage.objects[key] += b" "
        if revision == lost:
            del fake_storage.objects[key]
    (found,) = await _fetch(db_session, fake_storage, job, own, tmp_path)
    assert found.revision_id == good
