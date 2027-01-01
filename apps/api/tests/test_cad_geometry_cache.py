"""Проверки кеша сборки, общей очереди и смены входов без перезапуска API."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Workspace
from app.services import cad_building3d as b3d
from app.services import cad_building3d_assembly as assembly
from app.services import cad_building_prebuild as warm
from app.services import cad_geometry_cache as cache
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_building3d_api import SECTION, _url
from tests.test_cad_building3d_api import floor_tools as floor_tools
from tests.test_cad_constructions_api import _ready_sheet, walls_settings


@pytest.fixture(autouse=True)
def activate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_DIR", str(tmp_path / "shared"))
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_VERSION", "v1")


async def test_namespace_version_corruption_and_private_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await cache.write("floor", "a", b"data")
    assert await cache.read("floor", "a") == b"data"
    assert await cache.read("building", "a") is None
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_VERSION", "v2")
    assert await cache.read("floor", "a") is None
    await cache.write("floor", "a", b"new")
    with cache._connect() as db:
        db.execute("UPDATE entries SET data = ?", (b"bad",))
    assert await cache.read("floor", "a") is None
    await cache.write("floor", "a", b"fixed")
    assert await cache.read("floor", "a") == b"fixed"
    (tmp_path / "shared").chmod(0o755)
    await cache.write("floor", "a", b"unsafe")
    assert await cache.read("floor", "a") is None


async def test_warmup_has_one_slot_and_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    prep = AsyncMock()
    monkeypatch.setattr(warm, "_prepare", prep)
    workspace, project = uuid.uuid4(), uuid.uuid4()
    await asyncio.gather(*(warm._run(workspace, project, True) for _ in range(4)))
    await warm._run(workspace, project, True)
    prep.assert_awaited_once_with(workspace, project, True)
    await warm._run(workspace, uuid.uuid4(), False)
    assert prep.await_count == 2


async def test_portal_skips_ar_warmup_and_direct_read_rechecks_inputs(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
    floor_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second_id = second_workspace.id
    settings = walls_settings(floor_tools, tmp_path)
    spy = Mock(wraps=assembly.build_stack)
    monkeypatch.setattr(assembly, "build_stack", spy)
    async with build_api(make_context(), settings=settings) as api:
        project, _, _, _ = await _ready_sheet(api, db_session, fake_storage, settings)
        url = _url(project) + "?walls=true"
        monkeypatch.setattr(warm, "get_object_storage", lambda: fake_storage)
        # Тестовая транзакция доступна только в фикстуре. Отдельная сессия в production.
        from contextlib import nullcontext

        monkeypatch.setattr(warm, "get_session_factory", lambda: lambda: nullcontext(db_session))
        await warm._prepare(make_context().tenant, uuid.UUID(project), False)
        await warm._prepare(make_context().tenant, uuid.UUID(project), True)
        assert spy.call_count == 0
        b3d.floor_cache.clear()
        first = await api.get(url)
        assert first.status_code == 200 and first.json()["floors"]
        assert spy.call_count == 1
        assert (
            await api.put(
                f"/api/v1/projects/{project}/cad/levels",
                json={"slab_thickness_mm": 250, "slab_source_ref": SECTION},
            )
        ).status_code == 200
        fresh = await api.get(url)
        assert fresh.json()["floors"][0]["slab_thickness_mm"] == 250
        assert fresh.content != first.content
        assert spy.call_count == 2
        assert (await api.get(url)).content == fresh.content
        assert spy.call_count == 2
        monkeypatch.delenv("QUANTOR_GEOMETRY_CACHE_VERSION")
        assert (await api.get(url)).json() == fresh.json()
        monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_VERSION", "v1")
    foreign = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(foreign, settings=settings) as api:
        assert (await api.get(url)).status_code == 404


async def test_late_old_result_cannot_replace_new_geometry(monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace
    from typing import cast

    from tests.test_cad_building3d_cache import (
        WALLS_KEY,
        CountingStorage,
        _serve,
        _sheet,
        _walls_bytes,
    )

    b3d.floor_cache.clear()
    sheets = [_sheet()]
    _serve(monkeypatch, sheets)
    monkeypatch.setattr(
        assembly.cad_facade_windows,
        "load_views",
        AsyncMock(return_value=assembly.cad_facade_windows.LoadedViews([])),
    )
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    workspace, project = uuid.uuid4(), uuid.uuid4()

    async def open_building() -> bytes:
        return await assembly.prepared_json(
            cast(AsyncSession, object()), storage, workspace_id=workspace, project_id=project
        )

    ready, release = asyncio.Event(), asyncio.Event()
    write = cache.write

    async def hold_first(namespace: str, key: str, data: bytes) -> None:
        if namespace == "building" and not ready.is_set():
            ready.set()
            await release.wait()
        await write(namespace, key, data)

    monkeypatch.setattr(cache, "write", hold_first)
    async with asyncio.timeout(10):
        old = asyncio.create_task(open_building())
        try:
            await ready.wait()
            sheets[0] = replace(
                sheets[0],
                overrides=sheets[0].overrides.model_copy(update={"slab_thickness_mm": 270}),
            )
            current = await open_building()
        finally:
            release.set()
        assert await old != current
        assert await open_building() == current
        # Предупреждение меняет итог, но не геометрию самого листа.
        sheets[0] = replace(sheets[0], previous_run_note="Сохранён прошлый прогон")
        assert await open_building() != current
    assert storage.reads == [WALLS_KEY, WALLS_KEY]
    b3d.floor_cache.clear()


async def test_kr_masks_belong_to_the_building_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from typing import cast

    from tests.test_cad_building3d_cache import (
        WALLS_KEY,
        CountingStorage,
        _serve,
        _sheet,
        _walls_bytes,
    )

    typical = assembly.cad_building3d_typical
    b3d.floor_cache.clear()
    _serve(monkeypatch, [_sheet()])
    monkeypatch.setattr(
        assembly.cad_facade_windows,
        "load_views",
        AsyncMock(return_value=assembly.cad_facade_windows.LoadedViews([])),
    )
    monkeypatch.setattr(typical, "needed", lambda _loaded: True)
    tops = AsyncMock(return_value=({}, True))
    monkeypatch.setattr(typical, "load_tops", tops)
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    workspace, project = uuid.uuid4(), uuid.uuid4()

    async def built(*pages: str) -> int:
        """Открыть «Здание» с этими масками КР и вернуть число чтений отметок КР."""
        stored = tuple(typical.MaskPages(sha, sha) for sha in pages)
        monkeypatch.setattr(typical, "mask_pages", AsyncMock(return_value=stored))
        await assembly.prepared_json(
            cast(AsyncSession, object()), storage, workspace_id=workspace, project_id=project
        )
        return tops.await_count

    assert [await built(), await built()] == [1, 1]
    # Маски посчитали после открытия здания: прежний ответ больше не годится.
    assert [await built("a"), await built("a")] == [2, 2]
    # Том КР не прочитался: ответ без его этажей не запоминается.
    tops.return_value = ({}, False)
    assert [await built("b"), await built("b")] == [3, 4]
    b3d.floor_cache.clear()


async def test_unreadable_kr_volume_is_reported() -> None:
    typical = assembly.cad_building3d_typical
    assert await typical.load_tops(FakeObjectStorage(), ()) == ({}, True)
    missing = typical.MaskPages("нет такого файла", "нет/такого/файла.json")
    assert await typical.load_tops(FakeObjectStorage(), (missing,)) == ({}, False)
