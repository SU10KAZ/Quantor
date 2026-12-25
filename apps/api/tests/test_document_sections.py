"""Классификация документов по разделам и признак участия в расчёте по умолчанию."""

from __future__ import annotations

import pytest

from app.domain import DocumentKind
from app.services.document_sections import (
    default_include_in_calc,
    document_section,
    effective_include_in_calc,
)


@pytest.mark.parametrize(
    ("name", "kind", "expected_section", "expected_calc"),
    [
        ("МЛДГВ-КАМ0925-П-АР1.1_ver5.pdf", DocumentKind.PDF, "ar", True),
        ("Дом-РД-КР2.pdf", DocumentKind.PDF, "kr", True),
        ("Дом-РД-КЖ1.3.pdf", DocumentKind.PDF, "kr", True),
        ("Дом-РД-КМ.pdf", DocumentKind.PDF, "kr", True),
        ("Проект-П-ИОС1.pdf", DocumentKind.PDF, "ios1", True),
        ("Дом-РД-ЭОМ1.pdf", DocumentKind.PDF, "ios1", True),
        ("МЛДГВ-КАМ-0925-П-ИОС2.1_ver4.pdf", DocumentKind.PDF, "ios2", True),
        ("МЛД-ЖК-П-ИОС3.2_ver4.pdf", DocumentKind.PDF, "ios3", True),
        ("Дом-РД-К1.pdf", DocumentKind.PDF, "ios3", True),
        ("К1_1_этаж_ЭОМ_стадия_П.pdf", DocumentKind.PDF, "ios1", True),
        ("13АВ-РД-ЭО-К5.pdf", DocumentKind.PDF, "ios1", True),
        ("13АВ-РД-ЭМ-К1.pdf", DocumentKind.PDF, "ios1", True),
        ("1232-ИОС1.1.2-10.pdf", DocumentKind.PDF, "ios1", True),
        ("1232_ИОС4.1-07.pdf", DocumentKind.PDF, "ios4", True),
        ("1232-ИОС5.6-06.pdf", DocumentKind.PDF, "ios5", True),
        ("К1_1_этаж_стадия_П.pdf", DocumentKind.PDF, "other", False),
        ("Дом-РД-ОВиК.pdf", DocumentKind.PDF, "ios4", True),
        ("Проект-П-ИОС5.1.pdf", DocumentKind.PDF, "ios5", True),
        ("Проект-П-ИОС6.pdf", DocumentKind.PDF, "ios6", True),
        ("Дом-РД-ГС.pdf", DocumentKind.PDF, "ios7", True),
        ("Dom-P-AP1.1.pdf", DocumentKind.PDF, "ar", True),
        ("ВОР ИОС2.xlsx", DocumentKind.OTHER, "tables", True),
        ("ВОР1.pdf", DocumentKind.PDF, "tables", True),
        ("Ведомость объемов.pdf", DocumentKind.PDF, "tables", True),
        ("Модель.ifc", DocumentKind.IFC, "bim", True),
        ("Модель-АР.rvt", DocumentKind.OTHER, "bim", True),
        ("МЛДГВ-КАМ-0925-П-ПЗ_ver27.pdf", DocumentKind.PDF, "general", False),
        ("МЛДГВ-КАМ-0925-П-СП_ver10.pdf", DocumentKind.PDF, "general", False),
        ("МЛДГВ-КАМ0925-П-ИРД_ver2.pdf", DocumentKind.PDF, "general", False),
        ("100-25-ГК-ИГИ-2.1.pdf", DocumentKind.PDF, "surveys", False),
        ("ГСТ-22-26-ИГДИ.pdf", DocumentKind.PDF, "surveys", False),
        ("ГСТ-22-26-ИЭИ.pdf", DocumentKind.PDF, "surveys", False),
        ("ГСТ-22-26-ИГМИ.pdf", DocumentKind.PDF, "surveys", False),
        ("Дом-П-ПЗУ.pdf", DocumentKind.PDF, "pzu", False),
        ("Дом-П-ПОС.pdf", DocumentKind.PDF, "pos", False),
        ("Дом-П-ООС.pdf", DocumentKind.PDF, "oos", False),
        ("Дом-П-МПБ.pdf", DocumentKind.PDF, "pb", False),
        ("Дом-П-ОДИ.pdf", DocumentKind.PDF, "odi", False),
        ("Дом-П-ЭЭ.pdf", DocumentKind.PDF, "ee", False),
        ("Дом-П-СМ.pdf", DocumentKind.PDF, "sm", False),
        ("Письмо заказчика.pdf", DocumentKind.PDF, "other", False),
        ("МЛДГВ-КАМ0925-П-АР1.1_ver5.zip", DocumentKind.RECOGNIZED_PACKAGE, "packages", False),
        ("АР1.zip", DocumentKind.PDF, "packages", False),
    ],
)
def test_document_section_and_default_calc_scope(
    name: str, kind: DocumentKind, expected_section: str, expected_calc: bool
) -> None:
    assert document_section(name, kind) == expected_section
    assert default_include_in_calc(name, kind) is expected_calc


def test_word_boundaries_prevent_false_section_matches() -> None:
    assert document_section("Спецификация.pdf", DocumentKind.PDF) == "other"
    assert document_section("МЛДГВ-КАМ0925.pdf", DocumentKind.PDF) == "other"
    assert document_section("ПАРК.pdf", DocumentKind.PDF) == "other"
    assert default_include_in_calc("Спецификация.pdf", DocumentKind.PDF) is False


def test_effective_include_in_calc_respects_manual_override() -> None:
    assert effective_include_in_calc("Дом-П-АР1.pdf", DocumentKind.PDF, None) is True
    assert effective_include_in_calc("Дом-П-АР1.pdf", DocumentKind.PDF, False) is False
    assert effective_include_in_calc("Дом-П-ПЗ.pdf", DocumentKind.PDF, None) is False
    assert effective_include_in_calc("Дом-П-ПЗ.pdf", DocumentKind.PDF, True) is True
