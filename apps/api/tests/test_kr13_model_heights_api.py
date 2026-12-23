"""КР13-05b: разрыв на реальном пути API, синтетические данные тестовой БД."""

from collections.abc import Callable
from pathlib import Path

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_constructions_api import (
    _ready_sheet,
    lift_answer,
    lift_hall_zone,
    walls_settings,
)
from tests.test_cad_floor3d_api import BASE, _codes, _door_zone, _floor
from tests.test_cad_floor3d_api import floor_tools as floor_tools


async def test_anonymous_gap_needs_its_own_answer_or_zone(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project, revision, job, _ = await _ready_sheet(api, db_session, fake_storage, settings)
        url = _floor(project, job)
        await lift_hall_zone(api, project, revision)
        await _door_zone(api, project, revision, height=2300, mm=(500, 1500))
        before = (await api.get(url)).json()
        assert {"gap_height_missing", "lift_door_height_unknown"} <= set(_codes(before))
        (door,) = before["lintels"]
        assert door["opening_id"] == "door00000001"
        assert door["z_bottom_mm"] == BASE + 2300

        db_session.add(lift_answer(project, 2400))
        await db_session.commit()
        after = (await api.get(url)).json()
        assert "gap_height_missing" not in _codes(after)
        assert "lift_door_height_unknown" not in _codes(after)
        lintels = {item["opening_id"]: item for item in after["lintels"]}
        assert lintels[door["opening_id"]] == door
        gap = lintels["gap000000001"]
        assert gap["door_height_source"] == "observed"
        assert (gap["z_bottom_mm"], gap["z_top_mm"]) == (BASE + 2400, BASE + 2800)

        await _door_zone(api, project, revision, height=2200, mm=(2000, 3000))
        manual = (await api.get(url)).json()
        lintels = {item["opening_id"]: item for item in manual["lintels"]}
        assert lintels[door["opening_id"]] == door
        assert lintels["gap000000001"]["door_height_source"] == "manual"
        assert lintels["gap000000001"]["z_bottom_mm"] == BASE + 2200
        assert manual["walls"] == after["walls"] == before["walls"]
