"""Совпавшие подтверждения отметки объединяются, расхождения остаются конфликтом."""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.contracts.cad_monolith import (
    MAX_REQUEST_PAGES,
    MonolithSectionFile,
    MonolithSectionProof,
)

SCRIPT_PATH = Path(__file__).resolve().parents[3] / "tools" / "cad_engine" / "monolith_levels.py"
MARKS = ("А/3", "Б/3", "В/3")
ANCHORS = {3: [4700], 5: [11800]}
PAIRS = [
    ((10, 160, 50, 170), (10, 190, 50, 200)),
    ((120, 160, 160, 170), (120, 190, 160, 200)),
]
PLAN_PAGE = 99


def _load_module() -> ModuleType:
    name = "quantor_test_monolith_levels"
    spec = importlib.util.spec_from_file_location(name, SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass со строковыми аннотациями ищет свой модуль в sys.modules.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


levels = _load_module()


@dataclass(frozen=True)
class _Line:
    text: str
    bounds: tuple[float, float, float, float]
    z_mm: int | None = None


@dataclass(frozen=True)
class _Page:
    lines: list[_Line]
    rect: SimpleNamespace = field(
        default_factory=lambda: SimpleNamespace(width=300.0, height=300.0)
    )

    def get_text(self, _kind: str) -> str:
        return "\n".join(line.text for line in self.lines)


def _section(*tops: int, marks: tuple[str, ...] = MARKS) -> _Page:
    """Разрез корпуса 3: отметки снизу вверх, по подписи с каждой стороны."""
    lines = [
        _Line("Разрез 5-5", (100, 0, 200, 10)),
        _Line("Корпус 3", (115, 15, 185, 25)),
    ]
    lines += [
        _Line(mark, (x, 250, x + 20, 260)) for mark, x in zip(marks, (10, 140, 270), strict=True)
    ]
    for i, z in enumerate(tops):
        y = 190 - 40 * i
        lines.append(_Line(str(z), (45, y, 85, y + 10), z))
        lines.append(_Line(str(z), (215, y, 255, y + 10), z))
    return _Page(lines)


def _check(
    pages: list[_Page],
    anchors: dict[int, list[int]] | None = None,
    extra_marks: tuple[str, ...] = (),
) -> tuple[dict[int, dict[str, Any]], dict[str, dict[str, Any]]]:
    candidate = levels.SectionCandidate("3", frozenset(MARKS), 4, 8200, PAIRS)
    sections: dict[str, dict[str, Any]] = {}
    proofs = levels.check_sections(
        pages,
        set(),
        {"3": ANCHORS if anchors is None else anchors},
        {PLAN_PAGE: candidate},
        lambda page: page.lines,
        {"3": {*MARKS, *extra_marks}},
        sections,
    )
    return proofs, sections


def test_single_section_keeps_previous_structure() -> None:
    proofs, sections = _check([_section(4700, 8200, 11800)])
    assert proofs[PLAN_PAGE] == {
        "page": 1,
        "grid": "3",
        "anchor_floors": (3, 5),
        "labels_pt": ((45, 150, 85, 160), (215, 150, 255, 160)),
        "pairs_pt": PAIRS,
    }
    assert sections["3"].keys() == {"page", "labels"}


def test_matching_sections_become_one_proof_with_all_pages() -> None:
    proofs, sections = _check([_section(4700, 8200, 11800), _section(4700, 8200, 11800)])
    proof, section = proofs[PLAN_PAGE], sections["3"]
    assert proof["page"] == section["page"] == 1
    assert proof["confirmed_pages"] == section["confirmed_pages"] == [1, 2]
    # Контракты сохраняют страницы всех согласных разрезов.
    read_proof = MonolithSectionProof.model_validate(proof)
    read_section = MonolithSectionFile.model_validate(section)
    assert read_proof.anchor_floors == (3, 5)
    assert set(read_section.labels) == {4700, 8200, 11800}
    for read in (read_proof, read_section):
        dumped = read.model_dump()
        assert dumped["confirmed_pages"] == [1, 2]
        assert type(read).model_validate(dumped) == read
        assert type(read).model_validate_json(read.model_dump_json()) == read


CONTRACTS = pytest.mark.parametrize("contract", [MonolithSectionProof, MonolithSectionFile])


def _payload(contract: type[BaseModel]) -> dict[str, Any]:
    """Свидетельство единственного разреза: прежний состав полей, без `confirmed_pages`."""
    proofs, sections = _check([_section(4700, 8200, 11800)])
    return proofs[PLAN_PAGE] if contract is MonolithSectionProof else sections["3"]


@CONTRACTS
def test_contract_without_confirmed_pages_keeps_previous_dump(contract: type[BaseModel]) -> None:
    payload = _payload(contract)
    assert "confirmed_pages" not in payload
    read = contract.model_validate(payload)
    assert read.model_dump().keys() == payload.keys()
    assert "confirmed_pages" not in read.model_dump_json()
    # Явно пустой список равнозначен отсутствию поля.
    empty = contract.model_validate({**payload, "confirmed_pages": []})
    assert empty.model_dump() == read.model_dump()


@CONTRACTS
def test_contract_sorts_confirmed_pages(contract: type[BaseModel]) -> None:
    read = contract.model_validate({**_payload(contract), "confirmed_pages": [7, 1, 3]})
    assert read.model_dump()["confirmed_pages"] == [1, 3, 7]


@CONTRACTS
@pytest.mark.parametrize(
    "pages",
    [[0], [-1], [True], [1, 1], "1", ["1"], [1.0], None, list(range(1, MAX_REQUEST_PAGES + 2))],
    ids=["zero", "negative", "bool", "repeat", "str", "str_item", "float", "none", "too_many"],
)
def test_contract_rejects_bad_confirmed_pages(contract: type[BaseModel], pages: object) -> None:
    with pytest.raises(ValidationError) as caught:
        contract.model_validate({**_payload(contract), "confirmed_pages": pages})
    assert {error["loc"] for error in caught.value.errors()} == {("confirmed_pages",)}


def test_different_section_levels_stay_a_conflict() -> None:
    first = _section(4700, 8200, 11800)
    assert _check([first, _section(4700, 8300, 11800)]) == ({}, {})
    # Третий согласный разрез не перевешивает расхождение.
    assert _check([first, _section(4700, 8300, 11800), first]) == ({}, {})


def test_different_level_of_a_neighbour_floor_stays_a_conflict() -> None:
    pages = [_section(4700, 8200, 11500, 15000), _section(4700, 8200, 11000, 15000)]
    anchors = {3: [4700], 6: [15000]}
    assert PLAN_PAGE in _check(pages[:1], anchors)[0]
    assert _check(pages, anchors) == ({}, {})


def test_extra_level_outside_the_interval_only_blocks_the_shown_section() -> None:
    pages = [_section(4700, 8200, 11800), _section(4700, 8200, 11800, 15000)]
    proofs, sections = _check(pages)
    assert proofs[PLAN_PAGE]["confirmed_pages"] == [1, 2]
    assert sections == {}


def test_shown_section_uses_the_page_of_the_proof() -> None:
    # Первый разрез подписан маркой, которой нет на плане кандидата.
    pages = [
        _section(4700, 8200, 11800, marks=("А/3", "Б/3", "Г/3")),
        _section(4700, 8200, 11800),
    ]
    proofs, sections = _check(pages, extra_marks=("Г/3",))
    assert proofs[PLAN_PAGE]["page"] == sections["3"]["page"] == 2
    assert "confirmed_pages" not in proofs[PLAN_PAGE]
    assert sections["3"]["confirmed_pages"] == [1, 2]


def test_matching_plans_of_one_floor_are_one_anchor() -> None:
    anchors = {3: [4700, 4700], 5: [11800]}
    proofs, _ = _check([_section(4700, 8200, 11800)], anchors)
    assert proofs[PLAN_PAGE]["anchor_floors"] == (3, 5)
    assert anchors == {3: [4700, 4700], 5: [11800]}


@pytest.mark.parametrize(
    "anchors",
    [{3: [4700, 4800], 5: [11800]}, {3: [], 5: [11800]}, {5: [11800]}, {}],
)
def test_conflicting_or_missing_anchor_gives_no_proof(anchors: dict[int, list[int]]) -> None:
    assert _check([_section(4700, 8200, 11800)], anchors)[0] == {}


def test_empty_input_is_safe() -> None:
    assert _check([]) == ({}, {})
    assert _check([_Page([])]) == ({}, {})
    assert levels.check_sections([_section(4700)], set(), {}, {}, lambda page: page.lines) == {}
