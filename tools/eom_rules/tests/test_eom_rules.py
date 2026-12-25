"""Тесты на синтетических нормах: настоящих текстов и данных здесь нет."""

from __future__ import annotations

import copy
import json
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eom_rules import eom_rules as rules

TEXT = (
    "4.4 Прибор **следует** устанавливать на высоте не менее 2,3 м от «пола» — по всей длине.\n"
    "Рекомендуется ставить два прибора.\n| Ёмкость | 1 200 мм |\n"
)
QUOTE = 'следует устанавливать на высоте не менее 2,3 м от "пола" - по всей длине'

Json = dict[str, object]


def make_parameter(**changes: object) -> Json:
    base: Json = {
        "name": "height_min",
        "value": 2300,
        "unit": "мм",
        "measured_to": "низ корпуса",
        "as_written": "2,3 м",
    }
    return base | changes


def make_edition(**changes: object) -> Json:
    base: Json = {
        "document": "СП 0.1",
        "clause": "4.4",
        "text_file": "norm.txt",
        "valid_from": "2020-01-01",
        "valid_to": "2025-12-31",
        "quote": QUOTE,
        "parameters": [make_parameter()],
    }
    return base | changes


def make_card(**changes: object) -> Json:
    base: Json = {
        "no": 1,
        "id": "ss.test.height",
        "title": "Высота прибора",
        "system": "СОУЭ",
        "block": "Оповещение",
        "modality": "обязательно",
        "requirement": "Прибор | выше 2,3 м",
        "conditions": {
            "building": None,
            "height_above_m": None,
            "height_up_to_m": 75,
            "room": None,
            "note": "",
        },
        "editions": [make_edition()],
        "exceptions": [],
        "generator": {"params": ["speaker_z_mm"], "finding": "расходится", "gap": "ниже"},
        "status": "черновик",
        "approved_by": None,
        "approved_at": None,
        "open_question": "что измерять?",
        "proposal": "мерить по низу",
    }
    return base | changes


def make_basis(**changes: object) -> Json:
    base: Json = {
        "param": "speaker_z_mm",
        "basis": "норма",
        "card_ids": ["ss.test.height"],
        "finding": "расходится",
        "comment": "a | b",
    }
    return base | changes


def make_document() -> Json:
    return {
        "designation": "СП 0.1",
        "title": "Синтетический свод",
        "kind": "СП",
        "status": "действует",
        "editions": [{"name": "0", "valid_from": "2020-01-01", "valid_to": None, "act": None}],
        "replaces": [],
        "replaced_by": [],
        "source_url": None,
        "evidence": "выдумано для теста",
        "checked": "2026-01-01",
        "texts": [{"edition": "0", "file": "norm.txt"}],
        "note": "",
    }


def write(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def quotes_path(root: Path, name: str = "test") -> Path:
    return root.parent / "norms" / "citaty" / f"{name}.json"


def write_cards(root: Path, name: str, cards: list[Json]) -> None:
    """Дословное из make_edition и make_parameter — в папку норм, остальное — в карточки."""
    bare = copy.deepcopy(cards)
    quotes: dict[str, list[Json]] = {}
    for card in bare:
        editions = card["editions"]
        assert isinstance(editions, list)
        for edition in editions:
            written = {p["name"]: p.pop("as_written") for p in edition["parameters"]}
            quotes.setdefault(str(card["id"]), []).append(
                {key: edition[key] for key in ("document", "clause", "valid_from")}
                | {"quote": edition.pop("quote"), "as_written": written}
            )
    write(root / "docs" / "eom-ss" / "rules" / f"{name}.json", {"scope": "тест", "cards": bare})
    write(quotes_path(root, name), {"cards": quotes})


def build(root: Path, cards: list[Json] | None = None, params: list[Json] | None = None) -> None:
    docs = root / "docs" / "eom-ss"
    write(docs / "documents.json", {"checked": "2026-01-01", "documents": [make_document()]})
    write_cards(root, "test", [make_card()] if cards is None else cards)
    write(
        docs / "rules" / "test-params.json",
        {"generator": "cad_eom", "params": [make_basis()] if params is None else params},
    )


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "norms").mkdir()
    (tmp_path / "norms" / "norm.txt").write_text(TEXT, encoding="utf-8")
    write(
        tmp_path / "generator.json",
        {"speaker_z_mm": {"source": "assumed"}, "lane_mm": {"source": "algorithm"}},
    )
    monkeypatch.setenv("EOM_NORMS", str(tmp_path / "norms"))
    monkeypatch.setenv("EOM_GENERATOR_PARAMS", str(tmp_path / "generator.json"))
    repo = tmp_path / "repo"
    build(repo)
    return repo


def errors(root: Path) -> str:
    return "\n".join(rules.check(root).errors)


def test_valid_library_passes(root: Path) -> None:
    report = rules.check(root)
    assert report.errors == []
    assert report.warnings == []
    assert (report.quotes_checked, report.quotes_total) == (1, 1)
    assert rules.main(["check", "--strict"], root) == 0


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"modality": "желательно"}, "недопустимое значение"),
        ({"id": "SS test"}, "допустимы только символы"),
        ({"editions": []}, "хотя бы одна редакция"),
        ({"editions": [make_edition(valid_from="01.01.2020")]}, "не дата"),
        ({"editions": [make_edition(valid_from="2020-02-30")]}, "не дата"),
        ({"editions": [make_edition(valid_from="2026-01-01")]}, "позже valid_to"),
    ],
)
def test_form_errors(root: Path, changes: Json, expected: str) -> None:
    build(root, [make_card(**changes)], [])
    assert expected in errors(root)


def test_missing_field(root: Path) -> None:
    card = make_card()
    del card["requirement"]
    build(root, [card])
    assert "«requirement» отсутствует" in errors(root)
    assert rules.main(["check"], root) == 1


def test_duplicate_id_across_files(root: Path) -> None:
    write_cards(root, "other", [make_card()])
    assert "id карточки повторяется" in errors(root)


def test_periods_overlap(root: Path) -> None:
    later = make_edition(valid_from="2025-12-31", valid_to=None)
    build(root, [make_card(editions=[make_edition(), later])])
    assert "пересекаются" in errors(root)
    adjacent = make_edition(valid_from="2026-01-01", valid_to=None)
    build(root, [make_card(editions=[make_edition(), adjacent])])
    assert errors(root) == ""


def test_other_clause_may_overlap_and_order(root: Path) -> None:
    main = make_edition(valid_from="2018-01-01", valid_to=None, clause="10.14.2")
    appendix = make_edition(valid_from="2024-01-01", valid_to=None, clause="В.1")
    former = make_edition(valid_from="2010-01-01", valid_to="2017-12-31", clause="old")
    unknown = make_edition(valid_from=None, valid_to=None, clause="?")
    build(root, [make_card(editions=[unknown, former, main, appendix])])
    assert errors(root) == ""
    card = rules.load_library(root).cards[0]
    # Без даты действующие — все без срока окончания, с датой начало «?» не подтверждено.
    for day, expected in (
        (None, ["В.1", "10.14.2", "?", "old"]),
        (date(2025, 1, 1), ["В.1", "10.14.2", "old", "?"]),
    ):
        assert [e.clause for e in rules.ordered_editions(card, day)] == expected
    lines = rules.at_lines([card], date(2025, 1, 1))
    assert [line.split(" | ")[2] for line in lines] == ["п. В.1", "п. 10.14.2", "п. ?"]
    for day in (None, date(2025, 1, 1)):
        assert rules.norm_reference(card, day) == (
            "СП 0.1, п. В.1; СП 0.1, п. 10.14.2; СП 0.1, п. ? (начало не установлено)"
        )


def test_unknown_document(root: Path) -> None:
    build(root, [make_card(editions=[make_edition(document="СП 9.9")])])
    assert "нет в documents.json" in errors(root)


def test_quote_parts_in_order(root: Path) -> None:
    ordered = "следует устанавливать … 2,3 м ... два прибора"
    build(root, [make_card(editions=[make_edition(quote=ordered)])])
    assert errors(root) == ""
    reversed_quote = "два прибора … следует устанавливать на высоте не менее 2,3 м"
    build(root, [make_card(editions=[make_edition(quote=reversed_quote)])])
    assert "цитаты нет в тексте" in errors(root)


def test_missing_text_is_not_success(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    build(root, [make_card(editions=[make_edition(text_file="absent.txt")])])
    report = rules.check(root)
    assert (report.quotes_checked, len(report.missing_texts)) == (0, 1)
    assert rules.main(["check"], root) == 0
    assert "не проверено, нет текста: 1" in capsys.readouterr().out
    assert rules.main(["check", "--strict"], root) == 1


def test_text_lookup_subfolder_and_default(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build(root, [make_card(editions=[make_edition(text_file="tochnye/СП 0.1.txt")])])
    for folder in (tmp_path / "norms", root / "private" / "ntd"):
        (folder / "tochnye").mkdir(parents=True)
        (folder / "tochnye" / "СП 0.1.txt").write_text(TEXT, encoding="utf-8")
    shutil.copytree(tmp_path / "norms" / "citaty", root / "private" / "ntd" / "citaty")
    assert rules.check(root).quotes_checked == 1
    monkeypatch.delenv("EOM_NORMS")
    assert rules.check(root).quotes_checked == 1


@pytest.mark.parametrize("name", ["quote", "as_written"])
def test_verbatim_field_in_card_is_form_error(root: Path, name: str) -> None:
    path = root / "docs/eom-ss/rules/test.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    edition = data["cards"][0]["editions"][0]
    (edition if name == "quote" else edition["parameters"][0])[name] = "2,3 м"
    write(path, data)
    assert f"поле «{name}» — дословный текст нормы хранится вне git" in errors(root)
    assert rules.main(["sheet", "test"], root) == 1


def test_missing_quotes_file_is_not_success(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    quotes_path(root).unlink()
    report = rules.check(root)
    assert (report.errors, report.quotes_checked, len(report.missing_quotes)) == ([], 0, 1)
    assert rules.main(["check"], root) == 0
    assert "нет цитаты: 1;" in capsys.readouterr().out
    assert rules.main(["check", "--strict"], root) == 1


def test_quotes_match_editions(root: Path) -> None:
    path = quotes_path(root)
    quotes = json.loads(path.read_text(encoding="utf-8"))
    own = quotes["cards"]["ss.test.height"]
    own[0]["as_written"]["depth"] = "2,3 м"
    assert errors(root) == ""
    write(path, quotes)
    assert "в цитатах лишний параметр depth" in errors(root)
    del own[0]["as_written"]["depth"]
    write(path, {"cards": {"ss.test.height": own * 2}})
    assert "цитата этой редакции повторяется" in errors(root)
    write(path, {"cards": {"ss.test.height": own, "ss.gone": own}})
    assert "ss.gone: СП 0.1, п. 4.4, с 2020-01-01: такой редакции в карточке нет" in errors(root)
    write(path, {"cards": {"ss.test.height": [own[0] | {"clause": "4.5"}]}})
    assert "СП 0.1, п. 4.4: нет цитаты в citaty/test.json" in errors(root)
    assert "п. 4.5, с 2020-01-01: такой редакции в карточке нет" in errors(root)


def test_broken_quotes_file(root: Path) -> None:
    quotes_path(root).write_text("{", encoding="utf-8")
    assert "test.json: неверный JSON" in errors(root)
    assert rules.main(["sheet", "test", "--quotes"], root) == 1
    assert not quotes_path(root).with_suffix(".md").exists()


NINE_WORDS = "следует устанавливать на высоте не менее 2,3 м от"


@pytest.mark.parametrize(
    "field", ["title", "requirement", "exceptions", "open_question", "proposal"]
)
def test_verbatim_text_in_card(root: Path, field: str) -> None:
    def card(text: str) -> Json:
        return make_card(**{field: [text] if field == "exceptions" else text})

    build(root, [card(f"Сирену {NINE_WORDS} стены")])
    assert errors(root) == ""
    build(root, [card(f"Сирену {NINE_WORDS.upper()} «пола»")])
    assert f"{field}: дословно из нормы: «{NINE_WORDS} пола…»" in errors(root)


def test_verbatim_text_without_norms_and_in_params(root: Path) -> None:
    text = f"{NINE_WORDS} пола"
    build(root, [make_card(requirement=text)], [make_basis(comment=text)])
    (root.parent / "norms" / "norm.txt").unlink()
    found = errors(root)
    assert "ss.test.height: requirement: дословно из нормы" in found
    assert "speaker_z_mm: comment: дословно из нормы" in found


def test_absolute_text_file_is_form_error(root: Path, tmp_path: Path) -> None:
    absolute = str(tmp_path / "norms" / "norm.txt")
    build(root, [make_card(editions=[make_edition(text_file=absolute)])])
    assert "а не абсолютный" in errors(root)


@pytest.mark.parametrize(
    ("quote", "text"),
    [
        (
            "Линии групповых сетей освещения | 1,5",
            "Линии групповых сетей освещения\n | \n1,5",
        ),
        ("не более 50 %", "не более 50%"),
        ("не более 2,3м", "не более 2,3 м"),
        ("площадь 5 м2, объем 2 м3", "площадь 5 м², объем 2 м³"),
        ("освещенность", "осве\u00adщён\u00adность"),
        ("x <= 2 >= 1, 3x1,5", "x ≤ 2 ≥ 1, 3×1,5"),
    ],
)
def test_normalization(quote: str, text: str) -> None:
    assert rules.missing_part(rules.normalize(text), quote) is None


@pytest.mark.parametrize(
    "word", ["одного", "двух", "двумя", "трёх", "четырёх", "пяти", "шести", "двадцать"]
)
def test_number_word_forms(word: str) -> None:
    values = {"од": 1, "дву": 2, "трё": 3, "чет": 4, "пят": 5, "шес": 6, "два": 20}
    value = next(number for start, number in values.items() if word.startswith(start))
    assert rules.number_matches(Decimal(value), "шт", f"не менее {word}")


def test_edition_modality(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old = make_edition(
        quote="Рекомендуется ставить два прибора",
        parameters=[],
        modality="рекомендуется",
    )
    new = make_edition(valid_from="2026-01-01", valid_to=None, modality=None)
    build(root, [make_card(editions=[old, new])])
    report = rules.check(root)
    assert (report.errors, report.warnings) == ([], [])
    assert rules.main(["at", "2024-01-01", "--file", "test"], root) == 0
    assert "| п. 4.4 | рекомендуется" in capsys.readouterr().out
    build(root, [make_card(editions=[make_edition(modality="можно")])])
    assert "недопустимое значение" in errors(root)


@pytest.mark.parametrize("number", [0, -1, 1.5, True, "1"])
def test_card_number_form(root: Path, number: object) -> None:
    build(root, [make_card(no=number)])
    assert "целым числом больше 0" in errors(root)


def test_card_number_unique_across_files(root: Path) -> None:
    write_cards(root, "other", [make_card(id="ss.other")])
    assert "номер карточки повторяется" in errors(root)


def test_proposal_rules(root: Path) -> None:
    build(root, [make_card(open_question=None)])
    assert "proposal без open_question" in errors(root)
    build(root, [make_card(open_question=None, proposal=None)])
    assert errors(root) == ""
    card = make_card()
    del card["proposal"]
    build(root, [card])
    assert "«proposal» отсутствует" in errors(root)


def approve_args(*extra: str, by: str = "Инженер И.И.", numbers: str = "1-3") -> list[str]:
    return ["approve", "test", "--by", by, "--date", "2026-02-03", "--no", numbers, *extra]


def three_cards(root: Path, last_status: str = "черновик") -> Path:
    cards = [make_card(no=n, id=f"ss.c{n}", title=f"Правило {n}") for n in (1, 2, 3)]
    cards[2]["status"] = last_status
    build(root, cards, [make_basis(card_ids=["ss.c1", "ss.c3"])])
    return root / "docs/eom-ss/rules/test.json"


def test_approve(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = three_cards(root)
    before = json.loads(path.read_text(encoding="utf-8"))
    assert rules.main(approve_args("--except", "2"), root) == 0
    assert "1. Правило 1" in capsys.readouterr().out
    text = path.read_text(encoding="utf-8")
    for card in (before["cards"][0], before["cards"][2]):
        card.update(status="утверждено", approved_by="Инженер И.И.", approved_at="2026-02-03")
    assert text == json.dumps(before, ensure_ascii=False, indent=1) + "\n"
    assert errors(root) == ""


@pytest.mark.parametrize(
    ("args", "last_status"),
    [
        (approve_args(numbers="1,7"), "черновик"),
        (approve_args(), "отклонено"),
        (approve_args(by="  "), "черновик"),
        (approve_args("--except", "9"), "черновик"),
        (approve_args("--except", "1-3"), "черновик"),
    ],
)
def test_approve_refuses_without_writing(root: Path, args: list[str], last_status: str) -> None:
    path = three_cards(root, last_status)
    before = path.read_bytes()
    assert rules.main(args, root) == 1
    assert path.read_bytes() == before


@pytest.mark.parametrize("numbers", ["", "3-1", "a", "1,,2"])
def test_approve_bad_number_list(root: Path, numbers: str) -> None:
    path = three_cards(root)
    before = path.read_bytes()
    with pytest.raises(SystemExit):
        rules.main(approve_args(numbers=numbers), root)
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("value", "unit", "as_written", "expected"),
    [
        (2300, "мм", "2,3 м", True),
        (2.3, "м", "2300 мм", True),
        (230, "см", "2.3 м", True),
        (1200, "мм", "1 200 мм", True),
        (1200, "мм", "1\u00a0200", True),
        (2000, "мм", "от 2 до 3 м", True),
        (2, "шт", "два прибора", True),
        (2, "шт", "Два прибора", True),
        (1, "м", "одной метр", True),
        (-10, "°С", "−10 °С", True),
        (5, "м²", "5 м²", True),
        (2300, "мм", "2,3 мм", False),
        (3, "шт", "два прибора", False),
        (150, "мм", "150 м", False),
    ],
)
def test_number_matches(value: float, unit: str, as_written: str, expected: bool) -> None:
    assert rules.number_matches(Decimal(str(value)), unit, as_written) is expected


def test_parameter_errors(root: Path) -> None:
    bad = make_edition(parameters=[make_parameter(value=2400)])
    build(root, [make_card(editions=[bad])])
    assert "не равно числу" in errors(root)
    absent = make_edition(parameters=[make_parameter(as_written="2300 мм")])
    build(root, [make_card(editions=[absent])])
    assert "нет в цитате" in errors(root)
    textual = make_edition(parameters=[make_parameter(value="не ниже", as_written="не менее")])
    build(root, [make_card(editions=[textual])])
    assert errors(root) == ""


@pytest.mark.parametrize(
    ("modality", "quote", "warned"),
    [
        ("обязательно", "следует устанавливать на высоте не менее 2,3 м", False),
        ("обязательно", "| Ёмкость | 1 200 мм |", False),
        ("обязательно", "ставить два прибора", True),
        ("рекомендуется", "Рекомендуется ставить два прибора", False),
        ("рекомендуется", "следует устанавливать", True),
        ("допускается", "следует устанавливать", True),
    ],
)
def test_modality_is_warning(root: Path, modality: str, quote: str, warned: bool) -> None:
    edition = make_edition(quote=quote, parameters=[])
    build(root, [make_card(modality=modality, editions=[edition])])
    report = rules.check(root)
    assert report.errors == []
    assert bool(report.warnings) is warned


@pytest.mark.parametrize(
    ("changes", "valid"),
    [
        ({"status": "утверждено", "approved_by": "Инженер", "approved_at": "2026-01-02"}, True),
        ({"status": "утверждено", "approved_by": "Инженер"}, False),
        ({"status": "утверждено", "approved_at": "2026-01-02"}, False),
        ({"status": "проверено", "approved_by": "Инженер"}, False),
        ({"approved_at": "2026-01-02"}, False),
    ],
)
def test_approval(root: Path, changes: Json, valid: bool) -> None:
    build(root, [make_card(**changes)])
    assert (errors(root) == "") is valid


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ([make_basis(card_ids=["ss.absent"])], "карточки «ss.absent» нет"),
        ([make_basis(card_ids=[])], "требует хотя бы одну карточку"),
        ([], "без основания"),
        ([make_basis(), make_basis(param="lane_mm")], "лишний параметр"),
        ([make_basis(), make_basis()], "параметр повторяется"),
    ],
)
def test_params_errors(root: Path, params: list[Json], expected: str) -> None:
    build(root, params=params)
    assert expected in errors(root)


def test_missing_generator_is_unchecked(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EOM_GENERATOR_PARAMS", str(root / "absent.json"))
    assert rules.check(root).generator_unchecked
    assert rules.main(["check"], root) == 0
    assert rules.main(["check", "--strict"], root) == 1


def test_select_edition_boundaries(root: Path) -> None:
    old = make_edition(valid_from="2020-01-01", valid_to="2026-05-31", clause="old")
    new = make_edition(valid_from="2026-06-01", valid_to=None, clause="new")
    unknown = make_edition(document="СП 0.2", valid_from=None, valid_to=None, clause="?")
    build(root, [make_card(editions=[old, new, unknown])])
    card = rules.load_library(root).cards[0]

    def clauses(day: date) -> list[str]:
        return [e.clause for e in rules.select_edition(card, day).editions]

    assert clauses(date(2019, 12, 31)) == []
    assert clauses(date(2020, 1, 1)) == ["old"]
    assert clauses(date(2026, 5, 31)) == ["old"]
    assert clauses(date(2026, 6, 1)) == ["new"]
    assert [e.clause for e in rules.select_edition(card, date(2026, 6, 1)).uncertain] == ["?"]
    assert "НАЧАЛО ДЕЙСТВИЯ НЕИЗВЕСТНО" in "\n".join(rules.at_lines([card], date(2026, 6, 1)))


def test_sheet_is_deterministic_and_escaped(root: Path) -> None:
    target = root / "docs/eom-ss/test.md"
    assert rules.main(["sheet", "test", "--check"], root) == 1
    assert not target.exists()
    assert rules.main(["sheet", "test"], root) == 0
    first = target.read_text(encoding="utf-8")
    assert rules.main(["sheet", "test"], root) == 0
    assert target.read_text(encoding="utf-8") == first
    assert "Прибор \\| выше 2,3 м" in first
    assert "a \\| b" in first
    assert "руками не править" in first
    assert rules.main(["sheet", "test", "--check"], root) == 0
    target.write_text(first + "правка\n", encoding="utf-8")
    assert rules.main(["sheet", "test", "--check"], root) == 1


def test_sheet_layout(root: Path) -> None:
    old = make_edition(
        quote="Рекомендуется <b> *два* _x_ `y`\n| прибора",
        modality="рекомендуется",
        parameters=[],
        clause="old",
    )
    new = make_edition(valid_from="2026-01-26", valid_to=None, clause="new")
    plain = make_card(
        no=2,
        id="ss.plain",
        block="Прочее",
        editions=[make_edition(valid_from=None, valid_to=None)],
        conditions={
            "building": None,
            "height_above_m": None,
            "height_up_to_m": None,
            "room": None,
            "note": "",
        },
        generator={"params": [], "finding": "совпадает", "gap": None},
        open_question=None,
        proposal=None,
    )
    build(root, [make_card(editions=[old, new]), plain])
    target = root / "docs/eom-ss/test.md"
    assert rules.main(["sheet", "test"], root) == 0
    text = target.read_text(encoding="utf-8")
    titles = [line for line in text.splitlines() if line.startswith("## ")]
    assert titles == [
        "## Сводка",
        "## Сначала решить",
        "## Где генератор расходится с нормой",
        "## Оповещение",
        "## Прочее",
        "## Основания параметров генератора",
    ]
    assert text.startswith("# Карточки правил: тест\n")
    assert "| 1 | что измерять? | мерить по низу |" in text
    assert "| 1 | Прибор \\| выше 2,3 м | СП 0.1, п. new | ниже |" in text
    assert "### 1. Высота прибора\n\nПрибор" in text
    assert "*обязательно* · черновик · `ss.test.height`" in text
    assert text.index("п. new, с 2026-01-26\n") < text.index("п. old, 2020-01-01 — 2025-12-31")
    assert (
        "- СП 0.1, п. new, с 2026-01-26\n- СП 0.1, п. old, 2020-01-01 — 2025-12-31; рекомендуется\n"
    ) in text
    assert "«" not in text
    assert "Вопрос: что измерять? Предложение: мерить по низу" in text
    assert "| `speaker_z_mm` | норма | 1 | расходится | a \\| b |" in text
    second = text[text.index("### 2.") : text.index("## Основания")]
    assert "начало не установлено" in second
    assert "Генератор: совпадает\n" in second
    assert not any(word in second for word in ("Условия", "Исключения", "Вопрос", "| --- |"))
    assert rules.main(["sheet", "test", "--date", "2024-01-01"], root) == 0
    dated = target.read_text(encoding="utf-8")
    assert "СП 0.1, п. old | ниже |" in dated
    assert dated.index("п. old, 2020") < dated.index("п. new, с 2026")
    # С цитатами — отдельный лист в папке норм, лист для git при этом не меняется.
    private = quotes_path(root).with_suffix(".md")
    assert rules.main(["sheet", "test", "--quotes", "--check"], root) == 1
    assert not private.exists()
    assert rules.main(["sheet", "test", "--quotes"], root) == 0
    assert rules.main(["sheet", "test", "--quotes", "--check"], root) == 0
    assert target.read_text(encoding="utf-8") == dated
    quoted = private.read_text(encoding="utf-8")
    assert "sheet test --quotes`, руками не править" in quoted
    assert "в git не класть" in quoted
    assert (
        "> «Рекомендуется \\<b\\> \\*два\\* \\_x\\_ \\`y\\` \\| прибора» — "
        "СП 0.1, п. old, 2020-01-01 — 2025-12-31; рекомендуется\n"
    ) in quoted
    quotes_path(root).unlink()
    assert rules.main(["sheet", "test", "--quotes"], root) == 1


def test_card_links_become_numbers(root: Path) -> None:
    conditions = make_card()["conditions"]
    assert isinstance(conditions, dict)
    linked = make_card(
        no=2,
        id="ss.test.other",
        conditions=conditions | {"note": "см. ss.test.height"},
        exceptions=["группа ss.test.* остаётся, ss.test.other тоже"],
        generator={
            "params": [],
            "finding": "генератор этого не делает",
            "gap": "как в ss.test.height.",
        },
    )
    build(root, [make_card(), linked], [make_basis(comment="ss.test.other")])
    assert errors(root) == ""
    assert rules.main(["sheet", "test"], root) == 0
    text = (root / "docs/eom-ss/test.md").read_text(encoding="utf-8")
    assert "примечание: см. карт. 1\n" in text
    assert "группа ss.test.\\* остаётся, карт. 2 тоже" in text
    assert "Генератор: этого не делает — как в карт. 1.\n" in text
    assert "| расходится | карт. 2 |" in text


@pytest.mark.parametrize("field", ["requirement", "open_question", "proposal"])
def test_broken_card_link(root: Path, field: str) -> None:
    build(root, [make_card(**{field: "как в ss.test.missing."})])
    assert "ссылка на карточку «ss.test.missing», её нет" in errors(root)
    build(root, params=[make_basis(comment="eom.no.such")])
    assert "ссылка на карточку «eom.no.such», её нет" in errors(root)


def test_at_and_stats(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert rules.main(["at", "2024-01-01", "--file", "test"], root) == 0
    assert "ss.test.height [черновик] | СП 0.1 | п. 4.4" in capsys.readouterr().out
    assert rules.main(["stats"], root) == 0
    out = capsys.readouterr().out
    assert "карточек: 1" in out
    assert "норма: 1" in out
    assert "открытых вопросов: 1" in out


def test_modality_needs_one_current_match(root: Path) -> None:
    def card(*modalities: str | None) -> Json:
        editions = [
            make_edition(valid_to=None, clause=str(index), modality=modality)
            for index, modality in enumerate(modalities)
        ]
        ended = make_edition(clause="old", modality="обязательно")
        return make_card(editions=[ended, *editions])

    for matching in (("обязательно", "рекомендуется"), ("рекомендуется", None)):
        build(root, [card(*matching)])
        assert errors(root) == ""
    build(root, [card("рекомендуется", "допускается")])
    assert "не совпадает ни с одной действующей" in errors(root)


@pytest.mark.parametrize("status", ["черновик", "проверено", "утверждено"])
def test_recognized_text(root: Path, tmp_path: Path, status: str) -> None:
    (tmp_path / "norms" / "baza").mkdir()
    (tmp_path / "norms" / "baza" / "norm.md").write_text(TEXT, encoding="utf-8")
    approved = status == "утверждено"
    card = make_card(
        status=status,
        approved_by="Инженер" if approved else None,
        approved_at="2026-01-02" if approved else None,
        editions=[make_edition(text_file="baza/norm.md")],
    )
    build(root, [card])
    report = rules.check(root)
    found = report.errors if approved else report.warnings
    other = report.warnings if approved else report.errors
    assert len(found) == 1
    assert "из распознанного текста" in found[0]
    assert other == []


def document(designation: str, **changes: object) -> Json:
    return make_document() | {"designation": designation} | changes


def test_registry(root: Path) -> None:
    def edition(name: str, start: str | None) -> Json:
        return {"name": name, "valid_from": start, "valid_to": None, "act": None}

    documents = [
        document(
            "СП 1",
            source_url="https://example.org/a (1)",
            editions=[
                edition("Изм. 2", "2027-01-01"),
                edition("Изм. 1", "2025-01-01"),
                edition("без даты", None),
                edition("исходная", "2020-01-01"),
            ],
            texts=[{"edition": "1", "file": "tochnye/a.txt"}],
            note="пометка | с чертой",
        ),
        document(
            "ГОСТ 2",
            kind="ГОСТ",
            status="заменён",
            replaced_by=["ГОСТ 3", "ГОСТ 4"],
            editions=[edition("одна", None)],
            texts=[{"edition": "0", "file": "baza/b.md"}],
        ),
        document("СП 5", texts=[{"edition": "0", "file": "baza/c.md"}]),
        document("СП 6", texts=[]),
        document("СП 7", texts=[{"edition": "0", "file": "novye/d.txt"}]),
        document(
            "СП 8",
            texts=[{"edition": "0", "file": "baza/e.md"}, {"edition": "0", "file": "skany/e.txt"}],
        ),
    ]
    path = root / "docs/eom-ss/documents.json"
    write(path, {"checked": "2026-05-01", "documents": documents})
    target = root / "docs/eom-ss/documents.md"
    assert rules.main(["registry", "--check"], root) == 1
    assert not target.exists()
    assert rules.main(["registry"], root) == 0
    text = target.read_text(encoding="utf-8")
    assert rules.main(["registry", "--check"], root) == 0
    assert text.startswith("# Реестр документов ЭОМ и СС\n\nДата проверки: 2026-05-01.\n")
    assert (
        "| [СП 1](https://example.org/a%20%281%29)<br>Синтетический свод | действует | Изм. 1 "
        "| 2025-01-01 | точный | с 2027-01-01: Изм. 2. пометка \\| с чертой |"
    ) in text
    assert "| заменён → ГОСТ 3, ГОСТ 4 | одна | — | распознанный |" in text
    assert "| точный | 2 |\n| со скана | 1 |\n| распознанный | 2 |\n| нет | 1 |" in text
    assert "| действует | 5 |" in text
    assert text.index("## СП\n") < text.index("## ГОСТ\n") < text.index("## Нет точного текста")
    assert "## Нет точного текста\n\n- СП 5\n- СП 6\n\n" in text
    target.write_text(text + "правка\n", encoding="utf-8")
    assert rules.main(["registry", "--check"], root) == 1
    with pytest.raises(SystemExit):
        rules.main(["sheet", "documents"], root)
