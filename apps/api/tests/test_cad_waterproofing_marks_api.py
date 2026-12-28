"""Маршруты гидроизоляции (ADR-0072): снятая марка, связь с контуром, границы вида."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.models import CadWetRoomDecision
from tests.cad_waterproofing_api_support import EXCLUDED, Wet, accept, codes, error, wet
from tests.cad_waterproofing_support import BATH, block, decision, manual, mark
from tests.test_cad_constructions_api import walls_tools

__all__ = ["walls_tools", "wet"]

WC = mark("т-0", "С/У", (20_000, -2000))
KITCHEN = mark("т-3", "Кухня-столовая", (11_000, -5000))
ZONE = (7000.0, -3000.0, 9000.0, -1000.0)
BATH_BOX = (1000.0, -4000.0, 3000.0, -1000.0)


def _marks(sheet: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
    return {item["mark"]: (item["decision"], item["covered_by"]) for item in sheet["unplaced"]}


async def test_mark_is_skipped_and_returned(wet: Wet) -> None:
    await wet.engine(block(marks_unplaced=[WC, KITCHEN]))
    first = await wet.read()
    ids = {item["mark"]: item["id"] for item in first["unplaced"]}
    assert {"marks_unplaced", "kitchen_zone_missing"} <= codes(first)

    refused = await wet.decide(accept(ids["т-0"]))
    assert error(refused) == (422, "VALIDATION_FAILED") and await wet.rows() == []
    assert error(await wet.decide({"room_id": "mark-999", **EXCLUDED})) == (404, "NOT_FOUND")

    pair = [{"room_id": room_id, **EXCLUDED} for room_id in ids.values()]
    saved = await wet.decide(*pair)
    assert saved.status_code == 200, saved.text
    assert _marks(saved.json()) == {"т-0": ("excluded", None), "т-3": ("excluded", None)}
    assert not saved.json()["incomplete"]
    # Повтор заменяет решение; потерянным оно не считается.
    assert (await wet.decide(*pair)).status_code == 200
    assert len(await wet.rows()) == 2
    assert (await wet.delete("decisions/lost")).status_code == 200
    assert len(await wet.rows()) == 2

    # Новый прогон сменил номера марок - снятое осталось снятым.
    await wet.engine(block(marks_unplaced=[KITCHEN, WC]))
    again = await wet.read()
    assert not again["incomplete"]
    ids = {item["mark"]: item["id"] for item in again["unplaced"]}
    returned = await wet.delete(ids["т-0"])
    assert returned.status_code == 200, returned.text
    assert _marks(returned.json())["т-0"] == (None, None)
    assert codes(returned.json()) == {"marks_unplaced"}


async def test_kitchen_zone_is_linked_to_its_mark(wet: Wet) -> None:
    await wet.engine(block(marks_unplaced=[KITCHEN]))
    (item,) = (await wet.read())["unplaced"]
    wrong = await wet.draw(ZONE, mark_id=item["id"])
    assert error(wrong) == (422, "VALIDATION_FAILED")
    assert error(await wet.draw(ZONE, mark_id="mark-9")) == (404, "NOT_FOUND")
    assert await wet.rows() == []

    # Марку сняли, а потом обвели зону: снятие больше не действует.
    assert (await wet.decide({"room_id": item["id"], **EXCLUDED})).status_code == 200
    drawn = await wet.draw(ZONE, mark_id=item["id"], room_class="kitchen")
    assert drawn.status_code == 201, drawn.text
    (room,) = drawn.json()["rooms"]
    assert room["linked_mark_id"] == item["id"]
    assert _marks(drawn.json()) == {"т-3": (None, room["id"])}
    assert "kitchen_zone_missing" not in codes(drawn.json())
    # Контур удалён - марка снова ждёт зону.
    assert "kitchen_zone_missing" in codes((await wet.delete(room["id"])).json())


async def test_new_doubt_after_a_run_outdates_the_decision(wet: Wet) -> None:
    template_id = await wet.template()
    assert (await wet.decide(accept("r001", template_id))).json()["totals"]["accepted"][
        "rooms"
    ] == 1
    await wet.engine(block(BATH | {"status": "check", "reasons": ["gap_unknown"]}))
    sheet = await wet.read()
    assert sheet["totals"]["accepted"]["rooms"] == 0 and "decision_outdated" in codes(sheet)
    # Приняли вместе с замечанием - оно больше не новое.
    again = (await wet.decide(accept("r001", template_id))).json()
    assert again["totals"]["accepted"]["rooms"] == 1 and "decision_outdated" not in codes(again)


async def test_manual_contour_stays_inside_its_view(wet: Wet) -> None:
    await wet.engine(block())
    await wet.page([0.0, -5000.0, 10_000.0, 0.0], views=(1, 2))
    # Другой вид той же страницы: масштаб там свой, площадь вышла бы чужой.
    outside = await wet.draw((15_000, -4000, 17_000, -1000))
    assert error(outside) == (422, "VALIDATION_FAILED")
    assert "границы вида" in outside.json()["detail"]["message"]
    # Одна вершина за границей - тоже отказ.
    assert error(await wet.draw((8000, -4000, 12_000, -1000)))[0] == 422
    assert await wet.rows() == []
    # Рука ошиблась на толщину линии - не отказ.
    assert (await wet.draw((-100, -3000, 2000, -1000))).status_code == 201

    # Вид на странице один: чужого масштаба нет, а рамка могла срезать повёрнутое крыло.
    await wet.page([0.0, -5000.0, 10_000.0, 0.0], views=(1,))
    assert (await wet.draw((15_000, -4000, 17_000, -1000))).status_code == 201

    # Границ вида нет: на странице с двумя видами проверить нечем.
    await wet.page(None, views=(1, 2))
    unknown = await wet.draw((4000, -3000, 6000, -1000))
    assert error(unknown) == (422, "VALIDATION_FAILED")
    await wet.page(None, views=(1,))
    assert (await wet.draw((4000, -3000, 6000, -1000))).status_code == 201


@pytest.mark.parametrize("by_hand", [True, False])
async def test_same_place_on_two_views_is_not_counted(wet: Wet, by_hand: bool) -> None:
    template_id = await wet.template()
    assert (await wet.decide(accept("r001", template_id))).status_code == 200
    (own,) = await wet.rows()
    other = manual(BATH_BOX) if by_hand else decision(BATH)
    for field, value in (
        ("project_id", own.project_id),
        ("revision_id", own.revision_id),
        ("page_index", own.page_index),
        ("view", 2),
    ):
        setattr(other, field, value)
    wet.session.add(other)
    await wet.session.commit()
    # Вида 2 в итоге преобразования нет: его решения ни на что не влияют.
    assert (await wet.read())["totals"]["accepted"]["rooms"] == 1

    await wet.page(None, views=(1, 2))
    sheet = await wet.read()
    row = next(item for item in sheet["rooms"] if item["id"] == "r001")
    assert row["conflict"] and row["overlaps_views"] == [2]
    assert "rooms_overlap" in codes(sheet) and sheet["totals"]["accepted"]["rooms"] == 0


@pytest.mark.parametrize(
    "change",
    [
        {"decision": "accepted", "owner": "mop", "upstand_length_mm": 1},
        {"area_mm2": 1},
        {"linked_x_norm": 0.5, "linked_y_norm": 0.5},
        {"outline": []},
        {"room_kind": "room"},
    ],
)
async def test_base_keeps_a_skipped_mark_without_quantities(
    wet: Wet, change: dict[str, Any]
) -> None:
    await wet.engine(block(marks_unplaced=[WC]))
    assert (await wet.decide({"room_id": "mark-001", **EXCLUDED})).status_code == 200
    (row,) = await wet.rows()
    assert row.area_mm2 is None
    with pytest.raises(IntegrityError):
        await wet.session.execute(
            update(CadWetRoomDecision).where(CadWetRoomDecision.id == row.id).values(**change)
        )
    await wet.session.rollback()


async def test_floor_plan_without_marks_keeps_decisions(
    wet: Wet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Движок не нашёл марок на плане этажа: лист не посчитан, решения не «потеряны»."""
    assert (await wet.decide(accept("r001"))).status_code == 200
    await wet.engine(block(status="not_floor"))
    monkeypatch.setattr(
        "app.services.cad_waterproofing_rooms.is_floor_plan", lambda _document: True
    )
    sheet = await wet.read()
    assert codes(sheet) == {"rooms_not_computed"} and sheet["incomplete"]
    assert sheet["lost_decisions"] == 0
    assert error(await wet.delete("decisions/lost")) == (422, "VALIDATION_FAILED")
    assert len(await wet.rows()) == 1
