"""Плита перекрытия в API конструкций: список, итоги, свойства, ВОР (заглушка — из 3D-тестов)."""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CadSlabHoleDecision
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_constructions_api import (
    STUB,
    _construction,
    _ready_sheet,
    _recompute,
    _url,
    walls_settings,
)
from tests.test_cad_floor3d_api import FLOOR_STUB, floor_tools

__all__ = ["floor_tools"]

SLAB_FIELDS = '"area_mm2": 24000000.0, "close_radius_mm": 600.0}'
assert SLAB_FIELDS in FLOOR_STUB


@pytest.fixture
def floor_tools_with_slab_id(floor_tools: Path) -> Path:
    """Тот же walls.json, но плита несёт `id` и `kind` (новый движок)."""
    stub = floor_tools / "run_walls.py"
    stub.write_text(
        FLOOR_STUB.replace(
            SLAB_FIELDS, '"area_mm2": 24000000.0, "id": "slab", "kind": "floor_slab"}'
        ),
        encoding="utf-8",
    )
    return floor_tools


async def _setup(
    api: AsyncClient,
    db_session: AsyncSession,
    storage: FakeObjectStorage,
    tools: Path,
    tmp_path: Path,
) -> tuple[str, str]:
    project_id, _rev, job_id, _walls = await _ready_sheet(
        api, db_session, storage, walls_settings(tools, tmp_path)
    )
    return project_id, job_id


async def test_slab_is_a_construction_of_the_sheet(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools_with_slab_id: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools_with_slab_id, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, job_id = await _setup(
            api, db_session, fake_storage, floor_tools_with_slab_id, tmp_path
        )
        body = (await api.get(_url(project_id, job_id, "constructions"))).json()
        assert body["constructions"][-1]["id"] == "slab"
        slab = _construction(body, "slab")
        # Оба отверстия включены (решений нет): 24 - 1 - 2 = 21 м2, плита 200 мм -> 4,2 м3.
        assert slab["kind"] == "floor_slab" and slab["computed"]["area_m2"] == 21.0
        assert slab["computed"]["volume_m3"] == pytest.approx(4.2)
        assert len(slab["polygon"]["holes"]) == 2
        assert body["summary"]["total_count"] == 5
        group = next(t for t in body["totals"] if t["kind"] == "floor_slab")
        assert group["area_m2"] == 21.0 and group["thickness_mm"] == 200.0
        assert all(t["area_m2"] is None for t in body["totals"] if t["kind"] != "floor_slab")

        # Решение по отверстию «Не отверстие» возвращает его площадь плите.
        floor = (await api.get(_url(project_id, job_id, "floor3d"))).json()
        key = floor["slab_holes"][1]["key"]
        hole = await api.put(
            _url(project_id, job_id, f"floor3d/holes/{key}"), json={"enabled": False}
        )
        assert hole.status_code == 200, hole.text
        after = (await api.get(_url(project_id, job_id, "constructions"))).json()
        slab = _construction(after, "slab")
        assert slab["computed"]["area_m2"] == 23.0 and len(slab["polygon"]["holes"]) == 1
        assert slab["computed"]["volume_m3"] == pytest.approx(4.6)
        # Модель 3D прежняя: конструкции плиты в ней нет.
        assert all(
            w["construction_key"] != "slab"
            for w in (await api.get(_url(project_id, job_id, "floor3d"))).json()["walls"]
        )


async def test_slab_props_thickness_and_accept(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, job_id = await _setup(api, db_session, fake_storage, floor_tools, tmp_path)
        url = _url(project_id, job_id, "constructions/slab/props")
        put = await api.put(
            url, json={"props": {"thickness_override_mm": 250, "material": "monolith_concrete"}}
        )
        assert put.status_code == 200, put.text
        slab = put.json()
        assert slab["computed"]["thickness_mm"] == 250.0
        assert slab["computed"]["sources"]["thickness"] == "manual"
        assert slab["computed"]["volume_m3"] == pytest.approx(21.0 * 0.25)
        assert slab["material"]["value"] == "monolith_concrete"
        bulk = await api.put(
            _url(project_id, job_id, "constructions/props:bulk"),
            json={"keys": ["slab"], "props_patch": {}, "accepted": True},
        )
        assert bulk.status_code == 200, bulk.text
        assert bulk.json()["changed"] == 1
        group = next(t for t in bulk.json()["totals"] if t["kind"] == "floor_slab")
        assert (group["thickness_mm"], group["material"]) == (250.0, "monolith_concrete")
        body = (await api.get(_url(project_id, job_id, "constructions"))).json()
        assert _construction(body, "slab")["accepted"] is True
        # Неизвестный адрес по-прежнему отвергается.
        bad = await api.put(
            _url(project_id, job_id, "constructions/nope/props"), json={"props": {}}
        )
        assert bad.status_code == 404
        levels = await api.put(_url(project_id, job_id, "levels"), json={"slab_thickness_mm": 300})
        assert levels.status_code == 200, levels.text
        assert any(
            t["kind"] == "floor_slab" and t["thickness_mm"] == 250.0
            for t in levels.json()["totals"]
        )


async def test_sheet_without_slab_has_no_slab_construction(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    (floor_tools / "run_walls.py").write_text(STUB, encoding="utf-8")
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, job_id = await _setup(api, db_session, fake_storage, floor_tools, tmp_path)
        body = (await api.get(_url(project_id, job_id, "constructions"))).json()
        assert all(c["kind"] != "floor_slab" for c in body["constructions"])
        assert all(t["kind"] != "floor_slab" for t in body["totals"])
        assert body["summary"]["total_count"] == 4
        missing = await api.put(
            _url(project_id, job_id, "constructions/slab/props"), json={"props": {}}
        )
        assert missing.status_code == 404


async def test_vor_coverage_includes_the_slab_group(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, job_id = await _setup(api, db_session, fake_storage, floor_tools, tmp_path)
        response = await api.get(_url(project_id, job_id, "vor-coverage"))
        assert response.status_code == 200, response.text
        keys = [g["group_key"] for g in response.json()["groups"]]
        assert "floor_slab|200|" in keys


@pytest.fixture
def floor_tools_two_part_slab(floor_tools: Path) -> Path:
    """walls.json с плитой из двух частей (cad_walls v1.27): 24 м2 и 9 м2, отверстия - в первой."""
    stub = floor_tools / "run_walls.py"
    second = "[[8000.0, 0.0], [11000.0, 0.0], [11000.0, 3000.0], [8000.0, 3000.0]]"
    stub.write_text(
        FLOOR_STUB.replace(
            SLAB_FIELDS,
            '"area_mm2": 33000000.0, "parts": ['
            '{"shell": [[0.0, 0.0], [6000.0, 0.0], [6000.0, 4000.0], [0.0, 4000.0]],'
            ' "area_mm2": 24000000.0},'
            f' {{"shell": {second}, "area_mm2": 9000000.0}}]}}',
        ),
        encoding="utf-8",
    )
    return floor_tools


async def test_two_part_slab_gives_a_construction_per_part(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools_two_part_slab: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools_two_part_slab, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, job_id = await _setup(
            api, db_session, fake_storage, floor_tools_two_part_slab, tmp_path
        )
        body = (await api.get(_url(project_id, job_id, "constructions"))).json()
        assert [c["id"] for c in body["constructions"]][-2:] == ["slab", "slab-2"]
        main, second = _construction(body, "slab"), _construction(body, "slab-2")
        assert main["computed"]["area_m2"] == 21.0 and len(main["polygon"]["holes"]) == 2
        assert second["computed"]["area_m2"] == 9.0 and second["polygon"]["holes"] == []
        assert body["summary"]["total_count"] == 6
        group = next(t for t in body["totals"] if t["kind"] == "floor_slab")
        assert group["count"] == 2 and group["area_m2"] == 30.0

        # Адрес второй части известен: параметры сохраняются, итог пересчитывается.
        put = await api.put(
            _url(project_id, job_id, "constructions/slab-2/props"),
            json={"props": {"thickness_override_mm": 300}},
        )
        assert put.status_code == 200, put.text
        assert put.json()["computed"]["volume_m3"] == pytest.approx(9.0 * 0.3)
        bulk = await api.put(
            _url(project_id, job_id, "constructions/props:bulk"),
            json={"keys": ["slab", "slab-2"], "props_patch": {}, "accepted": True},
        )
        assert bulk.status_code == 200, bulk.text
        assert bulk.json()["changed"] == 2
        assert (
            await api.put(
                _url(project_id, job_id, "constructions/slab-3/props"), json={"props": {}}
            )
        ).status_code == 404


async def test_bulk_on_extra_slab_part_keeps_params_inherited_from_the_main_slab(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools_two_part_slab: Path,
    tmp_path: Path,
) -> None:
    """У `slab-2` нет своей записи: пакетное «принять» не должно обнулять унаследованное."""
    settings = walls_settings(floor_tools_two_part_slab, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, job_id = await _setup(
            api, db_session, fake_storage, floor_tools_two_part_slab, tmp_path
        )
        put = await api.put(
            _url(project_id, job_id, "constructions/slab/props"),
            json={"props": {"thickness_override_mm": 250, "material": "monolith_concrete"}},
        )
        assert put.status_code == 200, put.text
        bulk = await api.put(
            _url(project_id, job_id, "constructions/props:bulk"),
            json={"keys": ["slab-2"], "props_patch": {}, "accepted": True},
        )
        assert bulk.status_code == 200, bulk.text
        body = (await api.get(_url(project_id, job_id, "constructions"))).json()
        second = _construction(body, "slab-2")
        assert second["props"]["thickness_override_mm"] == 250
        assert second["material"]["value"] == "monolith_concrete"
        assert second["accepted"] is True
        assert second["computed"]["volume_m3"] == pytest.approx(9.0 * 0.25)


async def test_acceptance_of_the_main_slab_is_not_inherited_by_the_extra_part(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools_two_part_slab: Path,
    tmp_path: Path,
) -> None:
    """Параметры `slab-2` берутся у `slab`, принятие - нет: каждую часть принимает человек."""
    settings = walls_settings(floor_tools_two_part_slab, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, job_id = await _setup(
            api, db_session, fake_storage, floor_tools_two_part_slab, tmp_path
        )
        accept = await api.put(
            _url(project_id, job_id, "constructions/slab/props"),
            json={"props": {"thickness_override_mm": 250}, "accepted": True},
        )
        assert accept.status_code == 200, accept.text
        body = (await api.get(_url(project_id, job_id, "constructions"))).json()
        main, second = _construction(body, "slab"), _construction(body, "slab-2")
        assert main["accepted"] is True
        assert second["accepted"] is False and second["props"]["thickness_override_mm"] == 250
        # Правка параметров части без `accepted` принятие основной плиты не подхватывает.
        edited = await api.put(
            _url(project_id, job_id, "constructions/slab-2/props"),
            json={"props": {"thickness_override_mm": 300}},
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["accepted"] is False
        # Пакетная правка без `accepted` - тоже.
        bulk = await api.put(
            _url(project_id, job_id, "constructions/props:bulk"),
            json={"keys": ["slab-2"], "props_patch": {"thickness_override_mm": 320}},
        )
        assert bulk.status_code == 200, bulk.text
        body = (await api.get(_url(project_id, job_id, "constructions"))).json()
        assert _construction(body, "slab-2")["accepted"] is False
        assert _construction(body, "slab")["accepted"] is True


MOVED = """
    doc["slab_holes"][1]["shell"] = [[x + 6.0, y] for x, y in doc["slab_holes"][1]["shell"]]
"""
SHRUNK = """
    doc["slab"]["shell"] = [[0.0, 0.0], [5000.0, 0.0], [5000.0, 4000.0], [0.0, 4000.0]]
    doc["slab"]["area_mm2"] = 20000000.0
"""


def _patch_stub(tools: Path, extra: str) -> None:
    anchor = "out = pathlib.Path(args.out)\n"
    assert anchor in FLOOR_STUB
    (tools / "run_walls.py").write_text(
        FLOOR_STUB.replace(anchor, textwrap.dedent(extra) + anchor), encoding="utf-8"
    )


async def test_recompute_keeps_the_hole_decision_and_drops_a_stale_acceptance(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        ids = await _setup(api, db_session, fake_storage, floor_tools, tmp_path)
        constructions, props = _url(*ids, "constructions"), _url(*ids, "constructions/slab/props")

        async def slab() -> tuple[float, bool, list[str]]:
            body = (await api.get(constructions)).json()
            item = _construction(body, "slab")
            return (
                item["computed"]["area_m2"],
                item["accepted"],
                [w["code"] for w in body["warnings"]],
            )

        key = (await api.get(_url(*ids, "floor3d"))).json()["slab_holes"][1]["key"]
        hole = await api.put(_url(*ids, f"floor3d/holes/{key}"), json={"enabled": False})
        assert hole.status_code == 200, hole.text
        assert (await api.put(props, json={"props": {}, "accepted": True})).status_code == 200
        assert (await slab())[:2] == (23.0, True)
        seen = (await api.get(constructions)).json()["walls_sha256"]

        # Отверстие сдвинулось на 6 мм: решение «не отверстие» перенесено, плита та же.
        _patch_stub(floor_tools, MOVED)
        await _recompute(api, db_session, fake_storage, settings, ids)
        moved = (await api.get(_url(*ids, "floor3d"))).json()["slab_holes"][1]
        assert moved["key"] != key and moved["state"] == "disabled"
        # 3D переносит решение в памяти, пишет его только запрос с commit.
        stored = (await db_session.scalars(select(CadSlabHoleDecision.hole_key))).all()
        assert list(stored) == [key]
        area, accepted, codes = await slab()
        assert (area, accepted) == (23.0, True) and "slab_acceptance_stale" not in codes
        rows = (await db_session.scalars(select(CadSlabHoleDecision.hole_key))).all()
        assert list(rows) == [moved["key"]]

        # Контур стал другим: «принято» снято с предупреждением и правкой параметров не вернулось.
        _patch_stub(floor_tools, MOVED + SHRUNK)
        await _recompute(api, db_session, fake_storage, settings, ids)
        area, accepted, codes = await slab()
        assert (area, accepted) == (19.0, False) and "slab_acceptance_stale" in codes
        edited = await api.put(props, json={"props": {"thickness_override_mm": 250}})
        assert edited.json()["accepted"] is False
        # Человек смотрел прежний результат: новый контур вслепую не принимается.
        stale = {"accepted": True, "walls_sha256": seen}
        refused = await api.put(props, json={"props": {}, **stale})
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "CAD_WALLS_CHANGED"
        bulk = await api.put(
            _url(*ids, "constructions/props:bulk"),
            json={"keys": ["slab"], "props_patch": {}, **stale},
        )
        assert bulk.status_code == 409, bulk.text
        assert (await api.put(props, json={"props": {}, "accepted": True})).status_code == 200
        area, accepted, codes = await slab()
        assert accepted is True and "slab_acceptance_stale" not in codes
