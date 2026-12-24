"""Отбор листов в объёмы: один раздел на этаж, документ вне расчёта не складывается."""

from __future__ import annotations

import dataclasses

import pytest

from app.services.cad_building3d import SheetRef
from app.services.calc_sheets import select_calc_sheets
from app.services.document_sections import SectionId
from tests.test_cad_building3d import sheet


def ref(
    section: SectionId, label: str, *, override: bool | None = None, kind: str | None = "floor_plan"
) -> SheetRef:
    return dataclasses.replace(
        sheet(), section=section, label=label, include_override=override, passport_kind=kind
    )


def test_engineering_and_kr_plans_do_not_add_to_ar_floors() -> None:
    sheets = [ref("ios2", "ВК1"), ref("ar", "АР1"), ref("kr", "КР1"), ref("ar", "АР2")]
    selection = select_calc_sheets(sheets)
    assert [s.label for s in selection.sheets] == ["АР1", "АР2"]
    assert [(e.reason, e.message) for e in selection.excluded] == [
        (
            "other_section",
            "ВК1: раздел ИОС2 (водоснабжение), конструкции этажей считаются по разделу АР",
        ),
        ("other_section", "КР1: раздел КР, конструкции этажей считаются по разделу АР"),
    ]


def test_document_removed_from_calculation_is_excluded_and_does_not_lead() -> None:
    sheets = [ref("ar", "АР1", override=False), ref("kr", "КР1")]
    selection = select_calc_sheets(sheets)
    assert [s.label for s in selection.sheets] == ["КР1"]
    assert [(e.reason, e.message) for e in selection.excluded] == [
        ("not_in_calc", "АР1: документ убран из расчёта")
    ]


def test_returning_an_engineering_document_does_not_double_the_floor() -> None:
    """«В расчёт» пишет явное `True`: разделу ВК это не даёт права на второй счёт этажа."""
    selection = select_calc_sheets([ref("ar", "АР1"), ref("ios2", "ВК1", override=True)])
    assert [s.label for s in selection.sheets] == ["АР1"]


@pytest.mark.parametrize(("override", "expected"), [(None, ["АР1"]), (True, ["АР1", "План"])])
def test_unrecognised_document_counts_only_by_human_choice(
    override: bool | None, expected: list[str]
) -> None:
    selection = select_calc_sheets([ref("ar", "АР1"), ref("other", "План", override=override)])
    assert [s.label for s in selection.sheets] == expected


def test_section_without_plans_does_not_lead() -> None:
    selection = select_calc_sheets([ref("ar", "Разрез", kind="section"), ref("kr", "КР1")])
    assert [s.label for s in selection.sheets] == ["КР1"]


def test_only_unrecognised_documents_are_counted() -> None:
    assert len(select_calc_sheets([ref("other", "План")]).sheets) == 1
    assert select_calc_sheets([]).sheets == []


def test_section_without_ready_constructions_does_not_empty_the_volumes() -> None:
    """АР ещё считается или упал, КР посчитан: складывается КР, а не пустой раздел АР."""
    waiting = dataclasses.replace(ref("ar", "АР1"), walls_key=None)
    selection = select_calc_sheets([waiting, ref("kr", "КР1")])
    assert [s.label for s in selection.sheets] == ["КР1"]
    assert [s.label for s in select_calc_sheets([waiting]).sheets] == ["АР1"]
