"""Маршруты гидроизоляции (ADR-0072): составы, решения, ручной контур."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.auth.dev import DEV_USER_ID
from app.main import create_app
from app.models import (
    DocQuestionAnswer,
)
from app.services import cad_finishes, cad_partitions
from tests.cad_waterproofing_api_support import EXCLUDED, Wet, accept, codes, error, wet
from tests.cad_waterproofing_support import (
    BATH,
    KITCHEN,
    LAUNDRY,
    MEMBRANE,
    STRANGE,
    ZONE,
    block,
    room,
)
from tests.conftest import clean_settings
from tests.test_cad_constructions_api import (
    _url,
    walls_tools,
)

__all__ = ["walls_tools", "wet"]


def test_routes_are_in_openapi() -> None:
    paths = create_app(clean_settings()).openapi()["paths"]
    base = "/api/v1/projects/{project_id}/cad"
    view = f"{base}/{{job_id}}/views/{{page_index}}/{{view}}/wet-rooms"
    assert set(paths[f"{base}/waterproofing-templates"]) == {"get", "post"}
    assert set(paths[f"{base}/waterproofing-templates/{{template_id}}"]) == {"patch", "delete"}
    assert set(paths[view]) == {"get"}
    assert set(paths[f"{view}/decisions"]) == {"put"}
    assert set(paths[f"{view}/decisions/lost"]) == {"delete"}
    assert set(paths[f"{view}/manual"]) == {"post"}
    assert set(paths[f"{view}/{{room_id}}"]) == {"delete"}


async def test_templates_over_the_api(wet: Wet) -> None:
    template_id = await wet.template(thickness_mm=4)
    item = f"{wet.templates}/{template_id}"
    taken = await wet.api.post(wet.templates, json=MEMBRANE)
    assert error(taken) == (409, "CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN")
    other = await wet.template(name="Состав 2")
    renamed = await wet.api.patch(f"{wet.templates}/{other}", json={"name": "Состав 1"})
    assert error(renamed) == (409, "CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN")

    patched = await wet.api.patch(item, json={"thickness_mm": None, "coats": 3})
    assert patched.status_code == 200, patched.text
    assert (patched.json()["thickness_mm"], patched.json()["coats"]) == (None, 3)
    assert patched.json()["upstand_mm"] == 100
    # Связь полей проверяется на составе целиком.
    refused = await wet.api.patch(item, json={"owners": []})
    assert error(refused) == (422, "VALIDATION_FAILED")
    assert "владельцев" in refused.json()["detail"]["message"]

    listed = (await wet.api.get(wet.templates)).json()
    assert [(row["name"], row["owners"]) for row in listed] == [
        ("Состав 1", ["apartment"]),
        ("Состав 2", ["apartment"]),
    ]


async def test_decisions_survive_a_new_run_and_outdate(wet: Wet) -> None:
    template_id = await wet.template()
    first = await wet.read()
    assert first["totals"]["unreviewed"]["rooms"] == 3 and first["incomplete"]

    saved = await wet.decide(accept("r001", template_id), {"room_id": "r002", **EXCLUDED})
    assert saved.status_code == 200, saved.text
    accepted = saved.json()["totals"]["accepted"]
    assert accepted["rooms"] == 1 and accepted["total_m2"] == pytest.approx(6.92)
    # Повторная запись заменяет решение, а не создаёт конфликт.
    assert (await wet.decide(accept("r001", template_id))).status_code == 200
    assert len(await wet.rows()) == 2

    # Новый прогон: id другие, контур чуть сдвинут - решения находят помещения по точке.
    moved = room("r777", (1010, -4000, 3010, -1000), "С/У")
    await wet.engine(block(moved, LAUNDRY | {"id": "r778"}))
    after = await wet.read()
    assert {row["id"]: row["decision"] for row in after["rooms"]} == {
        "r777": "accepted",
        "r778": "excluded",
    }
    assert not after["incomplete"]

    # Помещение выросло: прежнее решение не действует.
    await wet.engine(block(room("r1", (1000, -4500, 3000, -1000), "С/У")))
    grown = await wet.read()
    assert grown["rooms"][0]["decision"] is None
    assert grown["rooms"][0]["previous"]["template_id"] == template_id
    assert {"decision_outdated", "decision_lost"} <= codes(grown)
    assert grown["totals"]["accepted"]["total_m2"] == 0
    assert (await wet.decide(accept("r1", template_id))).status_code == 200

    # Состав удалён: помещение принято, но величины у него нет.
    assert (await wet.api.delete(f"{wet.templates}/{template_id}")).status_code == 204
    bare = await wet.read()
    assert bare["totals"]["no_template"]["rooms"] == 1 and "no_template" in codes(bare)

    cleared = await wet.delete("r1")
    assert cleared.status_code == 200 and cleared.json()["rooms"][0]["decision"] is None
    lost = await wet.delete("decisions/lost")
    assert lost.status_code == 200 and lost.json()["lost_decisions"] == 0
    assert await wet.rows() == []


async def test_doubtful_rooms_are_accepted_one_by_one(wet: Wet) -> None:
    template_id = await wet.template()
    batch = await wet.decide(accept("r001", template_id), accept("r009", template_id))
    assert error(batch) == (422, "VALIDATION_FAILED")
    assert "по одному" in batch.json()["detail"]["message"]
    # Пачка записывается целиком или никак.
    assert await wet.rows() == []
    assert (await wet.decide(accept("r009", template_id))).status_code == 200
    # Исключить сомнительное можно и в пачке.
    mixed = await wet.decide(accept("r001", template_id), {"room_id": "r009", **EXCLUDED})
    assert mixed.status_code == 200, mixed.text


async def test_refused_decisions_write_nothing(wet: Wet) -> None:
    template_id = await wet.template()
    await wet.engine(block(BATH, LAUNDRY, STRANGE | {"section_title": ""}))
    good = accept("r001", template_id)
    cases: list[tuple[dict[str, Any], tuple[int, str]]] = [
        (accept("нет"), (404, "NOT_FOUND")),
        (accept("r002", str(uuid.uuid4())), (404, "NOT_FOUND")),
        # Состав назначен санузлам, а не постирочным: основание было бы чужим.
        (accept("r002", template_id), (422, "VALIDATION_FAILED")),
        (accept("r006"), (422, "VALIDATION_FAILED")),  # вид не определён
        (accept("r006", room_class="bathroom"), (422, "VALIDATION_FAILED")),  # чьё - неизвестно
    ]
    for bad, expected in cases:
        response = await wet.decide(good, bad)
        assert error(response) == expected, bad
    assert await wet.rows() == []

    named = accept("r006", template_id, room_class="bathroom", owner="apartment")
    assert (await wet.decide(named)).status_code == 200
    # Поля нет в запросе - названные человеком вид и владелец остаются.
    again = (await wet.decide(accept("r006", template_id))).json()
    row = next(item for item in again["rooms"] if item["id"] == "r006")
    assert (row["auto_class"], row["room_class"], row["owner"]) == (
        "unknown",
        "bathroom",
        "apartment",
    )


async def test_kitchen_and_its_zone_over_the_api(wet: Wet) -> None:
    template_id = await wet.template(room_classes=["kitchen"], basis="owner")
    await wet.engine(block(KITCHEN, ZONE))
    both = await wet.decide(
        accept("r003", template_id, room_class="kitchen"), accept("r004", template_id)
    )
    assert both.status_code == 200, both.text
    assert "rooms_overlap" in codes(both.json())
    assert both.json()["totals"]["accepted"]["total_m2"] == 0
    fixed = (await wet.delete("r003")).json()
    assert fixed["totals"]["owner"]["floor_m2"] == 4 and not fixed["incomplete"]


async def test_manual_room(wet: Wet) -> None:
    template_id = await wet.template()
    await wet.engine(block())
    drawn = await wet.draw((1000, -4000, 3000, -1000), template_id=template_id)
    assert drawn.status_code == 201, drawn.text
    (row,) = drawn.json()["rooms"]
    assert row["kind"] == "manual" and row["area_m2"] == pytest.approx(6.0, rel=1e-4)
    assert row["upstand_length_m"] == pytest.approx(8.0, rel=1e-4)
    assert drawn.json()["totals"]["requirement"]["total_m2"] == pytest.approx(6.8, rel=1e-4)

    # Вид и состав ручного помещения меняются тем же решением; исключить его нельзя.
    laundry = await wet.template(name="Состав 2", room_classes=["laundry"], basis="assumption")
    changed = await wet.decide(accept(row["id"], laundry, room_class="laundry"))
    assert changed.status_code == 200, changed.text
    assert changed.json()["totals"]["assumption"]["rooms"] == 1
    refused = await wet.decide({"room_id": row["id"], **EXCLUDED})
    assert error(refused) == (422, "VALIDATION_FAILED")

    crossed = await wet.draw((0, 0, 1, 1), contour=[[0.1, 0.1], [0.2, 0.2], [0.2, 0.1], [0.1, 0.2]])
    assert error(crossed) == (422, "GEOMETRY_INVALID")
    # Контур переживает прогон и удаляется, даже если блока помещений больше нет.
    await wet.engine(None)
    kept = await wet.read()
    assert kept["status"] is None and kept["totals"]["accepted"]["rooms"] == 1
    assert kept["totals"]["unreviewed"] is None
    removed = await wet.delete(row["id"])
    assert removed.status_code == 200 and removed.json()["totals"]["accepted"] is None
    assert error(await wet.delete(row["id"])) == (404, "NOT_FOUND")


async def test_without_a_frame_nothing_is_written(
    wet: Wet, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = (await wet.draw((5000, -9000, 6000, -8000))).json()
    manual = next(row["id"] for row in drawn["rooms"] if row["kind"] == "manual")

    async def no_frame(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(cad_finishes, "_sheet_frame", no_frame)
    for response in (
        await wet.decide(accept("r001")),
        await wet.draw((1000, -4000, 3000, -1000)),
        await wet.delete("r001"),
        await wet.delete("decisions/lost"),
    ):
        assert error(response) == (409, "CAD_CALIBRATION_REQUIRED")
    sheet = await wet.read()
    assert sheet["totals"]["accepted"] is None and "frame_missing" in codes(sheet)
    # Удалить свой контур можно и без кадра.
    assert (await wet.delete(manual)).status_code == 200


async def test_lost_decisions_are_kept_while_the_block_is_missing(wet: Wet) -> None:
    assert (await wet.decide(accept("r001"))).status_code == 200
    for rooms in (None, block(status="missing"), "мусор"):
        await wet.engine(rooms)
        sheet = await wet.read()
        assert sheet["totals"]["accepted"] is None and sheet["lost_decisions"] == 0
        assert error(await wet.delete("decisions/lost")) == (422, "VALIDATION_FAILED")
        assert len(await wet.rows()) == 1
    # Битый блок не мешает читать конструкции листа.
    constructions = await wet.api.get(_url(wet.project_id, wet.job_id, "constructions"))
    assert constructions.status_code == 200


async def test_write_by_an_old_fingerprint_is_refused(wet: Wet) -> None:
    old = await wet.sha()
    await wet.engine(block(BATH))
    seen = {"walls_sha256": old}
    contour = [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]]
    drawn = {"contour": contour, "room_class": "bathroom", "owner": "mop", **seen}
    for response in (
        await wet.api.put(f"{wet.url}/decisions", json={"decisions": [accept("r001")], **seen}),
        await wet.api.post(f"{wet.url}/manual", json=drawn),
        # Помещения уже нет: всё равно «обновился», а не «не найдено».
        await wet.api.delete(f"{wet.url}/r002", params=seen),
        await wet.api.delete(f"{wet.url}/decisions/lost", params=seen),
    ):
        assert error(response) == (409, "CAD_WET_OUTDATED")
    assert await wet.rows() == []
    assert (await wet.api.delete(f"{wet.url}/r001")).status_code == 422


async def test_apartments_without_finishing_stay_in_the_total(wet: Wet) -> None:
    """Ответ «квартиры без отделки» отключает отделку, а не гидроизоляцию."""
    template_id = await wet.template()
    before = (await wet.decide(accept("r001", template_id))).json()
    wet.session.add(
        DocQuestionAnswer(
            project_id=uuid.UUID(wet.project_id),
            question_code="apartment_finishing",
            source="manual",
            value={
                "kind": "enum",
                "display": "без отделки",
                "numbers": [],
                "code": "without_finish",
            },
            catalog_version="test",
            confirmed_by=DEV_USER_ID,
        )
    )
    await wet.session.commit()
    project_id = uuid.UUID(wet.project_id)
    assert await cad_partitions.apartment_without_finish(wet.session, project_id=project_id)
    assert await wet.read() == before
