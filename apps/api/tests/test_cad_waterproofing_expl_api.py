"""Маршруты гидроизоляции (ADR-0072): помещение экспликации, которого на плане не нашли."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.domain import Role
from app.models import CadWetRoomDecision
from tests.cad_waterproofing_api_support import EXCLUDED, Wet, accept, codes, error, wet
from tests.cad_waterproofing_support import block, expl, mark
from tests.conftest import make_context
from tests.test_cad_constructions_api import walls_tools

__all__ = ["walls_tools", "wet"]

WC = expl("т-0", "С/У")
DRY = expl("т-5", "Комната", 18.0)
BOX = (4000.0, -3000.0, 6000.0, -1000.0)
SKIP = {"room_id": "expl-002", **EXCLUDED}


def _rows(sheet: dict[str, Any]) -> list[tuple[bool, Any, bool]]:
    return [(r["covered"], r["decision"], r["unresolved"]) for r in sheet["expl_unplaced"]]


async def test_row_is_skipped_kept_by_a_new_run_and_returned(wet: Wet) -> None:
    await wet.engine(block(expl_unplaced=[DRY, WC]))
    first = await wet.read()
    assert [row["id"] for row in first["expl_unplaced"]] == ["expl-002"]
    assert codes(first) == {"expl_unplaced"} and first["incomplete"]

    # Принять нечего: контура нет. Сухая и несуществующая строка не найдены.
    assert error(await wet.decide(accept("expl-002"))) == (422, "VALIDATION_FAILED")
    for room_id in ("expl-001", "expl-009"):
        assert error(await wet.decide({"room_id": room_id, **EXCLUDED})) == (404, "NOT_FOUND")
    assert await wet.rows() == []

    for _repeat in range(2):
        saved = await wet.decide(SKIP)
        assert saved.status_code == 200, saved.text
        assert _rows(saved.json()) == [(False, "excluded", False)]
        assert not saved.json()["incomplete"]
    (row,) = await wet.rows()
    assert (row.x_norm, row.y_norm, row.area_mm2) == (None, None, None)
    assert (row.source, row.mark, row.name, row.expl_area_m2) == (
        "explication",
        "т-0",
        "С/У",
        3.25,
    )

    # Новый прогон сменил номер строки - снятое осталось снятым.
    await wet.engine(block(expl_unplaced=[WC]))
    again = await wet.read()
    assert _rows(again) == [(False, "excluded", False)] and not again["incomplete"]
    returned = await wet.delete("expl-001")
    assert returned.status_code == 200, returned.text
    assert _rows(returned.json()) == [(False, None, True)] and returned.json()["incomplete"]
    assert await wet.rows() == []


async def test_row_gone_after_a_run_leaves_a_lost_decision(wet: Wet) -> None:
    await wet.engine(block(expl_unplaced=[DRY, WC]))
    assert (await wet.decide(SKIP)).status_code == 200
    # Помещение подписали: снимали не его.
    await wet.engine(block(marks_unplaced=[mark("т-0", "С/У", (5000, -2000))]))
    sheet = await wet.read()
    assert sheet["lost_decisions"] == 1 and {"decision_lost", "marks_unplaced"} == codes(sheet)
    assert (await wet.delete("decisions/lost")).status_code == 200
    assert await wet.rows() == []


async def test_drawn_contour_closes_the_row(wet: Wet) -> None:
    await wet.engine(block(expl_unplaced=[DRY, WC, WC]))
    drawn = await wet.draw(BOX)
    assert drawn.status_code == 201, drawn.text
    sheet = drawn.json()
    assert _rows(sheet) == [(True, None, False), (False, None, True)]
    (room,) = sheet["rooms"]
    assert room["area_m2"] == pytest.approx(4.0) and "expl_unplaced" in codes(sheet)
    saved = (await wet.decide(SKIP)).json()
    assert "expl_unplaced" not in codes(saved)
    # Контур удалён - помещение снова ждёт.
    assert "expl_unplaced" in codes((await wet.delete(room["id"])).json())


async def test_contour_on_another_view_of_the_page_closes_the_row(wet: Wet) -> None:
    await wet.engine(block(expl_unplaced=[WC]))
    assert (await wet.draw(BOX)).status_code == 201
    (row,) = await wet.rows()
    row.view = 2
    await wet.session.commit()
    # Вида 2 в итоге преобразования нет: его решения ни на что не влияют.
    assert _rows(await wet.read()) == [(False, None, True)]
    await wet.page(None, views=(1, 2))
    assert _rows(await wet.read()) == [(True, None, False)]


async def test_stale_walls_and_viewer_are_refused(
    wet: Wet, build_api: Callable[..., AsyncClient]
) -> None:
    await wet.engine(block(expl_unplaced=[DRY, WC]))
    seen = await wet.sha()
    assert (await wet.decide(SKIP)).status_code == 200
    viewer = make_context(Role.VIEWER, platform_admin=False)
    async with build_api(viewer, settings=wet.settings) as reader:
        shown = await reader.get(wet.url)
        assert shown.status_code == 200 and _rows(shown.json()) == [(False, "excluded", False)]
        body = {"walls_sha256": seen, "decisions": [SKIP]}
        assert (await reader.put(f"{wet.url}/decisions", json=body)).status_code == 403
        returned = await reader.delete(f"{wet.url}/expl-002", params={"walls_sha256": seen})
        assert returned.status_code == 403

    await wet.engine(block(expl_unplaced=[WC]))
    late = await wet.api.put(f"{wet.url}/decisions", json=body)
    assert error(late) == (409, "CAD_WET_OUTDATED")
    late = await wet.api.delete(f"{wet.url}/expl-001", params={"walls_sha256": seen})
    assert error(late) == (409, "CAD_WET_OUTDATED")
    assert len(await wet.rows()) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"x_norm": 0.5, "y_norm": 0.5},
        {"area_mm2": 1},
        {"decision": "accepted", "owner": "mop", "upstand_length_mm": 1},
        {"room_kind": "mark"},
        {"source": "mark", "room_kind": "mark"},
        {"outline": []},
    ],
)
async def test_base_keeps_a_skipped_row_without_place_and_quantities(
    wet: Wet, change: dict[str, Any]
) -> None:
    await wet.engine(block(expl_unplaced=[DRY, WC]))
    assert (await wet.decide(SKIP)).status_code == 200
    (row,) = await wet.rows()
    with pytest.raises(IntegrityError):
        await wet.session.execute(
            update(CadWetRoomDecision).where(CadWetRoomDecision.id == row.id).values(**change)
        )
    await wet.session.rollback()
