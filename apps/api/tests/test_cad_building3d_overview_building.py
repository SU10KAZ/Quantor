"""Общий план этажа и его части в ответе «Здания»: снят целиком, остатком, решение человека."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.services import cad_building3d_overviews as overviews
from tests.test_cad_building3d_overviews import (
    LEFT,
    LEFT_SLAB,
    LEFT_TITLE,
    OVERVIEW_TITLE,
    RIGHT,
    RIGHT_SLAB,
    RIGHT_TITLE,
    _building,
    raw_plan,
)

WHOLE = raw_plan({**LEFT, **RIGHT}, [LEFT_SLAB, RIGHT_SLAB], prefix="o")
LEFT_RAW = raw_plan(LEFT, [LEFT_SLAB])
RIGHT_RAW = raw_plan(RIGHT, [RIGHT_SLAB])


async def test_covered_overview_is_a_service_sheet(monkeypatch: pytest.MonkeyPatch) -> None:
    plans = [(OVERVIEW_TITLE, WHOLE, {}), (LEFT_TITLE, LEFT_RAW, {}), (RIGHT_TITLE, RIGHT_RAW, {})]
    body = await _building(monkeypatch, plans)
    assert [(s.reason, s.page_index) for s in body.service_sheets] == [("covered_by_parts", 11)]
    assert "АР3 · лист 12; АР3 · лист 13" in body.service_sheets[0].message
    assert len(body.floors) == 2 and body.reduced_sheets == []
    # Контексту объекта нужны привязки всех листов: общий план там остаётся.
    assert len((await _building(monkeypatch, plans, all_sections=True)).floors) == 3


async def test_overview_with_an_unbuilt_part_is_counted_by_its_remainder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = await _building(
        monkeypatch,
        [(OVERVIEW_TITLE, WHOLE, {}), (LEFT_TITLE, None, {}), (RIGHT_TITLE, RIGHT_RAW, {})],
    )
    (reduced,) = body.reduced_sheets
    assert reduced.page_index == 11 and {"or1", "or2", "or3", "or4"} <= set(reduced.excluded_ids)
    (warning,) = [w for w in body.warnings if w.code == overviews.CODE_REDUCED]
    assert warning.message == reduced.message
    assert "Планы частей без конструкций: АР3 · лист 12" in reduced.message
    assert "двойной счёт" not in reduced.message


async def test_part_calculated_without_constructions_is_unbuilt_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Расчёт части прошёл, но стен не нашёл: её участок остаётся на общем плане, лист назван."""
    empty = {**raw_plan(LEFT, []), "constructions": [], "openings": []}
    body = await _building(
        monkeypatch,
        [(OVERVIEW_TITLE, WHOLE, {}), (LEFT_TITLE, empty, {}), (RIGHT_TITLE, RIGHT_RAW, {})],
    )
    (reduced,) = body.reduced_sheets
    assert not {"ol1", "ol2", "ol3", "ol4"} & set(reduced.excluded_ids)
    assert "or1" in reduced.excluded_ids
    assert "Планы частей без конструкций: АР3 · лист 12" in reduced.message


async def test_human_decision_is_stronger_than_the_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    # Документ без раздела, включённый человеком, складывается всегда: не убрано, но помечено.
    forced: dict[str, Any] = {"section": "other", "include_override": True}
    body = await _building(
        monkeypatch,
        [
            (OVERVIEW_TITLE, WHOLE, forced),
            (LEFT_TITLE, LEFT_RAW, forced),
            (RIGHT_TITLE, RIGHT_RAW, forced),
        ],
    )
    assert body.reduced_sheets == [] and "covered_by_parts" not in {
        s.reason for s in body.service_sheets
    }
    assert overviews.CODE_FORCED in {w.code for w in body.warnings}
    # Убранный из расчёта документ не складывается и общий план другого документа не вытесняет.
    removed = {"include_override": False, "document_id": uuid.uuid4()}
    body = await _building(
        monkeypatch, [(OVERVIEW_TITLE, WHOLE, {}), (LEFT_TITLE, LEFT_RAW, removed)]
    )
    assert [s.reason for s in body.service_sheets] == ["not_in_calc"]
    assert len(body.floors) == 1 and body.reduced_sheets == []


async def test_returned_ar_document_does_not_double_the_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """«Убрать» и снова «В расчёт» пишет `True`: у опознанного раздела это не второй счёт этажа."""
    returned: dict[str, Any] = {"include_override": True}
    body = await _building(
        monkeypatch,
        [
            (OVERVIEW_TITLE, WHOLE, returned),
            (LEFT_TITLE, LEFT_RAW, returned),
            (RIGHT_TITLE, RIGHT_RAW, returned),
        ],
    )
    assert [s.reason for s in body.service_sheets] == ["covered_by_parts"]
