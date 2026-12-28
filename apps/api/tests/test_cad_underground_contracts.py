"""Подземная гидроизоляция (ADR-0073): что можно прислать и какие строки получает сборка."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.contracts.cad_underground import CadUndergroundPartWrite, CadUndergroundSettingsWrite
from app.contracts.cad_underground_params import WallParams
from app.main import create_app
from app.services.cad_underground_rows import underground_rows
from tests.cad_underground_support import box, facade, ledger, marks, part, template, yard

SHEET = {"revision_id": str(uuid.UUID(int=1)), "page_index": 0}
LINE = [[0.1, 0.1], [0.5, 0.1]]
ROW = {"shape": "rect", "length_mm": 3000, "width_mm": 2000, "depth_mm": 500}
ROW |= {"angle_deg": 45, "count": 1}


def _write(params: dict[str, Any], **extra: Any) -> dict[str, Any]:
    drawn = {} if params["kind"] == "slope" else {"sheet": SHEET, "points": LINE}
    return {"seen_sha256": "a", "name": "Участок", "params": params} | drawn | extra


def test_part_that_is_not_ready_can_be_saved() -> None:
    # Размеров и отметок ещё нет: часть хранится, площади у неё не будет.
    for kind in ("step", "edge", "shelf", "yard_wall", "deck_step", "slope"):
        body = CadUndergroundPartWrite.model_validate(_write({"kind": kind}))
        assert body.decision is None and body.source_note == "" and not body.assumption
    CadUndergroundPartWrite.model_validate(_write({"kind": "wall", "location": "facade"}))


@pytest.mark.parametrize(
    "body",
    [
        _write({"kind": "неизвестный"}),
        _write({"kind": "edge", "height_mm": 0}),
        _write({"kind": "edge", "height_mm": float("nan")}),
        _write({"kind": "edge", "width_mm": 100}),
        _write({"kind": "edge", "area_m2": 5}),
        _write({"kind": "edge"}, area_m2=5),
        _write({"kind": "edge"}, seen_sha256=""),
        _write({"kind": "edge"}, name=" "),
        _write({"kind": "edge"}, sheet=None),
        _write({"kind": "edge"}, points=LINE[:1]),
        _write({"kind": "edge"}, points=[[0.1, 0.1], [1.1, 0.1]]),
        _write({"kind": "slab"}),
        _write({"kind": "slope"}, points=LINE),
        _write({"kind": "slope", "rows": [ROW | {"width_mm": None}]}),
        _write({"kind": "slope", "rows": [ROW | {"shape": "strip"}]}),
        _write({"kind": "slope", "rows": [ROW | {"angle_deg": 91}]}),
        _write({"kind": "slope", "rows": [ROW | {"angle_deg": 4.9}]}),
        _write({"kind": "slope", "rows": [ROW | {"count": 0}]}),
        # Нулевой символ и номер страницы больше целого базы раньше доходили до неё.
        _write({"kind": "slope", "rows": [ROW | {"name": "а\0б"}]}),
        _write({"kind": "edge"}, name="а\0б"),
        _write({"kind": "edge"}, source_note="а\0б"),
        _write({"kind": "edge"}, sheet=SHEET | {"page_index": 2**31}),
        _write({"kind": "deck_step", "height_start_mm": 0, "height_end_mm": 0}),
        _write({"kind": "wall"}),
        _write(facade() | {"top": marks((0, 0))}),
        _write({"kind": "wall", "location": "yard", "ground": marks((0, 0))}),
        _write(facade(((5, 1), (5, 2)))),
        _write(yard(doors=[{"width_mm": 900, "count": 0}])),
        _write(yard(doors=[{"width_mm": 900, "count": 2, "at_mm": 100}])),
    ],
)
def test_wrong_part_is_refused(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CadUndergroundPartWrite.model_validate(body)


def test_mark_may_lie_far_along_the_line() -> None:
    # Ломаная вдоль стен объекта бывает длиннее километра.
    CadUndergroundPartWrite.model_validate(_write(facade(((0, 1), (2500, 2)))))
    with pytest.raises(ValidationError):
        CadUndergroundPartWrite.model_validate(_write(facade(((10_001, 1),))))


def test_marks_are_kept_in_order() -> None:
    wall = WallParams.model_validate(facade(((20, 2), (0, 1))))
    assert [mark.at_mm for mark in wall.ground] == [0, 20_000]


def _joint(**extra: Any) -> dict[str, Any]:
    line = {"line": [[0.5, 0.1], [0.5, 0.9]]}
    second = SHEET | {"page_index": 1} | line
    return {"mode": "cut", "first": SHEET | line, "second": second, "keep": [0.1, 0.1]} | extra


def test_joints_are_whole() -> None:
    def write(*joints: dict[str, Any]) -> None:
        CadUndergroundSettingsWrite.model_validate({"seen_sha256": "a", "joints": list(joints)})

    write(_joint())
    write(_joint(mode="overlay", keep=None))
    write({"mode": "separate", "first": SHEET, "second": SHEET | {"page_index": 1}})
    for bad in (
        [_joint(keep=None)],
        [_joint(mode="overlay")],
        [_joint(mode="separate", keep=None)],
        [_joint(first=SHEET)],
        [_joint(first=SHEET | {"line": [[0.5, 0.1], [0.5, 0.1]]})],
        [_joint(second=_joint()["first"])],
        # Одна пара листов - один стык, в каком бы порядке их ни назвали.
        [_joint(), _joint(first=_joint()["second"], second=_joint()["first"])],
    ):
        with pytest.raises(ValidationError):
            write(*bad)
    with pytest.raises(ValidationError):
        CadUndergroundSettingsWrite.model_validate({"seen_sha256": "a", "raise_mm": 1501})


def test_routes_are_in_openapi_and_prices_are_not() -> None:
    schema = create_app().openapi()
    base = "/api/v1/projects/{project_id}/cad/underground"
    found = {path: sorted(item) for path, item in schema["paths"].items() if path.startswith(base)}
    assert found == {
        base: ["get"],
        f"{base}/settings": ["put"],
        f"{base}/parts": ["post"],
        f"{base}/parts/decisions": ["put"],
        f"{base}/parts/{{part_id}}": ["delete", "put"],
    }
    fields = {
        name
        for title, item in schema["components"]["schemas"].items()
        if title.startswith("CadUnderground")
        for name in item.get("properties", {})
    }
    assert "area_m2" in fields
    assert not [name for name in fields if {"price", "cost", "currency"} & set(name.split("_"))]


# --------------------------------------------------------------------------- строки сборки


def test_rows_group_accepted_parts_by_kind_and_composition() -> None:
    edge = {"kind": "edge", "height_mm": 1000}
    other = uuid.uuid4()
    doors = [{"width_mm": 1000, "count": 2}]
    templates = [template(), template(id=other, name="Копия")]
    sheet = ledger(
        part(yard(doors=doors), [(50, 10), (60, 10)]),
        part({"kind": "slab"}, box(10, 10, 40, 30)),
        part(edge, [(10, 10), (20, 10)]),
        # Другой состав с теми же слоями - та же строка.
        part(edge, [(10, 20), (20, 20)], template_id=other),
        part(edge, [(10, 30), (20, 30)], assumption=True),
        part(edge, [(10, 40), (20, 40)], template_id=None),
        part(edge, [(10, 50), (20, 50)], decision=None),
        part(edge, [(10, 60), (20, 60)], decision="excluded"),
        templates=templates,
    )
    rows = underground_rows(sheet, templates)
    assert [(row.kind, row.basis) for row in rows] == [
        ("slab", "requirement"),
        ("edge", "assumption"),
        ("edge", "requirement"),
        ("yard_wall", "requirement"),
    ]
    # Два слоя площадь не удваивают.
    assert [row.area_m2 for row in rows] == [pytest.approx(area) for area in (600, 10, 20, 12.4)]
    assert rows[0].title == (
        "Подземная часть, низ плиты (требование ПД): Гидроизоляция, мембрана тестовая, 2 слоя, 8 мм"
    )
    assert "заведение над землёй: 2,4 м²" in rows[3].note
    assert "у дверей: 0,6 м²" in rows[3].note
    assert len({row.group_key for row in rows}) == 4
    assert all(row.group_key.split("|")[:2] == ["underground", row.kind] for row in rows)
    assert len(rows[2].part_ids) == 2 and len(rows[2].sheets) == 1
    assert all(row.incomplete for row in rows)


def test_nothing_accepted_makes_no_rows() -> None:
    sheet = ledger(part({"kind": "slab"}, box(10, 10, 40, 30), decision=None))
    assert underground_rows(sheet, [template()]) == []


def test_assumed_sum_of_the_ledger_equals_the_rows() -> None:
    """Допущение - и у части, и в основании её состава: ведомость и сборка считают одинаково."""
    edge = {"kind": "edge", "height_mm": 1000}
    guess = template(id=uuid.uuid4(), name="Допущение", basis="assumption")
    sheet = ledger(
        part(edge, [(10, 10), (20, 10)]),
        part(edge, [(10, 20), (30, 20)], assumption=True),
        part(edge, [(10, 30), (40, 30)], template_id=guess.id),
        part(edge, [(10, 40), (50, 40)], template_id=guess.id, assumption=True),
        templates=[template(), guess],
    )
    assert [item.assumed for item in sheet.parts] == [False, True, True, True]
    rows = underground_rows(sheet, [template(), guess])
    assumed = [row.area_m2 for row in rows if row.basis == "assumption"]
    totals = sheet.totals
    assert totals.assumption is not None and totals.accepted is not None
    assert totals.assumption.area_m2 == pytest.approx(sum(assumed)) == pytest.approx(90)
    assert totals.accepted.area_m2 == pytest.approx(sum(row.area_m2 for row in rows))


def test_part_whose_template_is_unknown_is_without_a_template() -> None:
    # Строки такую часть не берут: итог «без состава» обязан её назвать.
    sheet = ledger(part({"kind": "slab"}, box(10, 10, 40, 30), template_id=uuid.uuid4()))
    assert underground_rows(sheet, [template()]) == []
    assert sheet.totals.no_template is not None and sheet.totals.no_template.parts == 1


def test_slopes_remind_that_overlaps_are_kept() -> None:
    sheet = ledger(part({"kind": "slope", "rows": [ROW | {"angle_deg": 90}]}))
    (warning,) = [item for item in sheet.warnings if item.code == "slope_overlaps_kept"]
    assert warning.value_m2 == pytest.approx(5)
    (row,) = underground_rows(sheet, [template()])
    assert "не вычтены" in row.note
