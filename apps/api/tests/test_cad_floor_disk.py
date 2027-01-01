"""Межпроцессный кеш этажей. Пустой LRU имитирует открытие в другом процессе."""

from __future__ import annotations

import asyncio
import json
import uuid
from array import array
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from app.contracts.cad_building3d import CadBuilding3dWallRead
from app.contracts.cad_constructions import CadConstructionProps, WallsOpening
from app.contracts.cad_floor3d import WallsOpeningExtras
from app.services import axes_proof, cad_geometry_cache
from app.services import cad_building3d as b3d
from app.services.cad_building3d_heights import WallInputs
from app.services.cad_constructions import PartitionHeight, ProjectSlab
from app.services.cad_partitions import RoomFootprint, ScopedHeight
from app.storage.base import StorageUnavailableError
from tests.test_cad_building3d_cache import WALLS_KEY, CountingStorage, _load, _sheet, _walls_bytes
from tests.test_cad_floor3d import NO_LEVELS, raw_document, raw_extras


@pytest.fixture(autouse=True)
def disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_VERSION", "test")
    b3d.floor_cache.clear()
    yield
    b3d.floor_cache.clear()


async def _storage() -> CountingStorage:
    storage = CountingStorage()
    await storage.put_bytes(WALLS_KEY, _walls_bytes(), content_type="application/json")
    return storage


def test_codec_restores_geometry_and_nested_types() -> None:
    raw = raw_document(title={"kind": "floor", "floors": ["2", "3"], "marks_mm": [3000, 6000]})
    raw["slab"] = raw_extras()["slab"]
    raw["openings"][0].update(kind="window", window={"bay_id": "w1"})
    sheet = replace(_sheet(), plan_parts=True)
    item = b3d._sheet_floor(sheet, raw, None, None, True)
    assert item.windows is not None and item.footprints.items and item.cores
    line = axes_proof.Line("А", (0.0, 1.0), (2.0, 1.0), False)
    oblique = b3d.ObliqueAxis("Б", (1.0, 2.0), (0.6, 0.8))
    axes = b3d.FloorAxes({"1": 2.5}, {"А": 1.0}, None, (oblique,), (line,))
    item = replace(
        item,
        axes=axes,
        coord_axes=(b3d.CoordAxis("V1", "1", "vertical", 2.5, 10.5),),
        windows=replace(item.windows, axes=axes, skipped_openings=frozenset({"a", "b"})),
    )
    data = b3d._encode_floor(item, "key")
    restored = b3d._decode_floor(data, "key")
    assert restored == item
    assert restored.floor is not None and restored.floor.walls
    assert isinstance(restored.floor.job_id, uuid.UUID)
    assert isinstance(restored.floor.walls[0], CadBuilding3dWallRead)
    assert isinstance(restored.typical, b3d.TypicalPlan)
    assert restored.axes.lines == (line,)
    assert restored.windows is not None and restored.windows.axes.lines == (line,)
    assert isinstance(restored.windows.skipped_openings, frozenset)
    assert isinstance(restored.windows.openings[0], WallsOpening)
    assert isinstance(restored.windows.extras[0], WallsOpeningExtras)
    assert isinstance(restored.footprints.coords, array)
    assert restored.footprints.unpack() == item.footprints.unpack()
    with pytest.raises(ValueError):
        b3d._decode_floor(data, "another")
    with pytest.raises(ValueError):
        b3d._decode_floor(data[:-1], "key")


async def test_only_changed_sheet_is_rebuilt() -> None:
    storage = await _storage()
    other = "walls/k2.json"
    await storage.put_bytes(other, _walls_bytes(), content_type="application/json")
    first = _sheet()
    second = replace(first, page_index=1, walls_key=other, plan_parts=True)
    before = await _load(storage, first)
    same = await _load(storage, second)
    b3d.floor_cache.clear()
    changed = replace(first, overrides=NO_LEVELS.model_copy(update={"slab_thickness_mm": 260}))
    after = await _load(storage, changed)
    loaded = await _load(storage, second)
    assert after != before and after.floor is not None and after.floor.slab_thickness_mm == 260
    assert loaded == same and loaded is not same
    assert await _load(storage, second) is loaded
    assert storage.reads == [WALLS_KEY, other, WALLS_KEY]
    b3d.floor_cache.clear()
    previous = await _load(storage, replace(first, previous_run_note="Прежний прогон"))
    assert previous.warnings[-1].code == "floor_previous_run"
    assert await _load(storage, first) == before
    assert storage.reads == [WALLS_KEY, other, WALLS_KEY]


async def test_disk_key_covers_sheet_inputs_and_format(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = await _storage()
    sheet = _sheet()
    inputs = WallInputs({}, (), None, ())
    room = RoomFootprint("room", "1", None, ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)))
    height = PartitionHeight(250, "manual", uuid.UUID(int=7))
    props = CadConstructionProps(height_override_mm=2400)
    variants = [
        sheet,
        replace(sheet, job_id=uuid.UUID(int=10)),
        replace(sheet, revision_id=uuid.UUID(int=11)),
        replace(sheet, document_id=uuid.UUID(int=12)),
        replace(sheet, page_index=2),
        replace(sheet, view=2),
        replace(sheet, label="АР 2"),
        replace(sheet, scale_key="scale"),
        replace(sheet, checks_key="checks"),
        replace(sheet, stamp_title="План"),
        replace(sheet, passport_kind="section"),
        replace(sheet, passport_building="2"),
        replace(sheet, passport_section="3"),
        replace(sheet, plan_parts=True),
        replace(sheet, wall_inputs=inputs),
        replace(sheet, wall_inputs=replace(inputs, page_pt=(100.0, 200.0))),
        replace(sheet, wall_inputs=replace(inputs, rooms=(room,))),
        replace(sheet, wall_inputs=replace(inputs, props={"aaaaaaaaaaaa": (props, True)})),
        replace(sheet, wall_inputs=replace(inputs, answers=(ScopedHeight(None, None, height),))),
    ]
    for variant in variants:
        b3d.floor_cache.clear()
        await _load(storage, variant)
    await _load(storage, sheet, False)
    await b3d._load_sheet_floor(
        storage, sheet, ProjectSlab(220, "АР"), True, asyncio.Semaphore(1), b3d.floor_cache.begin()
    )
    b3d.floor_cache.clear()
    monkeypatch.setattr(b3d, "_FLOOR_FORMAT", ("other",))
    await _load(storage, sheet)
    assert storage.reads == [WALLS_KEY] * (len(variants) + 3)


async def test_reread_after_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = await _storage()
    first = await _load(storage, _sheet())
    b3d.floor_cache.clear()
    read = cad_geometry_cache.read
    lock = Mock(wraps=cad_geometry_cache.lock)
    attempts = 0

    async def miss_once(namespace: str, key: str) -> bytes | None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return None
        lock.assert_called_once_with(namespace, key)
        return await read(namespace, key)

    monkeypatch.setattr(cad_geometry_cache, "read", miss_once)
    monkeypatch.setattr(cad_geometry_cache, "lock", lock)
    assert await _load(storage, _sheet()) == first
    assert attempts == 2 and storage.reads == [WALLS_KEY]


@pytest.mark.parametrize(
    "missing", ["QUANTOR_GEOMETRY_CACHE_DIR", "QUANTOR_GEOMETRY_CACHE_VERSION"]
)
async def test_disabled_uses_only_lru(missing: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(missing)
    fingerprint = Mock()
    monkeypatch.setattr(cad_geometry_cache, "fingerprint", fingerprint)
    storage = await _storage()
    first = await _load(storage, _sheet())
    assert await _load(storage, _sheet()) is first
    b3d.floor_cache.clear()
    assert await _load(storage, _sheet()) == first
    assert storage.reads == [WALLS_KEY, WALLS_KEY]
    fingerprint.assert_not_called()


async def test_cache_errors_do_not_repeat_or_hide_build(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = await _storage()
    monkeypatch.setattr(cad_geometry_cache, "lock", Mock(side_effect=OSError))
    monkeypatch.setattr(cad_geometry_cache, "read", AsyncMock(side_effect=[b"bad", OSError()]))
    write = AsyncMock(side_effect=OSError)
    monkeypatch.setattr(cad_geometry_cache, "write", write)
    first = await _load(storage, _sheet())
    assert first.floor is not None and storage.reads == [WALLS_KEY]
    write.assert_awaited_once()
    assert await _load(storage, _sheet()) is first
    b3d.floor_cache.clear()
    build = Mock(side_effect=RuntimeError("сборка"))
    monkeypatch.setattr(b3d, "_sheet_floor", build)
    with pytest.raises(RuntimeError, match="сборка"):
        await _load(storage, _sheet())
    build.assert_called_once()


async def test_no_disk_entry_for_storage_or_frame_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = CountingStorage()
    sheet = _sheet()
    write = AsyncMock()
    monkeypatch.setattr(cad_geometry_cache, "write", write)
    assert (await _load(storage, sheet)).floor is None
    with monkeypatch.context() as patch:
        patch.setattr(b3d, "read_walls", AsyncMock(side_effect=StorageUnavailableError))
        assert (await _load(storage, sheet)).storage_failed
    data = json.dumps({**raw_document(), "axes": {}}).encode()
    await storage.put_bytes(WALLS_KEY, data, content_type="application/json")
    frame, _ = await b3d._read_frame(storage, sheet, asyncio.Semaphore(1))
    with monkeypatch.context() as patch:
        patch.setattr(b3d, "_read_frame", AsyncMock(return_value=(frame, False)))
        assert (await _load(storage, sheet)).storage_failed
    write.assert_not_awaited()
    assert (await _load(storage, sheet)).floor is not None
    write.assert_awaited_once()
