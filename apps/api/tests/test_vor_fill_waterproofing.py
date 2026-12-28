"""Мокрые помещения в «Объёмах», сверке с ВОР и выгрузке (ADR-0072): сборка проекта и подсказки."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from io import BytesIO
from typing import Any, get_args

import pytest
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import cad_vor_collect
from app.api.v1.cad_vor_fill import _object_kind
from app.cad_worker.ai_vor_map import package_object
from app.contracts.cad_waterproofing import (
    CadWaterproofingTemplateRead,
    CadWetSheetRead,
    WetWarningCode,
)
from app.contracts.vor_fill import VorObjectRead
from app.models import CadVorItem
from app.services import cad_building3d, project_volumes, vor_fill, vor_suggest_rules
from app.services import vor_fill_waterproofing as wet_service
from app.services.cad_sheet_state import SheetState
from app.services.cad_vor_import import normalize_text
from tests.cad_waterproofing_api_support import Wet, accept, wet  # noqa: F401
from tests.cad_waterproofing_support import (
    BATH,
    LAUNDRY,
    SHOP,
    block,
    decision,
    expl,
    manual,
    room,
    sheet_of,
    skip_expl,
    template,
)
from tests.test_cad_volumes import compute_volumes, volumes_stale
from tests.test_cad_vor_api import _upload, walls_tools  # noqa: F401
from tests.test_cad_vor_import import workbook_bytes

REQUIRED = template(name="ПД")
ASSUMED = template(name="Допущение", basis="assumption", room_classes=["laundry"])
OWNER = template(name="Владелец", basis="owner", room_classes=["kitchen"], upstand_mm=200)
TEMPLATES = [REQUIRED, ASSUMED, OWNER]


def source(label: str = "План 1", floors: int = 1) -> vor_fill.SheetSource:
    return vor_fill.SheetSource(label, uuid.uuid4(), 0, 1, None, floors, revision_id=uuid.uuid4())


def on(sheet: CadWetSheetRead, label: str = "План 1", floors: int = 1) -> wet_service.WetObjects:
    return wet_service.WetObjects(source(label, floors), sheet)


def bath_sheet(state: CadWaterproofingTemplateRead = REQUIRED, **extra: Any) -> CadWetSheetRead:
    return sheet_of(block(BATH | extra), [decision(BATH, template_id=state.id)], [state])


def value(obj: VorObjectRead) -> float:
    (one,) = obj.quantities
    assert one.unit == "m2"
    return one.value


# ------------------------------------------------------------------ объекты


def test_bases_are_separate_rows_with_coats_in_the_title_only() -> None:
    zone = room("r004", (7000, -3000, 9000, -1000), "Кухонная зона", kind="kitchen_zone")
    sheet = sheet_of(
        block(BATH, LAUNDRY, zone),
        [
            decision(BATH, template_id=REQUIRED.id),
            decision(LAUNDRY, template_id=ASSUMED.id),
            decision(zone, template_id=OWNER.id),
        ],
        TEMPLATES,
    )
    objects = wet_service.build_wet_objects([on(sheet)], TEMPLATES)
    # Санузел 6 + 9,2 x 0,1; постирочная 4 + 7,2 x 0,1; зона 4 + 7,2 x 0,2. Слоёв два - не x2.
    assert {obj.title: value(obj) for obj in objects} == {
        "Мокрые помещения (требование ПД): Гидроизоляция пола, мембрана тестовая, 2 слоя": 6.92,
        "Мокрые помещения (допущение): Гидроизоляция пола, мембрана тестовая, 2 слоя": 4.72,
        "Мокрые помещения (решение владельца): Гидроизоляция пола, мембрана тестовая, 2 слоя": 5.44,
    }
    assert len({obj.group_key for obj in objects}) == 3
    assert all(vor_fill.is_fill_key(obj.group_key) for obj in objects)
    assert {obj.kind for obj in objects} == {"waterproofing"}
    assert not any(obj.incomplete for obj in objects)
    assert {obj.note for obj in objects} == {
        "требование ПД: 6,92 м², помещений: 1, в т. ч. завод 100 мм: 0,92 м²",
        "допущение: 4,72 м², помещений: 1, в т. ч. завод 100 мм: 0,72 м²",
        "решение владельца: 5,44 м², помещений: 1, в т. ч. завод 200 мм: 1,44 м²",
    }


def test_key_depends_on_composition_and_basis_but_not_on_upstand_or_name() -> None:
    key = wet_service.wet_key(REQUIRED)
    same = REQUIRED.model_copy(update={"name": "Другой", "upstand_mm": 188.0})
    assert wet_service.wet_key(same) == key
    changes: list[dict[str, Any]] = [
        {"work": "Другая"},
        {"material": "другой"},
        {"coats": 3},
        {"thickness_mm": 4.0},
        {"basis": "owner"},
    ]
    keys = {wet_service.wet_key(REQUIRED.model_copy(update=change)) for change in changes}
    assert len(keys | {key}) == 6
    titles = [
        wet_service.wet_title(REQUIRED.model_copy(update={"coats": n, "thickness_mm": 4.0}))
        for n in (1, 5)
    ]
    assert [title.split(", ", 2)[2] for title in titles] == ["1 слой, 4 мм", "5 слоёв, 4 мм"]


def test_typical_sheet_is_multiplied_only_in_the_project() -> None:
    sheet = bath_sheet()
    assert sheet.totals.accepted is not None and sheet.totals.accepted.total_m2 == 6.92
    first, second = on(sheet, "План 3, 5, 7", 3), on(bath_sheet(), "План 9")
    (obj,) = wet_service.build_wet_objects([first, second], [REQUIRED])
    assert value(obj) == pytest.approx(6.92 * 4)
    assert "помещений: 4" in (obj.note or "") and "3,68 м²" in (obj.note or "")
    assert [item.label for item in obj.sources] == ["План 3, 5, 7", "План 9"]


def test_only_counted_rooms_enter_and_the_rest_only_marks_incomplete() -> None:
    extra = room("r010", (22000, -4000, 24000, -1000), "С/У")
    good = on(bath_sheet())
    troubles: dict[WetWarningCode, CadWetSheetRead] = {
        "unreviewed": sheet_of(block(extra), [], [REQUIRED]),
        "no_template": sheet_of(block(extra), [decision(extra)], [REQUIRED]),
        "class_unknown": sheet_of(block(extra | {"name": "Хамам"}), [], [REQUIRED]),
        "rooms_not_computed": sheet_of(None),
        "marks_unplaced": sheet_of(
            block(marks_unplaced=[{"name": "С/У", "mark_mm": [0, 0], "reason": "open"}])
        ),
        "expl_unplaced": sheet_of(block(expl_unplaced=[expl("т-0", "С/У")])),
        "engine_skipped": sheet_of(block(status="partial", steps_skipped=3)),
    }
    for code, sheet in troubles.items():
        (obj,) = wet_service.build_wet_objects([good, on(sheet, "План 2")], [REQUIRED])
        assert (value(obj), obj.incomplete) == (6.92, True), code
        (text,) = wet_service.wet_warnings([good, on(sheet, "План 2")])
        assert wet_service.WARNING_TEXTS[code] in text and "План 2" in text
        # Величина непринятого в проект не выходит.
        assert "м²" not in text
    # Спорное и исключённое видны на листе; неполноты они не дают и в проект не идут.
    aside = sheet_of(block(SHOP, extra), [decision(extra, "excluded")], [REQUIRED])
    (obj,) = wet_service.build_wet_objects([good, on(aside, "План 2")], [REQUIRED])
    assert (value(obj), obj.incomplete) == (6.92, False)


def test_every_warning_code_has_a_text() -> None:
    assert set(wet_service.WARNING_TEXTS) == set(get_args(WetWarningCode))


def test_overview_skips_rooms_whose_walls_are_counted_on_parts() -> None:
    away = room("r011", (22000, -4000, 24000, -1000), "С/У", wall_ids=["a", "b", "c"])
    half = room("r012", (26000, -4000, 28000, -1000), "С/У", wall_ids=["a", "x"])
    drawn = manual((30000, -4000, 32000, -1000), template_id=REQUIRED.id)
    sheet = sheet_of(
        block(BATH, away, half),
        [
            decision(BATH, template_id=REQUIRED.id),
            decision(away, template_id=REQUIRED.id),
            decision(half, template_id=REQUIRED.id),
            drawn,
        ],
        [REQUIRED],
    )
    whole = wet_service.WetObjects(source(), sheet)
    left = wet_service.WetObjects.on_overview(source(), sheet, frozenset({"a", "b"}))
    assert len(whole.counted) == 4
    # Ровно половина - ещё не «большая часть»; у ручного контура стен нет, он складывается.
    assert left.covered == {"r011"} and len(left.counted) == 3
    before, after = (
        value(wet_service.build_wet_objects([item], [REQUIRED])[0]) for item in (whole, left)
    )
    assert before - after == pytest.approx(6.92)
    texts = wet_service.wet_warnings([left])
    assert any("не сложены" in text and "(1)" in text for text in texts)
    assert any("сложены - проверьте" in text and "(3)" in text for text in texts)


def test_unreviewed_room_of_a_part_does_not_make_the_overview_incomplete() -> None:
    away = room("r011", (22000, -4000, 24000, -1000), "С/У", wall_ids=["a", "b"])
    sheet = sheet_of(block(BATH, away), [decision(BATH, template_id=REQUIRED.id)], [REQUIRED])
    assert sheet.incomplete
    left = wet_service.WetObjects.on_overview(source(), sheet, frozenset({"a", "b"}))
    assert not left.incomplete
    other = wet_service.WetObjects.on_overview(source(), sheet, frozenset({"z"}))
    assert other.incomplete


def test_projects_without_waterproofing_stay_silent() -> None:
    old = [on(sheet_of(None)), on(sheet_of(block(status="not_floor")))]
    assert wet_service.in_project(old, []) == []
    assert wet_service.in_project(old, [template(scope="underground")]) == []
    assert wet_service.in_project(old, [REQUIRED]) == old
    # Помещения движок нашёл, но гидроизоляцией никто не занимался - проект не предупреждаем.
    found = [on(sheet_of(block(BATH)))]
    assert wet_service.in_project(found, []) == []
    decided = [*found, on(bath_sheet())]
    assert wet_service.in_project(decided, []) == decided
    lost = expl("т-0", "С/У")
    skipped = [on(sheet_of(block(expl_unplaced=[lost]), [skip_expl(lost)]))]
    assert wet_service.in_project(skipped, []) == skipped
    assert wet_service.wet_unavailable([], []) == []
    assert wet_service.wet_warnings([]) == []


def test_absent_rows_have_a_reason() -> None:
    def reason(*sheets: CadWetSheetRead) -> str:
        (row,) = wet_service.wet_unavailable([], [on(sheet) for sheet in sheets])
        assert row.kind == "waterproofing"
        return row.reason

    assert "не приняты" in reason(sheet_of(block(BATH)))
    assert "не приняты" in reason(sheet_of(block(expl_unplaced=[expl("т-0", "С/У")])))
    assert "не на всех листах" in reason(sheet_of(block()), sheet_of(None))
    assert reason(sheet_of(block())) == "мокрых помещений на листах нет"
    ready = wet_service.build_wet_objects([on(bath_sheet())], [REQUIRED])
    assert wet_service.wet_unavailable(ready, [on(bath_sheet())]) == []


def test_volumes_group_has_no_common_sum() -> None:
    laundry = sheet_of(block(LAUNDRY), [decision(LAUNDRY, template_id=ASSUMED.id)], TEMPLATES)
    objects = wet_service.build_wet_objects([on(bath_sheet()), on(laundry)], TEMPLATES)

    def group(items: list[VorObjectRead]) -> Any:
        read = project_volumes.build_volumes(
            computed_at=datetime.now(UTC),
            objects=items,
            sheets=[],
            unavailable=[],
            warnings=[],
            skipped_sheets=[],
        )
        return next(row for row in read.groups if row.kind == "waterproofing")

    ready = group(objects)
    assert ready.quantities == [] and ready.unavailable is None and not ready.incomplete
    assert sorted(q.value for obj in ready.objects for q in obj.quantities) == [4.72, 6.92]
    assert all(obj.note for obj in ready.objects)
    part = group([objects[0].model_copy(update={"incomplete": True})])
    assert part.incomplete and "не проверена" in part.incomplete_reason
    # Не посчитано - причина, а не ноль.
    empty = group([])
    assert empty.quantities == [] and "не посчитаны" in empty.unavailable


def test_split_follows_the_sheet_and_floors_carry_the_area() -> None:
    accepted = on(bath_sheet())
    levels = ((2, "2 этаж"), (3, "3 этаж"))
    typical = wet_service.WetObjects(
        replace(source("План 2-3", 2), page_index=1, levels=levels), bath_sheet()
    )
    sheets = [accepted, typical]
    parts = project_volumes.contributions([], [], [], wet=sheets, wet_templates=TEMPLATES)
    states: dict[tuple[uuid.UUID, int], SheetState] = {
        (accepted.source.revision_id, 0): "done",
        (typical.source.revision_id, 1): "review",
    }
    (obj,) = project_volumes.with_object_split(
        wet_service.build_wet_objects(sheets, TEMPLATES), parts, states
    )
    assert obj.split is not None
    assert [q.value for q in obj.split.accepted] == [6.92]
    assert [q.value for q in obj.split.review] == [13.84]
    assert [[q.value for q in floor.quantities] for floor in obj.sources[1].floors] == [
        [6.92],
        [6.92],
    ]
    assert vor_fill.awaiting(obj)


def test_ai_map_knows_the_kind() -> None:
    (obj,) = wet_service.build_wet_objects([on(bath_sheet())], [REQUIRED])
    packed = package_object(obj)
    assert packed["kind"] == "гидроизоляция" and packed["units"] == ["м²"]
    assert _object_kind(obj.group_key) == "waterproofing"


# ------------------------------------------------------------------ подсказки


@pytest.mark.parametrize(
    ("key", "name", "expected"),
    [
        ("roof", "Кровельный ковёр в 2 слоя", 2),
        ("roof", "Ковролин", 0),
        ("roof", "Гидроизоляция сан. узлов", -4),
        ("wet", "Гидроизоляция санузлов", 2),
        ("wet", "Гидроизоляция пола (санитарный узел)", 2),
        ("wet", "Гидроизоляция в с/у", 2),
        ("wet", "Гидроизоляция душевых", 2),
        ("wet", "Гидроизоляция воздушного зазора", 0),
        ("wet", "Гидроизоляция приямка", -4),
        ("wet", "Гидроизоляция помещений подземной части", -2),
        ("underground", "Гидроизоляция фундаментной плиты", 2),
        ("underground", "Гидроизоляция под плитку", 0),
        ("underground", "Гидроизоляция кровли", -4),
    ],
)
def test_own_and_foreign_words(key: str, name: str, expected: int) -> None:
    rule = vor_suggest_rules.rule_for(f"{key}|0123456789")
    assert rule is not None and rule.adjustment(normalize_text(name)) == expected


def test_rule_is_chosen_by_the_first_part_of_the_key() -> None:
    assert vor_suggest_rules.rule_for("door||900x2100") is None
    assert vor_suggest_rules.rule_for("wet") is None


async def test_three_waterproofing_rows_give_three_first_suggestions(
    wet: Wet,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    names = ("Гидроизоляция кровли", "Гидроизоляция санузлов", "Гидроизоляция фундамента")
    rows: list[list[object]] = [
        ["Ведомость"],
        ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во"],
        *([n, name, "м2", 100] for n, name in enumerate(names, 1)),
    ]
    data = workbook_bytes({"Расчет": rows})
    document = (await _upload(wet.api, wet.project_id, data=data)).json()
    for key, own in zip(
        ("roof|0123456789", "wet|0123456789", "underground|slab|0123456789"), names, strict=True
    ):
        found = await vor_fill.suggest(db_session, document_id=uuid.UUID(document["id"]), key=key)
        assert found[0].item.name == own, key
        # Чужие строки ниже, но не пропали.
        assert {row.item.name for row in found} == set(names), key
        assert found[0].score > found[1].score, key


# ------------------------------------------------------------------ сборка проекта


def _wet_rows(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [obj for obj in body["objects"] if obj["kind"] == "waterproofing"]


async def _fill(wet: Wet) -> dict[str, Any]:  # noqa: F811
    response = await wet.api.get(f"/api/v1/projects/{wet.project_id}/vor/fill")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_fill_links_and_export_take_accepted_rooms(wet: Wet) -> None:  # noqa: F811
    before = await _fill(wet)
    assert _wet_rows(before) == []
    # Гидроизоляцией в проекте ещё не занимались - о ней молчим; задан состав - называем причину.
    assert "waterproofing" not in {row["kind"] for row in before["unavailable"]}
    assert not any("Мокрые помещения" in text for text in before["warnings"])
    state = await wet.template()
    started = await _fill(wet)
    assert "waterproofing" in {row["kind"] for row in started["unavailable"]}
    assert (await wet.decide(accept("r001", state))).status_code == 200

    body = await _fill(wet)
    (row,) = _wet_rows(body)
    assert row["quantities"] == [{"unit": "m2", "value": 6.92}]
    # Постирочная и сомнительный санузел не проверены.
    assert row["incomplete"] is True
    assert any("не проверены" in text for text in body["warnings"])
    assert [o for o in body["objects"] if o["kind"] != "waterproofing"] == before["objects"]

    rows: list[list[object]] = [
        ["Ведомость"],
        ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во"],
        [1, "Гидроизоляция санузлов", "м2", 50],
    ]
    data = workbook_bytes({"Расчет": rows})
    document = (await _upload(wet.api, wet.project_id, data=data)).json()
    # ВОР загружен - количества Quantor прежние.
    assert _wet_rows(await _fill(wet)) == [row]
    vor = f"/api/v1/projects/{wet.project_id}/cad/vor"
    exported = await wet.api.post(f"/api/v1/projects/{wet.project_id}/vor/fill/export")
    file = await wet.api.get(exported.json()["download_url"])
    sheet = load_workbook(BytesIO(file.content))["Расчет"]
    (extra,) = [line for line in sheet.iter_rows(values_only=True) if line[1] == row["title"]]
    # Помещение принято, а лист - нет: площадь на проверке и в колонку количества не идёт.
    assert extra[2] == "м2" and extra[4] is None
    assert "ещё 6,92 м² на проверке" in str(extra[6])
    assert str(extra[6]).startswith("неполно") and row["note"] in str(extra[6])

    suggested = await wet.api.get(f"{vor}/suggest", params={"group_key": row["group_key"]})
    (hint,) = suggested.json()
    assert hint["item"]["document_id"] == document["id"]
    linked = await wet.api.put(
        f"{vor}/links/{row['group_key']}", json={"vor_item_ids": [hint["item"]["id"]]}
    )
    assert linked.status_code == 200, linked.text
    (item,) = (await _fill(wet))["items"]
    assert (item["status"], item["quantor_quantity"]) == ("differs", 6.92)
    assert item["incomplete"] is True and item["note"] == row["note"]
    stored = await wet.session.get(CadVorItem, uuid.UUID(hint["item"]["id"]))
    assert stored is not None and float(stored.quantity or 0) == 50.0


async def test_floors_repeats_and_overviews(
    wet: Wet,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    walls = room("r001", (1000, -4000, 3000, -1000), "С/У", wall_ids=["aaaaaaaaaaaa"])
    await wet.engine(block(walls))
    state = await wet.template()
    assert (await wet.decide(accept("r001", state))).status_code == 200
    (row,) = _wet_rows(await _fill(wet))
    assert row["quantities"][0]["value"] == 6.92 and row["incomplete"] is False

    with monkeypatch.context() as patch:
        patch.setattr(cad_vor_collect, "_title_floors", lambda _document: [3, 5, 7])
        (typical,) = _wet_rows(await _fill(wet))
    assert typical["quantities"][0]["value"] == pytest.approx(20.76)
    assert "×3" in typical["sources"][0]["note"]
    totals = (await wet.read())["totals"]
    assert totals["accepted"]["total_m2"] == pytest.approx(6.92)

    source_read = row["sources"][0]
    view = (uuid.UUID(source_read["revision_id"]), 0, 1)

    def repeats(value: cad_vor_collect._Repeats) -> Callable[..., Any]:
        async def found(*_args: object) -> cad_vor_collect._Repeats:
            return value

        return found

    for skipped in (
        cad_vor_collect._Repeats({view: "дубль плана."}, {}, {}, []),
        cad_vor_collect._Repeats({}, {view: "всё на частях."}, {}, []),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(cad_vor_collect, "_repeated_plans", repeats(skipped))
            body = await _fill(wet)
        assert _wet_rows(body) == []
        assert any("Принятые мокрые помещения" in text for text in body["skipped_sheets"])

    reduced = cad_vor_collect._Repeats({}, {}, {view: (frozenset({"aaaaaaaaaaaa"}), {})}, [])
    with monkeypatch.context() as patch:
        patch.setattr(cad_vor_collect, "_repeated_plans", repeats(reduced))
        body = await _fill(wet)
    assert _wet_rows(body) == []
    assert any("не сложены" in text for text in body["warnings"])

    # Лист без плана этажа помещения в объёмы не даёт, но и не молчит.
    with monkeypatch.context() as patch:
        patch.setattr(cad_building3d, "plan_problem", lambda _doc, _kind: "не план этажа")
        body = await _fill(wet)
    assert _wet_rows(body) == []
    assert any("Принятые мокрые помещения" in text for text in body["skipped_sheets"])


async def test_decision_and_template_make_volumes_stale(wet: Wet) -> None:  # noqa: F811
    project_id = uuid.UUID(wet.project_id)

    async def stale_after(moment: datetime) -> bool:
        await wet.session.commit()
        return await project_volumes.changed_after(wet.session, project_id, moment)

    async def now() -> datetime:
        await wet.session.commit()
        return await project_volumes.current_moment(wet.session)

    moment = await now()
    assert not await stale_after(moment)
    state = await wet.template()
    assert await stale_after(moment)
    moment = await now()
    assert not await stale_after(moment)
    assert (await wet.decide(accept("r001", state))).status_code == 200
    assert await stale_after(moment)


async def test_removed_decision_makes_volumes_stale(wet: Wet) -> None:  # noqa: F811
    assert (await wet.decide(accept("r001", await wet.template()))).status_code == 200
    url = await compute_volumes(wet.api, wet.session, wet.storage, wet.settings, wet.project_id)
    assert await volumes_stale(wet.api, wet.session, url) == (False, False)
    assert (await wet.delete("r001")).status_code == 200
    assert await volumes_stale(wet.api, wet.session, url) == (True, False)
