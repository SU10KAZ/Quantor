"""Гидроизоляция (ADR-0072): доступ, отпечаток расчёта и блокировка записи."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.domain import Role
from app.models import (
    CadWaterproofingTemplate,
    Workspace,
)
from app.services import cad_waterproofing_templates
from tests.cad_waterproofing_api_support import Wet, accept, error, wet
from tests.cad_waterproofing_support import (
    MEMBRANE,
)
from tests.conftest import make_context
from tests.test_cad_constructions_api import (
    walls_settings,
    walls_tools,
)

__all__ = ["walls_tools", "wet"]


async def test_routes_are_closed_by_flag_role_and_workspace(
    wet: Wet,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
    tmp_path: Path,
) -> None:
    second_id = second_workspace.id
    item = f"{wet.templates}/{await wet.template()}"
    drawn = {
        "walls_sha256": "a",
        "contour": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]],
        "room_class": "bathroom",
        "owner": "mop",
    }
    calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("get", wet.templates, None),
        ("post", wet.templates, MEMBRANE | {"name": "Б"}),
        ("patch", item, {"name": "В"}),
        ("delete", item, None),
        ("get", wet.url, None),
        ("put", f"{wet.url}/decisions", {"walls_sha256": "a", "decisions": [accept("r001")]}),
        ("delete", f"{wet.url}/decisions/lost?walls_sha256=a", None),
        ("post", f"{wet.url}/manual", drawn),
        ("delete", f"{wet.url}/r001?walls_sha256=a", None),
    ]
    closed_settings = walls_settings(wet.tools, tmp_path, flag=False)
    async with build_api(make_context(), settings=closed_settings) as closed:
        for method, path, body in calls:
            response = await closed.request(method, path, json=body)
            assert error(response) == (403, "FEATURE_DISABLED"), path

    viewer = make_context(Role.VIEWER, platform_admin=False)
    async with build_api(viewer, settings=wet.settings) as reader:
        for method, path, body in calls:
            expected = 200 if method == "get" else 403
            response = await reader.request(method, path, json=body)
            assert response.status_code == expected, path

    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=wet.settings) as foreign:
        for method, path, body in calls:
            assert (await foreign.request(method, path, json=body)).status_code == 404, path

    wet.session.expire_all()
    assert (await wet.session.scalars(select(CadWaterproofingTemplate))).one().name == "Состав 1"
    assert await wet.rows() == []


async def test_template_of_another_project_is_not_found(wet: Wet) -> None:
    created = await wet.api.post("/api/v1/projects", json={"name": "Другой проект"})
    assert created.status_code == 201, created.text
    other = f"/api/v1/projects/{created.json()['id']}/cad/waterproofing-templates"
    foreign = (await wet.api.post(other, json=MEMBRANE)).json()["id"]
    assert (await wet.api.patch(f"{wet.templates}/{foreign}", json={"coats": 1})).status_code == 404
    assert error(await wet.decide(accept("r001", foreign))) == (404, "NOT_FOUND")


# ------------------------------------------------------------------ блокировка


async def test_storage_is_not_read_under_the_lock(
    wet: Wet, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha = await wet.sha()
    events: list[str] = []
    read, lock = wet.storage.iter_stream, cad_waterproofing_templates.lock_waterproofing

    def logged_read(key: str, **kwargs: Any) -> Any:
        events.append("storage")
        return read(key, **kwargs)

    async def logged_lock(session: AsyncSession, project: uuid.UUID) -> None:
        events.append("lock")
        await lock(session, project)

    monkeypatch.setattr(wet.storage, "iter_stream", logged_read)
    monkeypatch.setattr(cad_waterproofing_templates, "lock_waterproofing", logged_lock)
    decisions = {"walls_sha256": sha, "decisions": [accept("r001")]}
    drawn = {
        "walls_sha256": sha,
        "contour": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]],
        "room_class": "bathroom",
        "owner": "mop",
    }
    for method, tail, body in (
        ("post", "manual", drawn),
        ("put", "decisions", decisions),
        ("delete", f"r001?walls_sha256={sha}", None),
        ("delete", f"decisions/lost?walls_sha256={sha}", None),
    ):
        events.clear()
        response = await wet.api.request(method, f"{wet.url}/{tail}", json=body)
        assert response.status_code in (200, 201), response.text
        assert "storage" in events and events[events.index("lock") :] == ["lock"], (tail, events)


async def test_template_deleted_while_the_decision_waits_is_not_found(
    wet: Wet, db_engine: AsyncEngine
) -> None:
    template_id = await wet.template()
    body = {"walls_sha256": await wet.sha(), "decisions": [accept("r001", template_id)]}
    await wet.session.commit()
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as other:
        await cad_waterproofing_templates.lock_waterproofing(other, uuid.UUID(wet.project_id))
        writing = asyncio.create_task(wet.api.put(f"{wet.url}/decisions", json=body))
        try:
            done, _ = await asyncio.wait({writing}, timeout=1)
            assert not done, "запись не ждёт блокировку гидроизоляции"
            row = await other.get(CadWaterproofingTemplate, uuid.UUID(template_id))
            assert row is not None
            await other.delete(row)
        finally:
            await other.commit()
            response = await asyncio.wait_for(writing, 5)
    assert response.status_code == 404, response.text
    await wet.session.rollback()
    assert await wet.rows() == []
