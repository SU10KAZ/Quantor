"""Гидроизоляция (ADR-0072): блок `rooms` walls.json, контракты записи и геометрия помещений."""

from __future__ import annotations

import json
import uuid

import pytest
from pydantic import ValidationError

from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_waterproofing import (
    CadWaterproofingTemplatePatch,
    CadWaterproofingTemplateWrite,
    CadWetManualRoomWrite,
    CadWetRoomDecisionsWrite,
    WallsRoom,
)
from app.errors import DomainError, ErrorCode
from app.services import cad_waterproofing_geometry as geometry
from app.services import cad_waterproofing_rooms as rooms_service
from tests.cad_waterproofing_support import (
    BATH,
    FRAME,
    MEMBRANE,
    block,
    codes,
    manual,
    rect,
    sheet_of,
)
from tests.test_cad_roof import _document

# ------------------------------------------------------------------ блок walls.json


def test_block_in_the_form_of_the_contract() -> None:
    """Все поля закреплённого контракта, с дробными числами."""
    raw = json.loads(
        """{"version": 1, "status": "partial", "message": "", "marks_total": 2,
        "items": [{"id": "r001", "mark": "1-1/1", "name": "С/У", "section_title": "",
          "expl_area_m2": 5.17, "status": "check", "reasons": ["area_mismatch", "новый_код"],
          "kind": "room", "zone_label_m2": null, "mark_mm": [1000.5, -1000.25],
          "shell": [[0.5, 0.5], [2000.25, 0], [2000, -2000]], "holes": [[[1, 1], [2, 1], [2, 2]]],
          "area_mm2": 1999.75, "perimeter_mm": 6828.4, "holes_perimeter_mm": 3.4,
          "openings": [{"opening_id": null, "kind": "gap", "width_mm": 700.5,
                        "line": [[0, 0], [700.5, 0]]}],
          "open_edges": [{"line": [[0, 0], [0, 1]], "length_mm": 100.1}], "wall_ids": ["w1"]}],
        "marks_unplaced": [{"mark": "1-1/2", "name": "С/У", "section_title": "",
          "expl_area_m2": null, "mark_mm": [0, 0], "reason": "not_closed"}]}"""
    )
    rooms = WallsDocument.model_validate(_document(rooms=raw)).rooms
    assert rooms is not None and rooms.status == "partial" and rooms.message == ""
    (item,) = rooms.items
    assert (item.area_mm2, item.openings[0].kind, item.reasons[1]) == (1999.75, "gap", "новый_код")
    # Проём без признаков двери тоже вычитается.
    assert geometry.upstand_length_mm(item) == pytest.approx(6828.4 + 3.4 - 700.5 - 100.1)


def test_old_walls_json_has_no_rooms() -> None:
    assert WallsDocument.model_validate(_document()).rooms is None


def test_skipped_steps_are_optional() -> None:
    for extra, expected in (({}, None), ({"steps_skipped": None}, None), ({"steps_skipped": 4}, 4)):
        rooms = WallsDocument.model_validate(_document(rooms=block(BATH, **extra))).rooms
        assert rooms is not None and rooms.status == "ok" and rooms.steps_skipped == expected


def test_skipped_steps_of_v138_are_read_from_the_message() -> None:
    message = (
        "помещений 3, проверить 1; марок без замкнутого контура: 0; линий на чертеже больше, чем "
        "блок обрабатывает: пропущено шагов 12, часть помещений может быть не построена"
    )

    def skipped(**extra: object) -> int | None:
        raw = _document(rooms=block(BATH, status="partial", **extra))
        rooms = WallsDocument.model_validate(raw).rooms
        assert rooms is not None and rooms.status == "partial"
        return rooms.steps_skipped

    assert skipped(message=message) == 12
    # Ключ есть - фраза не читается.
    assert skipped(message=message, steps_skipped=None) is None
    assert skipped(message=message, steps_skipped=0) == 0
    assert skipped(message="пропущено шагов много") is None
    assert skipped(message="строка 5: пропущено шагов 7") is None


@pytest.mark.parametrize(
    "broken",
    [
        "не объект",
        {"version": 2, "status": "ok"},
        {"version": 1, "status": "новый"},
        block({"id": "r001"}),
        block(BATH | {"shell": [[0, 0]]}),
        block(BATH | {"area_mm2": float("nan")}),
        block(BATH, BATH),
        block(BATH, steps_skipped=-1),
    ],
)
def test_broken_block_does_not_break_the_document(broken: object) -> None:
    rooms = WallsDocument.model_validate(_document(rooms=broken)).rooms
    assert rooms is not None and rooms.status == "missing" and rooms.items == []
    assert "не читается" in rooms.message


# ------------------------------------------------------------------ контракты записи


def test_template_contracts() -> None:
    CadWaterproofingTemplateWrite.model_validate(MEMBRANE | {"upstand_mm": 0})
    for bad in (
        {"name": " "},
        {"material": ""},
        {"coats": 0},
        {"coats": 6},
        {"upstand_mm": 1500.1},
        {"upstand_mm": None},
        {"thickness_mm": 0},
        {"basis": "другое"},
        {"room_classes": []},
        {"room_classes": ["other"]},
        {"owners": []},
        {"лишнее": 1},
        {"scope": "underground"},  # у подземной части классов и владельцев нет
    ):
        with pytest.raises(ValidationError):
            CadWaterproofingTemplateWrite.model_validate(MEMBRANE | bad)
    # Значений по умолчанию нет: каждое вводит человек.
    for field in MEMBRANE:
        with pytest.raises(ValidationError):
            CadWaterproofingTemplateWrite.model_validate(
                {key: value for key, value in MEMBRANE.items() if key != field}
            )
    with pytest.raises(ValidationError):
        CadWaterproofingTemplatePatch.model_validate({"coats": None})
    assert CadWaterproofingTemplatePatch.model_validate({"thickness_mm": None}).model_fields_set


def test_decision_contracts() -> None:
    one = {"room_id": "r1", "decision": "accepted"}
    for bad in (
        [],
        [one, one],
        [one | {"room_id": f"r{index}"} for index in range(201)],
        [{"room_id": "r1", "decision": "excluded", "template_id": str(uuid.uuid4())}],
        [one | {"room_class": "other"}],
    ):
        with pytest.raises(ValidationError):
            CadWetRoomDecisionsWrite.model_validate({"walls_sha256": "a", "decisions": bad})
    room_body = {
        "walls_sha256": "a",
        "contour": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]],
        "room_class": "bathroom",
        "owner": "mop",
    }
    CadWetManualRoomWrite.model_validate(room_body | {"edges": [{"index": 2, "kind": "door"}]})
    for extra in (
        {"contour": [[0.1, 0.1], [0.2, 0.1]]},
        {"contour": [[0.1, 0.1], [0.2, 0.1], [1.2, 0.2]]},
        {"edges": [{"index": 3, "kind": "door"}]},
        {"edges": [{"index": 0, "kind": "door"}, {"index": 0, "kind": "open"}]},
        {"room_class": "unknown"},
    ):
        with pytest.raises(ValidationError):
            CadWetManualRoomWrite.model_validate(room_body | extra)


# ------------------------------------------------------------------ геометрия


def test_upstand_goes_along_walls_and_holes_without_doors_and_open_edges() -> None:
    item = BATH | {
        "holes_perimeter_mm": 1200.0,
        "open_edges": [{"line": [[1000, -1000], [3000, -1000]], "length_mm": 2000.0}],
    }
    assert geometry.upstand_length_mm(WallsRoom.model_validate(item)) == pytest.approx(8400.0)


def test_openings_longer_than_the_perimeter_are_not_clamped() -> None:
    wide = BATH | {"openings": [BATH["openings"][0] | {"width_mm": 10_500.0}]}
    assert geometry.upstand_length_mm(WallsRoom.model_validate(wide)) is None
    exact = BATH | {"openings": [BATH["openings"][0] | {"width_mm": 10_000.5}]}
    assert geometry.upstand_length_mm(WallsRoom.model_validate(exact)) == 0.0
    sheet = sheet_of(block(wide))
    assert codes(sheet)["upstand_undefined"] == ["r001"]
    assert sheet.rooms[0].upstand_length_m is None


def test_manual_contour_is_measured_in_mm_of_the_frame() -> None:
    row = manual(
        (1000, -4000, 3000, -1000), [{"index": 0, "kind": "door"}, {"index": 1, "kind": "open"}]
    )
    found = rooms_service.manual_room(row, FRAME)
    assert found.area_mm2 == pytest.approx(6_000_000.0)
    assert found.perimeter_mm == pytest.approx(10_000.0)
    assert found.upstand_length_mm == pytest.approx(5000.0)
    assert [item.width_mm for item in found.openings] == [pytest.approx(2000.0)]
    assert [item.length_mm for item in found.open_edges] == [pytest.approx(3000.0)]


def test_self_crossing_contour_is_refused() -> None:
    with pytest.raises(DomainError) as caught:
        geometry.check_contour([[0.1, 0.1], [0.2, 0.2], [0.2, 0.1], [0.1, 0.2]])
    assert caught.value.code is ErrorCode.GEOMETRY_INVALID


@pytest.mark.parametrize(
    ("second", "expected"),
    [
        ([rect(5, 5, 15, 15)], 25.0),
        ([rect(2, 2, 4, 4)], 4.0),
        ([rect(10, 0, 20, 10)], 0.0),
        ([rect(20, 20, 30, 30)], 0.0),
        # Кольцо вокруг первого контура: габариты совпадают, общего места нет.
        ([rect(-5, -5, 15, 15), rect(-1, -1, 11, 11)], 0.0),
    ],
)
def test_overlap(second: list[list[list[float]]], expected: float) -> None:
    first = [[(x, y) for x, y in rect(0, 0, 10, 10)]]
    others = [[(x, y) for x, y in ring] for ring in second]
    assert geometry.overlap_mm2(first, others) == pytest.approx(expected, abs=0.05)
    assert geometry.overlap_mm2(others, first) == pytest.approx(expected, abs=0.05)
