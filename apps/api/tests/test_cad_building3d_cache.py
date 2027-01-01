"""Общий вид здания для 3D: кеш этажей листов (повторное открытие не читает walls.json заново)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_building3d import CadBuilding3dRead
from app.contracts.cad_constructions import CadSheetLevelsRead, WallsDocument
from app.contracts.cad_floor3d import WallsFloorExtras
from app.domain import JobStatus
from app.models import Job
from app.services import (
    cad_axis_coordination_jobs,
    cad_building3d_grid,
    cad_project_levels,
    cad_site_pins,
)
from app.services import cad_building3d as b3d
from app.services import cad_building3d_assembly as assembly
from app.services.cad_constructions import ProjectSlab
from tests.conftest import FakeObjectStorage
from tests.test_cad_floor3d import NO_LEVELS, raw_document, raw_extras

WALLS_KEY = "walls/k1.json"


class CountingStorage(FakeObjectStorage):
    """Хранилище в памяти, считающее чтения по ключам."""

    def __init__(self) -> None:
        super().__init__()
        self.reads: list[str] = []

    async def iter_stream(self, key: str, *, chunk_size: int = 1024 * 1024) -> AsyncIterator[bytes]:
        self.reads.append(key)
        async for chunk in super().iter_stream(key, chunk_size=chunk_size):
            yield chunk


def _sheet(*, overrides: CadSheetLevelsRead = NO_LEVELS) -> b3d.SheetRef:
    return b3d.SheetRef(
        job_id=uuid.UUID(int=1),
        revision_id=uuid.UUID(int=2),
        document_id=uuid.UUID(int=3),
        page_index=0,
        view=1,
        label="АР · лист 1",
        order=(0.0, 0.0, 0, 1),
        overrides=overrides,
        walls_key=WALLS_KEY,
    )


def _walls_bytes() -> bytes:
    return json.dumps({**raw_extras(), **raw_document()}).encode()


@pytest.fixture(autouse=True)
def empty_cache() -> Iterator[None]:
    b3d.floor_cache.clear()
    yield
    b3d.floor_cache.clear()


async def _no_levels(_session: AsyncSession, **_kwargs: object) -> dict[object, object]:
    return {}


async def _no_pins(_session: AsyncSession, **_kwargs: object) -> list[object]:
    return []


def _serve(monkeypatch: pytest.MonkeyPatch, sheets: list[b3d.SheetRef]) -> None:
    async def collect(
        _session: AsyncSession, *, workspace_id: uuid.UUID, project_id: uuid.UUID
    ) -> tuple[list[b3d.SheetRef], list[object], ProjectSlab | None]:
        return list(sheets), [], None

    async def no_missing(
        _session: AsyncSession,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        sheets: list[b3d.SheetRef],
    ) -> list[object]:
        return []

    monkeypatch.setattr(b3d, "collect_sheets", collect)
    monkeypatch.setattr(assembly.wall_heights, "load_inputs", AsyncMock(return_value={}))
    monkeypatch.setattr(assembly, "collect_missing_plans", no_missing)
    # Ручные привязки корпусов (ADR-0052) читаются из базы: в этом тесте базы нет.
    monkeypatch.setattr(cad_site_pins, "active_site_pins", _no_pins)
    monkeypatch.setattr(cad_project_levels, "load_project_levels", _no_levels)
    monkeypatch.setattr(cad_axis_coordination_jobs, "load_hints", AsyncMock(return_value={}))
    monkeypatch.setattr(cad_building3d_grid, "load_model_reference", _no_model)
    monkeypatch.setattr(assembly.cad_building3d_typical, "mask_pages", AsyncMock(return_value=()))


async def _build(storage: CountingStorage) -> CadBuilding3dRead:
    return await assembly.build_building3d(
        cast(AsyncSession, object()),
        storage,
        workspace_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        include_walls=True,
    )


async def test_second_open_takes_floors_from_cache_without_reading_storage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    _serve(monkeypatch, [_sheet()])
    first = await _build(storage)
    assert storage.reads == [WALLS_KEY]
    second = await _build(storage)
    assert storage.reads == [WALLS_KEY]
    assert second.model_dump() == first.model_dump()
    (floor,) = second.floors
    assert floor.walls is not None and len(floor.walls) == 2


async def test_cached_floor_is_the_same_as_built_directly(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    _serve(monkeypatch, [_sheet()])
    await _build(storage)
    (cached,) = (await _build(storage)).floors
    raw = json.loads(_walls_bytes())
    direct, _warnings = b3d.build_floor(
        _sheet(),
        WallsDocument.model_validate(raw),
        WallsFloorExtras.model_validate(raw),
        None,
        include_walls=True,
    )
    assert cached.walls == direct.walls
    assert (cached.outline, cached.base_z_mm) == (direct.outline, direct.base_z_mm)


async def test_changed_sheet_levels_rebuild_the_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    _serve(monkeypatch, [_sheet()])
    (before,) = (await _build(storage)).floors
    levels = NO_LEVELS.model_copy(update={"slab_thickness_mm": 260})
    _serve(monkeypatch, [_sheet(overrides=levels)])
    (after,) = (await _build(storage)).floors
    assert storage.reads == [WALLS_KEY, WALLS_KEY]
    assert after.slab_thickness_mm == 260 and before.slab_thickness_mm != 260


async def test_unreadable_walls_file_is_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = CountingStorage()
    _serve(monkeypatch, [_sheet()])
    missing = await _build(storage)
    assert missing.floors == []
    assert [w.code for w in missing.warnings] == ["walls_unreadable"]
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    (floor,) = (await _build(storage)).floors
    assert floor.walls is not None


async def test_cache_drops_floors_of_older_requests_over_the_points_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    first, second = _sheet(), dataclasses.replace(_sheet(), page_index=1)
    _serve(monkeypatch, [first])
    await _build(storage)
    # Предел - ровно один этаж: второй запрос вытесняет этаж первого.
    (entry,) = b3d.floor_cache._items.values()
    monkeypatch.setattr(b3d, "FLOOR_CACHE_MAX_POINTS", entry[0].cost)
    _serve(monkeypatch, [second])
    await _build(storage)
    _serve(monkeypatch, [first])
    await _build(storage)
    assert storage.reads == [WALLS_KEY, WALLS_KEY, WALLS_KEY]


async def test_object_bigger_than_cache_keeps_part_of_its_floors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    sheets = [dataclasses.replace(_sheet(), page_index=i) for i in range(3)]
    _serve(monkeypatch, sheets[:1])
    await _build(storage)
    (entry,) = b3d.floor_cache._items.values()
    b3d.floor_cache.clear()
    storage.reads.clear()
    # Влезают два этажа из трёх: повторное открытие читает только третий, а не все три по кругу.
    monkeypatch.setattr(b3d, "FLOOR_CACHE_MAX_POINTS", entry[0].cost * 2)
    _serve(monkeypatch, sheets)
    await _build(storage)
    assert len(storage.reads) == 3
    await _build(storage)
    assert len(storage.reads) == 4


async def _no_model(*_args: object, **_kwargs: object) -> None:
    """Утверждённой модели здания нет: сборка как без IFC."""
    return None


async def _load(
    storage: CountingStorage, sheet: b3d.SheetRef, walls: bool = True
) -> b3d._SheetFloor:
    return await b3d._load_sheet_floor(
        storage, sheet, None, walls, asyncio.Semaphore(1), b3d.floor_cache.begin()
    )


async def test_concurrent_requests_share_only_matching_sheet_inputs() -> None:
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    changed = _sheet(overrides=NO_LEVELS.model_copy(update={"slab_thickness_mm": 260}))
    previous = dataclasses.replace(_sheet(), previous_run_note="Прежний результат")
    first, same, other, light = await asyncio.gather(
        _load(storage, _sheet()),
        _load(storage, previous),
        _load(storage, changed),
        _load(storage, _sheet(), False),
    )
    assert storage.reads == [WALLS_KEY] * 3
    assert first.floor is not None and same.floor is first.floor
    assert same.warnings[-1].code == "floor_previous_run"
    assert all(w.code != "floor_previous_run" for w in first.warnings)
    assert other.floor is not None and other.floor.slab_thickness_mm == 260
    assert light.floor is not None and not light.floor.walls
    assert not b3d._pending_floors


async def test_cancel_first_waiter_keeps_shared_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    started, resume = asyncio.Event(), asyncio.Event()
    read = b3d.read_walls

    async def blocked(
        store: CountingStorage, sheet: b3d.SheetRef, gate: asyncio.Semaphore
    ) -> object:
        started.set()
        await resume.wait()
        return await read(store, sheet, gate)

    monkeypatch.setattr(b3d, "read_walls", blocked)
    first = asyncio.create_task(_load(storage, _sheet()))
    await asyncio.wait_for(started.wait(), timeout=3)
    second = asyncio.create_task(_load(storage, _sheet()))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    resume.set()
    assert (await second).floor is not None
    assert storage.reads == [WALLS_KEY]
    assert not b3d._pending_floors


async def test_shared_floor_failure_allows_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    failed = AsyncMock(side_effect=RuntimeError("test"))
    with monkeypatch.context() as patch:
        patch.setattr(b3d, "read_walls", failed)
        results = await asyncio.gather(
            _load(storage, _sheet()), _load(storage, _sheet()), return_exceptions=True
        )
    assert all(isinstance(item, RuntimeError) for item in results)
    failed.assert_awaited_once()
    assert not b3d._pending_floors
    assert (await _load(storage, _sheet())).floor is not None


def test_view_index_uses_only_current_dxf_and_preserves_order() -> None:
    result = {
        "attempt": 2,
        "pages": [
            {"index": 1, "views": [{"view": 2}, {"view": 1}, {"view": 3}, {"view": True}]},
            {"index": 0, "views": [{"view": 1}, {"view": 100}]},
            {"index": 999, "views": [{"view": 1}]},
        ],
        "artifacts": [
            {"name": f"views/{key}/plan_candidates.dxf"}
            for key in ["p001_v01", "p002_v01", "p002_v02", "p002_v02"]
        ],
    }
    job = Job(
        id=uuid.uuid4(), status=JobStatus.SUCCEEDED, attempt=2, payload={"cad_result": result}
    )
    index: b3d._ViewIndex = {}
    views = b3d._views_by_page(job, index)
    assert list(views.items()) == [(1, [2, 1]), (0, [1])]
    assert b3d._views_by_page(job, index) is views
    job.attempt = 3
    assert b3d._views_by_page(job, {}) == {}
