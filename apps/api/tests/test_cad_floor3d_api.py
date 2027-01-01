"""3D-вид этажа (ADR-0039): уровень проекта, модель этажа, решения по отверстиям, границы доступа.

Скрипт `cad_walls` подменён заглушкой из тестов конструкций, дополненной полями cad_walls
v1.1 (плита, отверстия, перемычки). Режим `old` в файле `mode` отдаёт walls.json прежнего формата.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dev import DEV_USER_ID
from app.contracts.cad_floor3d import CadFloor3dLintelRead, CadFloor3dWarningRead
from app.domain import Role
from app.main import create_app
from app.models import (
    CadFacadeView,
    CadProjectLevels,
    CadSheetLevels,
    CadSlabHoleDecision,
    DocQuestionAnswer,
    Document,
    DocumentRevision,
    Job,
    Workspace,
)
from tests.cad_pins_helper import write_pins
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_constructions_api import (
    PARAMS,
    STUB,
    _ready_sheet,
    _url,
    lift_answer,
    lift_hall_zone,
    walls_settings,
)
from tests.test_cad_mep import _parent
from tests.test_cad_qa import A3_HEIGHT, A3_WIDTH

BASE = 47600
SECTION = "АР1.1 л. 45, разрез 4-4"
# Модель этажа, которую пишет заглушка для режима «новый walls.json».
EXTRAS = """
if mode != "old":
    doc["slab"] = {"shell": [[0.0, 0.0], [6000.0, 0.0], [6000.0, 4000.0], [0.0, 4000.0]],
                   "area_mm2": 24000000.0, "close_radius_mm": 600.0}
    doc["slab_holes"] = [
        {"id": "h1", "shell": [[1000.0, 1000.0], [2000.0, 1000.0], [2000.0, 2000.0],
                               [1000.0, 2000.0]],
         "area_mm2": 1000000.0, "status": "candidate", "reason": "enclosed_no_door"},
        {"id": "h2", "shell": [[3000.0, 1000.0], [4000.0, 1000.0], [4000.0, 3000.0],
                               [3000.0, 3000.0]],
         "area_mm2": 2000000.0, "status": "candidate", "reason": "enclosed_no_door"}]
    doc["openings"][0]["direction"] = [1.0, 0.0]
    doc["openings"][0]["lintel"] = [[500.0, 0.0], [1500.0, 0.0], [1500.0, 200.0], [500.0, 200.0]]
    doc["openings"][1]["direction"] = [1.0, 0.0]
    doc["openings"][1]["lintel"] = [[2000.0, 0.0], [3000.0, 0.0], [3000.0, 200.0], [2000.0, 200.0]]
"""
FLOOR_STUB = STUB.replace(
    "out = pathlib.Path(args.out)\n", EXTRAS + "out = pathlib.Path(args.out)\n"
)
assert FLOOR_STUB != STUB


@pytest.fixture
def floor_tools(tmp_path: Path) -> Path:
    root = tmp_path / "tools" / "cad_walls"
    (root / "params").mkdir(parents=True)
    (root / "cad_walls").mkdir()
    (root / "params" / "v1.json").write_text(json.dumps(PARAMS), encoding="utf-8")
    (root / "run_walls.py").write_text(FLOOR_STUB, encoding="utf-8")
    return root


def _floor(project_id: str, job_id: str, tail: str = "floor3d") -> str:
    return _url(project_id, job_id, tail)


def _codes(body: dict[str, Any]) -> list[str]:
    return [w["code"] for w in body["warnings"]]


def _only_door_lintel(body: Mapping[str, object]) -> Mapping[str, object]:
    """Разрыв без собственной высоты не наследует параметр соседней двери."""
    lintels = body["lintels"]
    assert isinstance(lintels, list) and len(lintels) == 1
    (door,) = lintels
    assert isinstance(door, dict)
    lintel = CadFloor3dLintelRead.model_validate(door, strict=True)
    assert lintel.opening_id == "door00000001" and lintel.kind == "door"
    warnings = body["warnings"]
    assert isinstance(warnings, list)
    issues = [CadFloor3dWarningRead.model_validate(w, strict=True) for w in warnings]
    (issue,) = [w for w in issues if w.code == "gap_height_missing"]
    assert "gap000000001" in issue.message
    assert body["doors"] == []  # в заглушке нет контура полотна
    return door


# ------------------------------------------------------------------ без базы


def test_routes_are_in_openapi() -> None:
    base = "/api/v1/projects/{project_id}/cad"
    paths = create_app(clean_settings()).openapi()["paths"]
    assert set(paths[f"{base}/levels"]) == {"get", "put"}
    sheet = f"{base}/{{job_id}}/views/{{page_index}}/{{view}}"
    assert set(paths[f"{sheet}/floor3d"]) == {"get"}
    assert set(paths[f"{sheet}/floor3d/holes/{{hole_key}}"]) == {"put"}


# ------------------------------------------------------------------ доступ


async def test_routes_are_closed_when_the_flag_is_off(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    project_id, job_id = str(uuid.uuid4()), str(uuid.uuid4())
    calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("get", f"/api/v1/projects/{project_id}/cad/levels", None),
        ("put", f"/api/v1/projects/{project_id}/cad/levels", {}),
        ("get", _floor(project_id, job_id), None),
        ("put", _floor(project_id, job_id, "floor3d/holes/abc"), {"enabled": True}),
    ]
    async with build_api(
        make_context(), settings=walls_settings(floor_tools, tmp_path, flag=False)
    ) as api:
        for method, url, body in calls:
            response = await api.request(method, url, json=body)
            assert response.status_code == 403, url
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED", url


async def test_foreign_workspace_sees_and_changes_nothing(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    second_id = second_workspace.id
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=settings) as foreign:
        levels = f"/api/v1/projects/{project_id}/cad/levels"
        for method, url, body in (
            ("get", levels, None),
            ("put", levels, {"slab_thickness_mm": 220, "slab_source_ref": SECTION}),
            ("get", _floor(project_id, job_id), None),
            ("put", _floor(project_id, job_id, "floor3d/holes/abc"), {"enabled": True}),
        ):
            response = await foreign.request(method, url, json=body)
            assert response.status_code == 404, url
    assert (await db_session.scalars(select(CadProjectLevels))).first() is None


async def test_viewer_reads_but_cannot_write(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
    viewer = make_context(Role.VIEWER, platform_admin=False)
    async with build_api(viewer, settings=settings) as reader:
        levels = f"/api/v1/projects/{project_id}/cad/levels"
        assert (await reader.get(levels)).status_code == 200
        assert (await reader.get(_floor(project_id, job_id))).status_code == 200
        assert (await reader.put(levels, json={})).status_code == 403
        hole = _floor(project_id, job_id, "floor3d/holes/abc")
        assert (await reader.put(hole, json={"enabled": True})).status_code == 403


async def test_floor3d_is_not_ready_until_walls_job_succeeds(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id, _base = await _parent(api, db_session, fake_storage)
        response = await api.get(_floor(project_id, job_id))
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "CAD_WALLS_NOT_READY"


# ------------------------------------------------------------------ уровень проекта


async def test_project_levels_roundtrip_and_validation(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, _job, _walls = await _ready_sheet(api, db_session, fake_storage, settings)
        url = f"/api/v1/projects/{project_id}/cad/levels"
        empty = await api.get(url)
        assert empty.status_code == 200
        assert empty.json() == {
            "slab_thickness_mm": None,
            "slab_source_ref": None,
            "updated_at": None,
        }

        for bad in (
            {"slab_thickness_mm": 220},
            {"slab_thickness_mm": 99, "slab_source_ref": SECTION},
            {"slab_thickness_mm": 1001, "slab_source_ref": SECTION},
            {"slab_thickness_mm": 220, "slab_source_ref": SECTION, "x": 1},
        ):
            assert (await api.put(url, json=bad)).status_code == 422, bad
        assert (
            await api.put(f"/api/v1/projects/{uuid.uuid4()}/cad/levels", json={})
        ).status_code == 404

        saved = await api.put(url, json={"slab_thickness_mm": 220, "slab_source_ref": SECTION})
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert (body["slab_thickness_mm"], body["slab_source_ref"]) == (220, SECTION)
        assert body["updated_at"] is not None
        assert (await api.get(url)).json() == body
        stored = (await db_session.scalars(select(CadProjectLevels))).one()
        assert str(stored.project_id) == project_id and stored.slab_thickness_mm == 220

        replaced = await api.put(url, json={"slab_thickness_mm": 250, "slab_source_ref": "АР2"})
        assert replaced.json()["slab_thickness_mm"] == 250
        cleared = await api.put(url, json={})
        assert cleared.json()["slab_thickness_mm"] is None
        assert cleared.json()["slab_source_ref"] is None


async def test_project_slab_reaches_constructions_totals_and_floor3d(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        before = (await api.get(_url(project_id, job_id, "constructions"))).json()
        assert before["heights"]["wall_height_mm"] == 2800
        assert before["heights"]["slab_thickness"]["source"] == "assumption"
        assert before["heights"]["slab_thickness_sheet_ref"] is None

        levels = f"/api/v1/projects/{project_id}/cad/levels"
        await api.put(levels, json={"slab_thickness_mm": 250, "slab_source_ref": SECTION})
        after = (await api.get(_url(project_id, job_id, "constructions"))).json()
        assert after["heights"]["wall_height_mm"] == 2750
        assert after["heights"]["slab_thickness"] == {
            "value_mm": 250,
            "source": "manual",
            "default_mm": 200,
        }
        assert after["heights"]["slab_thickness_sheet_ref"] == SECTION
        assert after["sheet_levels"]["slab_thickness_mm"] is None
        floor = (await api.get(_floor(project_id, job_id))).json()
        assert floor["slab"]["z_bottom_mm"] == BASE - 250
        assert floor["walls"][0]["z_top_mm"] == BASE + 2750

        # Переопределение листа сильнее проекта.
        sheet = await api.put(_url(project_id, job_id, "levels"), json={"slab_thickness_mm": 300})
        assert sheet.status_code == 200, sheet.text
        assert sheet.json()["heights"]["slab_thickness"]["value_mm"] == 300
        assert sheet.json()["heights"]["slab_thickness_sheet_ref"] is None
        floor = (await api.get(_floor(project_id, job_id))).json()
        assert floor["slab"]["z_bottom_mm"] == BASE - 300


# ------------------------------------------------------------------ модель этажа


async def test_floor3d_model_of_a_sheet(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        response = await api.get(_floor(project_id, job_id))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["units"] == "mm" and body["generator"] == "cad_walls.v1"
        assert body["base_z_mm"] == BASE and body["elevation_known"] is True
        assert body["heights"]["floor_elevation_source"] == "observed"
        assert body["slab"]["z_top_mm"] == BASE and body["slab"]["z_bottom_mm"] == BASE - 200
        assert body["slab"]["area_m2"] == 24.0
        assert [h["state"] for h in body["slab_holes"]] == ["enabled", "enabled"]
        assert [h["area_m2"] for h in body["slab_holes"]] == [1.0, 2.0]
        keys = [w["construction_key"] for w in body["walls"]]
        assert keys == ["aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc", "dddddddddddd"]
        assert body["walls"][0]["family"] == "masonry"
        assert body["walls"][3]["family"] == "monolith"
        assert body["walls"][2]["thickness_nominal_mm"] is None
        assert all(w["z_bottom_mm"] == BASE and w["z_top_mm"] == BASE + 2800 for w in body["walls"])
        door = _only_door_lintel(body)
        assert (door["z_bottom_mm"], door["z_top_mm"]) == (BASE + 2100, BASE + 2800)
        assert (door["door_height_mm"], door["door_height_source"]) == (2100, "assumption")
        assert body["bbox"] == [0.0, 0.0, 6000.0, 4000.0]
        assert _codes(body) == ["slab_holes_unreviewed", "gap_height_missing"]


async def test_old_walls_json_gives_walls_outdated(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    (floor_tools / "run_walls.py").write_text(FLOOR_STUB, encoding="utf-8")
    (floor_tools / "mode").write_text("old")
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        body = (await api.get(_floor(project_id, job_id))).json()
        assert _codes(body) == ["walls_outdated"]
        assert body["slab"] is None and body["slab_holes"] == [] and body["lintels"] == []
        assert len(body["walls"]) == 4
        missing = await api.put(
            _floor(project_id, job_id, "floor3d/holes/abc"), json={"enabled": True}
        )
        assert missing.status_code == 404


async def test_walls_from_older_generator_than_the_pin_give_walls_outdated(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    params = floor_tools / "params" / "v1.json"
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        # walls.json написан генератором cad_walls.v1; pins.json на минор выше - файл устарел.
        write_pins(tmp_path, walls=params, walls_version="cad_walls.v1.1")
        body = (await api.get(_floor(project_id, job_id))).json()
        assert _codes(body) == ["slab_holes_unreviewed", "walls_outdated"]
        assert len(body["walls"]) == 4
        assert body["lintels"] == [] and body["doors"] == []
        # При совместимой версии геометрия доступна, но высота разрыва всё ещё неизвестна.
        for pinned in ("cad_walls.v1", "cad_walls.v0.9"):
            write_pins(tmp_path, walls=params, walls_version=pinned)
            body = (await api.get(_floor(project_id, job_id))).json()
            assert _codes(body) == ["slab_holes_unreviewed", "gap_height_missing"], pinned
            door = _only_door_lintel(body)
            assert (door["door_height_mm"], door["door_height_source"]) == (2100, "assumption")


async def test_recompute_after_pin_change_creates_a_new_walls_job(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id, first = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        old = await db_session.get(Job, uuid.UUID(first))
        assert old is not None and old.payload["generator_version"] == "cad_walls.v1"
        write_pins(
            tmp_path, walls=floor_tools / "params" / "v1.json", walls_version="cad_walls.v1.1"
        )
        queued = await api.post(_url(project_id, job_id, "walls"))
        assert queued.status_code == 202, queued.text
        assert queued.json()["job_id"] != first
        new = await db_session.get(Job, uuid.UUID(queued.json()["job_id"]))
        assert new is not None
        assert new.payload["generator_version"] == "cad_walls.v1.1"
        assert new.idempotency_key != old.idempotency_key


async def test_sheet_floor_elevation_override_moves_the_model(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        url = _url(project_id, job_id, "levels")
        for bad in (-100001, 500001):
            assert (await api.put(url, json={"floor_elevation_mm": bad})).status_code == 422
        changed = await api.put(url, json={"floor_elevation_mm": 52000})
        assert changed.status_code == 200, changed.text
        body = changed.json()
        assert body["sheet_levels"]["floor_elevation_mm"] == 52000
        assert body["heights"]["floor_elevation_mm"] == 52000
        assert body["heights"]["floor_elevation_source"] == "manual"
        stored = (await db_session.scalars(select(CadSheetLevels))).one()
        assert str(stored.revision_id) == revision_id and stored.floor_elevation_mm == 52000

        floor = (await api.get(_floor(project_id, job_id))).json()
        assert floor["base_z_mm"] == 52000 and floor["slab"]["z_top_mm"] == 52000
        assert floor["walls"][0]["z_bottom_mm"] == 52000 and floor["walls"][0]["z_top_mm"] == 54800

        reset = await api.put(url, json={})
        assert reset.json()["heights"]["floor_elevation_source"] == "observed"
        assert (await api.get(_floor(project_id, job_id))).json()["base_z_mm"] == BASE


# ------------------------------------------------------------------ решения по отверстиям


async def test_hole_decision_changes_state_and_persists(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        first, second = (
            h["key"] for h in (await api.get(_floor(project_id, job_id))).json()["slab_holes"]
        )
        assert first != second and len(first) == 12

        missing = await api.put(
            _floor(project_id, job_id, "floor3d/holes/nosuchhole00"), json={"enabled": True}
        )
        assert missing.status_code == 404
        for bad in ({}, {"enabled": "maybe"}, {"enabled": True, "x": 1}):
            response = await api.put(_floor(project_id, job_id, f"floor3d/holes/{first}"), json=bad)
            assert response.status_code == 422, bad

        url = _floor(project_id, job_id, f"floor3d/holes/{first}")
        enabled = await api.put(url, json={"enabled": True})
        assert enabled.status_code == 200, enabled.text
        states = {h["key"]: h["state"] for h in enabled.json()["slab_holes"]}
        assert states == {first: "enabled", second: "enabled"}

        disabled = await api.put(url, json={"enabled": False})
        states = {h["key"]: h["state"] for h in disabled.json()["slab_holes"]}
        assert states == {first: "disabled", second: "enabled"}
        listed = (await api.get(_floor(project_id, job_id))).json()
        assert {h["key"]: h["state"] for h in listed["slab_holes"]} == states

        rows = (await db_session.scalars(select(CadSlabHoleDecision))).all()
        assert len(rows) == 1
        assert (str(rows[0].revision_id), rows[0].hole_key, rows[0].enabled) == (
            revision_id,
            first,
            False,
        )


# ------------------------------------------------------------------ зоны двери


async def _door_zone(
    api: AsyncClient, project_id: str, revision_id: str, *, height: int, mm: tuple[float, float]
) -> None:
    """Зона двери по двум точкам в мм DXF; кадр вида: начало (10, 20) pt, 35.2778 мм/pt."""
    factor, origin = 35.2778, (10.0, 20.0)
    width, height_pt = float(A3_WIDTH), float(A3_HEIGHT)
    points = [
        [(origin[0] + x / factor) / width, (origin[1] - 100.0 / factor) / height_pt] for x in mm
    ]
    created = await api.post(
        f"/api/v1/projects/{project_id}/cad/zones",
        json={
            "revision_id": revision_id,
            "page_index": 0,
            "kind": "door",
            "points": points,
            "door_height_mm": height,
        },
    )
    assert created.status_code == 201, created.text


async def test_door_zone_sets_lintel_height_through_the_view_frame(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        await _door_zone(api, project_id, revision_id, height=2300, mm=(500.0, 1500.0))
        body = (await api.get(_floor(project_id, job_id))).json()
        assert _codes(body) == ["slab_holes_unreviewed", "gap_height_missing"]
        door = _only_door_lintel(body)
        assert (door["door_height_mm"], door["door_height_source"]) == (2300, "manual")
        assert (door["z_bottom_mm"], door["z_top_mm"]) == (BASE + 2300, BASE + 2800)
        assert "door_zones_unmapped" not in _codes(body)
        # Только собственная зона разрыва (середина x=2500) даёт ему перемычку.
        await _door_zone(api, project_id, revision_id, height=2200, mm=(2000.0, 3000.0))
        after = (await api.get(_floor(project_id, job_id))).json()
        assert _codes(after) == ["slab_holes_unreviewed"]
        lintels = {item["opening_id"]: item for item in after["lintels"]}
        assert len(after["lintels"]) == 2 and set(lintels) == {"door00000001", "gap000000001"}
        assert lintels["door00000001"] == door
        gap = lintels["gap000000001"]
        assert (gap["kind"], gap["door_height_mm"], gap["door_height_source"]) == (
            "gap",
            2200,
            "manual",
        )
        assert (gap["z_bottom_mm"], gap["z_top_mm"]) == (BASE + 2200, BASE + 2800)
        # Свод листа берёт те же высоты: дверь - из своей зоны, разрыв посчитан.
        totals = (await api.get(_floor(project_id, job_id, "constructions"))).json()
        heights = {item["id"]: item["door_height_mm"] for item in totals["openings"]}
        assert heights["door00000001"] == 2300 and heights["gap000000001"] is None
        assert totals["summary"]["unaccounted_gap_openings"] == 0


# ------------------------------------------------------------------ зоны помещений входом cad_walls


async def test_recompute_walls_sends_room_zones_in_mm_as_job_input(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        factor, origin = 35.2778, (10.0, 20.0)
        # Квартира: прямоугольник 1000 x 2000 мм DXF ниже начала координат кадра вида.
        corners_mm = [(1000.0, -500.0), (2000.0, -500.0), (2000.0, -2500.0), (1000.0, -2500.0)]
        points = [
            [
                (origin[0] + x / factor) / float(A3_WIDTH),
                (origin[1] - y / factor) / float(A3_HEIGHT),
            ]
            for x, y in corners_mm
        ]
        created = await api.post(
            f"/api/v1/projects/{project_id}/cad/zones",
            json={
                "revision_id": revision_id,
                "page_index": 0,
                "kind": "room_apartment",
                "apartment_no": "1",
                "points": points,
            },
        )
        assert created.status_code == 201, created.text
        queued = await api.post(_url(project_id, job_id, "walls"))
        assert queued.status_code == 202, queued.text
        job = await db_session.get(Job, uuid.UUID(queued.json()["job_id"]))
        assert job is not None
        assert job.payload["zones_count"] == 1
        assert job.payload["zones_sha256"] and "zones_warning" not in job.payload
        key = f"revisions/{revision_id}/cad/walls-zones-input/{job.payload['zones_sha256']}.json"
        (zone,) = json.loads(fake_storage.objects[key])
        assert zone["kind"] == "room_apartment"
        for got, want in zip(zone["shell"], corners_mm, strict=True):
            assert got == pytest.approx(list(want), abs=0.2)


# ------------------------------------------------------------------ маячный ряд перегородок


async def _apartment_zones(api: AsyncClient, project_id: str, revision_id: str) -> None:
    """Две комнаты квартиры 1 по обе стороны перегородки bbbbbbbbbbbb (100 мм, y 0-200)."""
    factor, origin = 35.2778, (10.0, 20.0)
    for y_from, y_to in ((200.0, 700.0), (-1800.0, 0.0)):
        corners = [(0.0, y_from), (5000.0, y_from), (5000.0, y_to), (0.0, y_to)]
        created = await api.post(
            f"/api/v1/projects/{project_id}/cad/zones",
            json={
                "revision_id": revision_id,
                "page_index": 0,
                "kind": "room_apartment",
                "apartment_no": "1",
                "points": [
                    [
                        (origin[0] + x / factor) / float(A3_WIDTH),
                        (origin[1] - y / factor) / float(A3_HEIGHT),
                    ]
                    for x, y in corners
                ],
            },
        )
        assert created.status_code == 201, created.text


async def test_beacon_row_height_applies_to_constructions_and_3d_by_the_accepted_answer(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        await _apartment_zones(api, project_id, revision_id)

        # Ответа нет: высота этажа не подменяет высоту кладки ни в расчёте, ни в 3D.
        before = (await api.get(_url(project_id, job_id, "constructions"))).json()
        assert "apartment_partition_height_unknown" in [w["code"] for w in before["warnings"]]
        partition = next(c for c in before["constructions"] if c["id"] == "bbbbbbbbbbbb")
        assert partition["computed"]["height_mm"] is None
        assert partition["computed"]["height_basis"] == "apartment_partition"
        assert partition["computed"]["volume_m3"] is None
        assert partition["computed"]["status"] == "height_missing"
        assert before["summary"]["apartment_partition_count"] == 0
        floor_before = (await api.get(_floor(project_id, job_id))).json()
        assert "apartment_partition_height_unknown" in _codes(floor_before)
        early = {w["construction_key"]: w for w in floor_before["walls"]}
        assert early["bbbbbbbbbbbb"]["z_top_mm"] is None
        assert early["aaaaaaaaaaaa"]["z_top_mm"] == BASE + 2800

        answer = DocQuestionAnswer(
            project_id=uuid.UUID(project_id),
            question_code="apartment_partition_height",
            source="document",
            value={"kind": "length_mm", "display": "188", "numbers": [188]},
            file_name="АР ПЗ.pdf",
            page_index=4,
            quote="высотой 188 мм",
            catalog_version="test",
            confirmed_by=DEV_USER_ID,
        )
        db_session.add(answer)
        await db_session.commit()

        after = (await api.get(_url(project_id, job_id, "constructions"))).json()
        assert "apartment_partition_height_unknown" not in [w["code"] for w in after["warnings"]]
        partition = next(c for c in after["constructions"] if c["id"] == "bbbbbbbbbbbb")
        assert partition["computed"]["height_mm"] == 188
        assert partition["computed"]["height_basis"] == "apartment_partition"
        assert partition["computed"]["sources"]["height"] == "observed"
        # 5000 x 100 x 188 мм; дверей нет, разрыв без высоты проёма в объём не входит.
        assert partition["computed"]["volume_m3"] == pytest.approx(5000 * 100 * 188 / 1e9, abs=1e-4)
        wall = next(c for c in after["constructions"] if c["id"] == "aaaaaaaaaaaa")
        assert (wall["computed"]["height_mm"], wall["computed"]["height_basis"]) == (2800, "sheet")
        assert after["summary"]["apartment_partition_count"] == 1
        assert after["heights"]["apartment_partition_height"] == {
            "height_mm": 188,
            "source": "observed",
            "answer_id": str(answer.id),
            "file_name": "АР ПЗ.pdf",
            "page_index": 4,
            "quote": "высотой 188 мм",
        }

        floor = (await api.get(_floor(project_id, job_id))).json()
        walls = {w["construction_key"]: w for w in floor["walls"]}
        assert walls["bbbbbbbbbbbb"]["z_top_mm"] == BASE + 188
        assert walls["bbbbbbbbbbbb"]["height_basis"] == "apartment_partition"
        assert walls["aaaaaaaaaaaa"]["z_top_mm"] == BASE + 2800
        assert "apartment_partition_height_unknown" not in _codes(floor)


# ------------------------------------------------------------------ двери шахт лифтов


async def test_lift_door_gap_gets_its_height_in_3d_by_the_accepted_answer(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        await lift_hall_zone(api, project_id, revision_id)

        # Отсутствие ответа по лифту и отсутствие высоты разрыва — разные причины.
        before = (await api.get(_floor(project_id, job_id))).json()
        assert _codes(before) == [
            "lift_door_height_unknown",
            "slab_holes_unreviewed",
            "gap_height_missing",
        ]
        door = _only_door_lintel(before)
        assert (door["door_height_mm"], door["door_height_source"]) == (2100, "assumption")

        db_session.add(lift_answer(project_id, 2400))
        await db_session.commit()

        after = (await api.get(_floor(project_id, job_id))).json()
        assert _codes(after) == ["slab_holes_unreviewed"]
        lintels = {item["opening_id"]: item for item in after["lintels"]}
        assert len(after["lintels"]) == 2 and set(lintels) == {"door00000001", "gap000000001"}
        lift = lintels["gap000000001"]
        assert (lift["z_bottom_mm"], lift["z_top_mm"]) == (BASE + 2400, BASE + 2800)
        assert (lift["door_height_mm"], lift["door_height_source"]) == (2400, "observed")
        # Дверь с блоком остаётся на высоте двери листа.
        assert lintels["door00000001"]["door_height_mm"] == 2100
        assert lintels["door00000001"] == door


# ------------------------------------------------------------------ окна по фасадам (ADR-0048)

# Окно плана на южной стене (y 0..200, x 3000..4000) и оси 1, 2 по x = 0 и 6000 мм кадра вида.
FACADE_EXTRAS = """
if mode != "old":
    win = opening("win00000001", "window", "no_data", "aaaaaaaaaaaa")
    win.update({
        "width_source": "window_bay", "direction": [1.0, 0.0],
        "lintel": [[3000.0, 0.0], [4000.0, 0.0], [4000.0, 200.0], [3000.0, 200.0]],
        "lintel_material": None, "window": {"bay_id": "GLAZING_BAY_001"},
        "opening_height_mm": None, "opening_height_status": "unknown"})
    doc["openings"].append(win)
    doc["axes"] = {"items": [
        {"label": "1", "orient": "vertical", "pos_pt": 10.0},
        {"label": "2", "orient": "vertical", "pos_pt": 10.0 + 6000.0 / 35.2778}]}
"""
FACADE_STUB = FLOOR_STUB.replace(
    "out = pathlib.Path(args.out)\n", FACADE_EXTRAS + "out = pathlib.Path(args.out)\n"
)
assert FACADE_STUB != FLOOR_STUB


@pytest.fixture
def facade_tools(tmp_path: Path) -> Path:
    root = tmp_path / "tools" / "cad_walls"
    (root / "params").mkdir(parents=True)
    (root / "cad_walls").mkdir()
    (root / "params" / "v1.json").write_text(json.dumps(PARAMS), encoding="utf-8")
    (root / "run_walls.py").write_text(FACADE_STUB, encoding="utf-8")
    return root


async def _include_facade_document(db_session: AsyncSession, revision_id: str) -> Document:
    """Синтетический План.pdf не имеет шифра АР, включаем его в расчёт вручную."""
    revision = await db_session.get(DocumentRevision, uuid.UUID(revision_id))
    assert revision is not None
    document = await db_session.get(Document, revision.document_id)
    assert document is not None
    document.include_in_calc_override = True
    return document


def _facade_view(
    parent: Job, revision_id: str, project_id: str, *, status: str, seq: int = 0
) -> CadFacadeView:
    """Южный вид «в осях 1-2»: c = 7500 x - 750; окно 3000..4000, подоконник 900, верх 2400."""
    decided = status != "candidate"
    return CadFacadeView(
        workspace_id=parent.workspace_id,
        project_id=uuid.UUID(project_id),
        job_id=parent.id,
        revision_id=uuid.UUID(revision_id),
        seq=seq,
        page_index=7,
        view_key="p8v1",
        title="Фасад в осях 1-2",
        body="vector",
        scale_status="fitted",
        mm_per_pt=1.0,
        residual_mm=0.0,
        bbox=[0.0, 0.0, 1.0, 1.0],
        axes=[
            {"label": "1", "x": 0.1, "y": 0.95},
            {"label": "2", "x": 0.9, "y": 0.95},
        ],
        marks=[],
        floors=[],
        windows=[
            {
                "bbox": [3750.0 / 7500.0, 0.3, 4750.0 / 7500.0, 0.4],
                "width_mm": 1000,
                "z_bottom_mm": BASE + 900,
                "z_top_mm": BASE + 2400,
                "height_mm": 1500,
                "source": "observed",
            }
        ],
        window_count=1,
        status=status,
        decided_by=DEV_USER_ID if decided else None,
        decided_at=datetime.now(UTC) if decided else None,
    )


async def test_facade_view_gives_window_heights_to_floor3d_and_accepted_ones_to_constructions(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    facade_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(facade_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        parent = await db_session.get(Job, uuid.UUID(job_id))
        assert parent is not None
        # Видов нет: окно без высоты не строится.
        none = (await api.get(_floor(project_id, job_id))).json()
        assert none["windows"] == [] and "window_height_unknown" in _codes(none)

        await _include_facade_document(db_session, revision_id)
        view = _facade_view(parent, revision_id, project_id, status="candidate")
        db_session.add(view)
        await db_session.commit()

        body = (await api.get(_floor(project_id, job_id))).json()
        [window] = body["windows"]
        assert window["opening_id"] == "win00000001" and window["accepted"] is False
        assert (window["sill_mm"], window["head_mm"]) == (900, 2400)
        assert (window["sill_z_bottom_mm"], window["sill_z_top_mm"]) == (BASE, BASE + 900)
        assert window["glass_z_top_mm"] == BASE + 2400
        assert window["facade_view_key"] == "p8v1" and window["facade_page_index"] == 7
        assert window["facade_revision_id"] == revision_id
        lintel = next(i for i in body["lintels"] if i["opening_id"] == "win00000001")
        assert (lintel["z_bottom_mm"], lintel["z_top_mm"]) == (BASE + 2400, BASE + 2800)
        assert "facade_windows_unaccepted" in _codes(body)
        assert "window_height_unknown" not in _codes(body)

        # Кандидат в объём кладки не входит и даёт предупреждение листа.
        calc_url = _url(project_id, job_id, "constructions")
        candidate = (await api.get(calc_url)).json()
        host = next(c for c in candidate["constructions"] if c["id"] == "aaaaaaaaaaaa")
        warning_codes = [w["code"] for w in candidate["warnings"]]
        assert "facade_windows_candidate" in warning_codes

        view.status, view.decided_by, view.decided_at = "accepted", DEV_USER_ID, datetime.now(UTC)
        await db_session.commit()

        accepted = (await api.get(_floor(project_id, job_id))).json()
        assert accepted["windows"][0]["accepted"] is True
        assert "facade_windows_unaccepted" not in _codes(accepted)
        done = (await api.get(calc_url)).json()
        host_done = next(c for c in done["constructions"] if c["id"] == "aaaaaaaaaaaa")
        # Окно 1000 x 200 x (2800 - (2400 - 900)) = 0.26 м3 добавляется к объёму хозяина.
        assert host_done["computed"]["volume_m3"] == pytest.approx(
            host["computed"]["volume_m3"] + 0.26, abs=1e-4
        )
        assert "facade_windows_candidate" not in [w["code"] for w in done["warnings"]]


async def test_only_the_latest_revision_of_a_document_gives_facade_views(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    facade_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(facade_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        parent = await db_session.get(Job, uuid.UUID(job_id))
        old = await db_session.get(DocumentRevision, uuid.UUID(revision_id))
        assert parent is not None and old is not None
        document = await _include_facade_document(db_session, revision_id)
        new = DocumentRevision(
            document_id=old.document_id,
            source_filename="b.pdf",
            source_mime="application/pdf",
            source_size=1,
            source_sha256="b" * 64,
            storage_key=f"test/{uuid.uuid4()}",
        )
        db_session.add(new)
        await db_session.flush()
        db_session.add(_facade_view(parent, revision_id, project_id, status="accepted"))
        await db_session.commit()
        before = (await api.get(_floor(project_id, job_id))).json()
        # Даже пока в новой ревизии нет видов, высоту из старой подставлять нельзя.
        assert before["windows"] == []

        # Новая ревизия с видом-кандидатом: виды старой не используются.
        db_session.add(_facade_view(parent, str(new.id), project_id, status="candidate", seq=1))
        await db_session.commit()
        after = (await api.get(_floor(project_id, job_id))).json()
        [window] = after["windows"]
        assert window["accepted"] is False
        assert window["facade_revision_id"] == str(new.id)

        document.include_in_calc_override = False
        await db_session.commit()
        assert (await api.get(_floor(project_id, job_id))).json()["windows"] == []


async def test_unreadable_sheet_frame_does_not_break_floor3d_and_constructions(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    facade_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(facade_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        parent = await db_session.get(Job, uuid.UUID(job_id))
        assert parent is not None
        await _include_facade_document(db_session, revision_id)
        db_session.add(_facade_view(parent, revision_id, project_id, status="accepted"))
        await db_session.commit()
        for key in [k for k in fake_storage.objects if k.endswith("/scale.json")]:
            del fake_storage.objects[key]
        floor = await api.get(_floor(project_id, job_id))
        assert floor.status_code == 200, floor.text
        body = floor.json()
        assert body["windows"] == [] and "facade_windows_no_frame" in _codes(body)
        calc = await api.get(_url(project_id, job_id, "constructions"))
        assert calc.status_code == 200, calc.text
