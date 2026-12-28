"""Кеш готовой 3D-модели тома КР: повтор без пересборки, чужие входы и сбои его не портят."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_slab_preview import CadSheetBuildingRead
from app.models import DocumentRevision, Job, Project, Workspace
from app.services import cad_geometry_cache, cad_sheet_building
from app.services.cad_sheet_building import assemble
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_monolith_api import FLAG_OFF
from tests.test_cad_monolith_refresh import _auto_volume, _settings
from tests.test_cad_monolith_worker import monolith_tools
from tests.test_cad_sheet_building import _assemble, _moved, _reference
from tests.test_cad_sheet_building_grid import _grid, _group, _release, _url

__all__ = ["monolith_tools"]


def _enable(monkeypatch: pytest.MonkeyPatch, root: Path) -> Path:
    root.mkdir(mode=0o700)
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_DIR", str(root))
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_VERSION", "test")
    return root


def _count(monkeypatch: pytest.MonkeyPatch) -> list[set[int]]:
    """Приёмка листов в каждой настоящей сборке; длина — число сборок."""
    seen: list[set[int]] = []

    def spy(*args: Any, **kwargs: Any) -> CadSheetBuildingRead:
        seen.append(set(kwargs["approved"]))
        return assemble(*args, **kwargs)

    monkeypatch.setattr(cad_sheet_building, "assemble", spy)
    return seen


def test_model_survives_json_without_changes() -> None:
    model = _assemble(_reference(), _moved(50, 70), grid=_grid(_group("1", 500_000)))
    assert model.floors and model.shapes_m and model.verticals_m
    assert CadSheetBuildingRead.model_validate_json(model.model_dump_json()) == model


def test_every_input_changes_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CAD_BEAMS_SOCKET", raising=False)

    def revision(**changes: Any) -> DocumentRevision:
        fields: dict[str, Any] = {
            "id": uuid.UUID(int=3),
            "document_id": uuid.UUID(int=4),
            "source_filename": "КР3.pdf",
            "source_sha256": "b" * 64,
        }
        return DocumentRevision(**fields | changes)

    project = Project(id=uuid.UUID(int=1), workspace_id=uuid.UUID(int=2))
    job = Job(id=uuid.UUID(int=5), attempt=1)
    base = cad_sheet_building._Inputs(revision(), job, "a" * 64, [1, 2, 3], {1, 2}, {1, 3}, {2})
    grid = _grid(_group("1"))

    def key(
        inputs: cad_sheet_building._Inputs = base,
        grid: Any = grid,
        note: str = "",
        owner: Any = None,
    ) -> str:
        return cad_sheet_building._cache_key(owner or project, inputs, grid, note)

    first = key()
    assert key(replace(base, masked={2, 1}, planned={3, 1}), _grid(_group("1"))) == first
    others = [
        key(replace(base, revision=revision(id=uuid.UUID(int=9)))),
        key(replace(base, revision=revision(document_id=uuid.UUID(int=9)))),
        key(replace(base, revision=revision(source_filename="КР4.pdf"))),
        key(replace(base, revision=revision(source_sha256="c" * 64))),
        key(replace(base, job=Job(id=uuid.UUID(int=9), attempt=1))),
        key(replace(base, job=Job(id=uuid.UUID(int=5), attempt=2))),
        key(replace(base, masks_sha256="d" * 64)),
        key(replace(base, pages=[1, 2])),
        key(replace(base, masked={1})),
        key(replace(base, planned={1})),
        key(replace(base, approved=set())),
        key(grid=_grid(_group("1", 10))),
        key(grid=None),
        key(grid=None, note="Сетка выпуска базы не прочитана"),
        key(owner=Project(id=uuid.UUID(int=9), workspace_id=uuid.UUID(int=2))),
        key(owner=Project(id=uuid.UUID(int=1), workspace_id=uuid.UUID(int=9))),
    ]
    # Без генератора балок модель беднее: полной она не подменяет.
    monkeypatch.setenv("CAD_BEAMS_SOCKET", "/run/beams.sock")
    others.append(key())
    assert len({first, *others}) == len(others) + 1


async def test_repeat_is_read_from_disk_and_follows_its_inputs(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    second_workspace: Workspace,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, base, job = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        url = _url(project_id, job.payload["revision_id"])
        seen = _count(monkeypatch)

        async def body() -> dict[str, Any]:
            response = await api.get(url)
            assert response.status_code == 200, response.text
            found: dict[str, Any] = response.json()
            return found

        plain = await body()
        assert await body() == plain
        assert len(seen) == 2

        _enable(monkeypatch, tmp_path / "geometry")
        assert await body() == plain
        assert await body() == plain
        assert len(seen) == 3

        # Приёмка листа видна сразу.
        sheet = (await api.get(f"{base}/sheets")).json()["sheets"][0]
        accept = {"mask_status": "approved", "expected_updated_at": sheet["updated_at"]}
        assert (await api.patch(f"{base}/sheets/1", json=accept)).status_code == 200
        accepted = await body()
        assert await body() == accepted
        assert seen[3:] == [{1}]

        # Сетка временно не читается: упрощённая модель не остаётся после её возвращения.
        release = _release(fake_storage, uuid.UUID(project_id), 1)
        package = fake_storage.objects.pop(release.package_key)
        db_session.add(release)
        await db_session.commit()
        assert "Сетка выпуска базы не прочитана" in (await body())["note"]
        fake_storage.objects[release.package_key] = package
        assert (await body())["grid_release_id"] == str(release.id)
        assert len(seen) == 6

        # Выпуск отозван: входы прежние — и модель прежняя, без новой сборки.
        release.revoked_at = datetime.now(UTC)
        await db_session.commit()
        assert await body() == accepted
        assert len(seen) == 6

        # Повреждение записи не ломает выдачу и устраняется пересборкой.
        with cad_geometry_cache._connect() as db:
            db.execute("UPDATE entries SET data = ?", (b"{",))
        assert await body() == accepted
        assert len(seen) == 7

    # Готовая модель на диске прав не заменяет.
    async with build_api(make_context(), settings=FLAG_OFF) as closed:
        assert (await closed.get(url)).status_code == 403
    foreign = make_context(platform_admin=False, workspace_id=second_workspace.id)
    async with build_api(foreign, settings=settings) as stranger:
        assert (await stranger.get(url)).status_code == 404


async def test_failures_are_not_cached_and_broken_cache_is_not_a_failure(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _, job = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        url = _url(project_id, job.payload["revision_id"])
        plain = (await api.get(url)).json()
        _enable(monkeypatch, tmp_path / "geometry")

        def refuse(*args: Any, **kwargs: Any) -> CadSheetBuildingRead:
            raise ValueError("Не удалось получить сечения балок")

        monkeypatch.setattr(cad_sheet_building, "assemble", refuse)
        assert (await api.get(url)).status_code == 409
        seen = _count(monkeypatch)
        assert (await api.get(url)).json() == plain
        assert len(seen) == 1

        async def broken(*args: Any) -> None:
            raise OSError("диск недоступен")

        monkeypatch.setattr(cad_geometry_cache, "read", broken)
        monkeypatch.setattr(cad_geometry_cache, "write", broken)
        for _ in range(2):
            response = await api.get(url)
            assert (response.status_code, response.json()) == (200, plain)
        assert len(seen) == 3


async def test_long_volume_waits_for_owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Через шесть секунд ещё не начинаем вторую сборку того же тома."""
    import asyncio
    import time
    from unittest.mock import AsyncMock, Mock

    _enable(monkeypatch, tmp_path / "geometry")
    key = "slow-volume"
    namespace = cad_sheet_building._CACHE_NAMESPACE
    sheet = _assemble(_reference(), _moved(50, 70), grid=_grid(_group("1", 500_000)))
    monkeypatch.setattr(
        cad_sheet_building.cad_sheet_grid, "active", AsyncMock(return_value=(None, ""))
    )
    monkeypatch.setattr(cad_sheet_building, "_cache_key", Mock(return_value=key))
    build = AsyncMock(side_effect=AssertionError("Повторная сборка"))
    monkeypatch.setattr(cad_sheet_building, "_document", build)
    waited = asyncio.Event()
    clock = Mock(wraps=time)

    def advance() -> float:
        if clock.monotonic.call_count == 1:
            return 0
        waited.set()
        return 6

    clock.monotonic.side_effect = advance
    monkeypatch.setattr(cad_geometry_cache, "time", clock)
    async with asyncio.timeout(3):
        async with cad_geometry_cache.claim(namespace, key) as acquired:
            assert acquired
            clock.monotonic.reset_mock()
            reader = asyncio.create_task(
                cad_sheet_building._through_cache(Mock(), Mock(), Mock(), Mock())
            )
            await waited.wait()
            await cad_sheet_building._store(key, sheet)
        assert await reader == sheet
    build.assert_not_awaited()
