"""Большой `checks.json` в диагностике вида: свой предел, сверх него ответ без его сводки."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Job
from app.services import cad as cad_service
from app.services import cad_views
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_convert_hints import _succeeded_job
from tests.test_cad_qa import cad_settings

FOLDER = "views/p001_v01"


@pytest.mark.parametrize(("checks_limit", "read"), [(4096, True), (128, False)])
async def test_view_diagnostics_with_large_checks(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    checks_limit: int,
    read: bool,
) -> None:
    async with build_api(make_context(), settings=cad_settings(tmp_path)) as api:
        _, revision_id, job_id, base = await _succeeded_job(api, db_session)
        job = await db_session.get(Job, uuid.UUID(job_id))
        assert job is not None
        await db_session.refresh(job)
        files = {
            f"{FOLDER}/cad_checks.json": b'{"audit_errors": 1}',
            f"{FOLDER}/checks.json": json.dumps(
                {"region_approved": True, "padding": "x" * 300}
            ).encode(),
        }
        artifacts = []
        for name, data in files.items():
            key = cad_service.artifact_storage_key(uuid.UUID(revision_id), job.id, 1, name)
            await fake_storage.put_bytes(key, data, content_type="application/json")
            artifacts.append({"name": name, "key": key, "sha256": "a" * 64, "size": len(data)})
        payload = dict(job.payload)
        payload["cad_result"] = {**payload["cad_result"], "artifacts": artifacts}
        await db_session.execute(update(Job).where(Job.id == job.id).values(payload=payload))
        await db_session.commit()

        monkeypatch.setattr(cad_service, "MAX_JSON_ARTIFACT_BYTES", 64)
        monkeypatch.setattr(cad_views, "MAX_CHECKS_JSON_BYTES", checks_limit)
        response = await api.get(f"{base}/{job_id}/views/0/1")

    assert response.status_code == 200, response.text
    checks = response.json()["checks"]
    assert checks["audit_errors"] == 1
    assert checks["region_approved"] is (True if read else None)
