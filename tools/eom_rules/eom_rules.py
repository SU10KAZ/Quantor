"""Офлайн-проверка справочника правил ЭОМ и СС (docs/eom-ss/00-plan.md, разделы 4 и 5)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DOCUMENT_STATUSES = ("действует", "заменён", "отменён", "утратил силу", "не установлен")
MODALITIES = ("обязательно", "рекомендуется", "допускается")
CARD_STATUSES = ("черновик", "проверено", "утверждено", "отклонено")
CARD_FINDINGS = ("совпадает", "расходится", "генератор этого не делает", "не относится")
PARAM_FINDINGS = ("совпадает", "расходится", "норма не задаёт")
BASES = ("норма", "проект", "заказчик", "практика", "допущение", "распознавание")
APPROVED = "утверждено"
EXACT_FOLDERS = ("tochnye/", "novye/")
SCAN_FOLDER = "skany/"
RECOGNIZED_FOLDER = "baza/"
QUOTES_FOLDER = "citaty"
# Столько слов подряд, как в норме, — уже цитата: в git ей не место.
VERBATIM_WORDS = 10
TEXT_KINDS = ("точный", "со скана", "распознанный", "нет")
GENERATOR = "cad_eom"

MODALITY_STEMS: dict[str, tuple[str, ...]] = {
    "обязательно": (
        "следует",
        "долж",
        "необходимо",
        "не допуска",
        "запрещ",
        "требу",
        "предусматрива",
        "обеспеч",
        "устанавлива",
    ),
    "рекомендуется": ("рекоменд",),
    "допускается": ("допуска", "разреша"),
}

ID_PATTERN = re.compile(r"[a-z0-9_.]+")
NAME_PATTERN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
# Имя карточки внутри текста; «eom.route.pipes_*» — не имя, а группа.
CARD_LINK = re.compile(r"(?<![\w.])(?:eom|ss)(?:\.[a-z][a-z0-9_]*){2,}(?![\w*])")
DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")

LENGTH_TO_MM = {"мм": Decimal(1), "см": Decimal(10), "м": Decimal(1000)}
# Формы после замены ё→е.
NUMBER_WORDS = {
    word: number
    for number, forms in {
        1: "один одна одной одного одну одном",
        2: "два две двух двумя",
        3: "три трех",
        4: "четыре четырех",
        5: "пять пяти",
        6: "шесть шести",
        7: "семь",
        8: "восемь",
        9: "девять",
        10: "десять десяти",
        20: "двадцать",
    }.items()
    for word in forms.split()
}
# Пробел между числом и единицей не значим: «50 %» и «50%».
UNIT_GAP = re.compile(
    r"(?<=\d) (?=[%°]|(?:мм|см|дм|км|м|кВА|кВт|кВ|Вт|В|мА|кА|А|Гц|лк|дБА|дБ|ч|мин|с)(?![^\W\d_]))"
)
CHARACTERS = str.maketrans(
    {"²": "2", "³": "3", "\u00ad": None, "≤": "<=", "≥": ">=", "×": "x", "ё": "е", "Ё": "Е"}
)
NUMBER_PATTERN = re.compile(
    r"(?<![\d.,])(?<![мМ](?=[23](?!\d)))(?P<digits>"
    r"(?:(?<!\w)-)?(?:\d{1,3}(?: \d{3})+(?!\d)|\d+)(?:[.,]\d+)?)"
    r"|(?<!\w)(?P<word>" + "|".join(NUMBER_WORDS) + r")(?!\w)",
    re.IGNORECASE,
)
# «м²», «м2», «м/с» — не длина.
LENGTH_PATTERN = re.compile(
    r"(?<![^\W\d])(?:(?P<mm>мм|миллиметр\w*)|(?P<cm>см|сантиметр\w*)|(?P<m>м|метр(?:а|ов|у|ы)?))"
    r"(?![\w²³/·])"
)


@dataclass(frozen=True)
class DocumentEdition:
    name: str
    valid_from: date | None


@dataclass(frozen=True)
class Document:
    designation: str
    title: str
    kind: str
    status: str
    editions: tuple[DocumentEdition, ...]
    replaced_by: tuple[str, ...]
    source_url: str | None
    files: tuple[str, ...]
    note: str


@dataclass(frozen=True)
class Parameter:
    name: str
    value: Decimal | str | None
    unit: str
    measured_to: str


@dataclass(frozen=True)
class Edition:
    document: str
    clause: str
    text_file: str
    valid_from: date | None
    valid_to: date | None
    parameters: tuple[Parameter, ...]
    modality: str | None


@dataclass(frozen=True)
class Quote:
    """Дословный текст нормы. Лежит вне git, в карточку не входит."""

    text: str
    as_written: dict[str, str]


@dataclass(frozen=True)
class Conditions:
    building: str | None
    height_above_m: Decimal | None
    height_up_to_m: Decimal | None
    room: str | None
    note: str


@dataclass(frozen=True)
class Card:
    source: str
    no: int
    id: str
    title: str
    system: str
    block: str
    modality: str
    requirement: str
    conditions: Conditions
    editions: tuple[Edition, ...]
    exceptions: tuple[str, ...]
    generator_params: tuple[str, ...]
    finding: str
    gap: str | None
    status: str
    approved_by: str | None
    approved_at: date | None
    open_question: str | None
    proposal: str | None


@dataclass(frozen=True)
class ParamBasis:
    source: str
    param: str
    basis: str
    card_ids: tuple[str, ...]
    finding: str
    comment: str


@dataclass(frozen=True)
class Selection:
    """Редакции на дату: действующие и те, у которых начало действия неизвестно."""

    editions: tuple[Edition, ...]
    uncertain: tuple[Edition, ...]


@dataclass
class Library:
    documents: set[str] = field(default_factory=set)
    registry: list[Document] = field(default_factory=list)
    checked: date | None = None
    cards: list[Card] = field(default_factory=list)
    params: list[ParamBasis] = field(default_factory=list)
    scopes: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing_texts: list[str] = field(default_factory=list)
    missing_quotes: list[str] = field(default_factory=list)
    generator_unchecked: str | None = None
    quotes_total: int = 0
    quotes_checked: int = 0


# --- Чтение и проверка формы ---


class Node:
    """Объект JSON с проверкой полей; ошибки копятся в общий список."""

    def __init__(self, raw: object, where: str, errors: list[str]) -> None:
        self.where = where
        self.errors = errors
        self.data: dict[str, object] = {}
        self.valid = isinstance(raw, dict)
        if isinstance(raw, dict):
            self.data = {str(key): value for key, value in raw.items()}
        else:
            errors.append(f"{where}: ожидается объект")

    def fail(self, key: str, message: str) -> None:
        self.errors.append(f"{self.where}: поле «{key}» {message}")

    def get(self, key: str) -> tuple[bool, object]:
        if key in self.data:
            return True, self.data[key]
        if self.valid:
            self.fail(key, "отсутствует")
        return False, None

    def text(self, key: str) -> str:
        found, value = self.get(key)
        if isinstance(value, str):
            return value
        if found:
            self.fail(key, "должно быть строкой")
        return ""

    def optional_text(self, key: str) -> str | None:
        found, value = self.get(key)
        if value is None or isinstance(value, str):
            return value
        if found:
            self.fail(key, "должно быть строкой или null")
        return None

    def choice(self, key: str, allowed: tuple[str, ...]) -> str:
        value = self.text(key)
        if key in self.data and value not in allowed:
            self.fail(key, f"— недопустимое значение «{value}»; допустимы: {', '.join(allowed)}")
        return value

    def parse_date(self, key: str, value: object) -> date | None:
        if isinstance(value, str) and DATE_PATTERN.fullmatch(value):
            try:
                return date.fromisoformat(value)
            except ValueError:
                pass
        self.fail(key, f"— не дата ГГГГ-ММ-ДД: {json.dumps(value, ensure_ascii=False)}")
        return None

    def day(self, key: str) -> date | None:
        found, value = self.get(key)
        return self.parse_date(key, value) if found else None

    def optional_day(self, key: str) -> date | None:
        _, value = self.get(key)
        return None if value is None else self.parse_date(key, value)

    def optional_number(self, key: str) -> Decimal | None:
        _, value = self.get(key)
        if value is None:
            return None
        if isinstance(value, int | float) and not isinstance(value, bool):
            return Decimal(str(value))
        self.fail(key, "должно быть числом или null")
        return None

    def positive_int(self, key: str) -> int:
        found, value = self.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
        if found:
            self.fail(key, "должно быть целым числом больше 0")
        return 0

    def items(self, key: str) -> list[object]:
        found, value = self.get(key)
        if isinstance(value, list):
            return list(value)
        if found:
            self.fail(key, "должно быть списком")
        return []

    def strings(self, key: str) -> tuple[str, ...]:
        values = self.items(key)
        result = tuple(value for value in values if isinstance(value, str))
        if len(result) != len(values):
            self.fail(key, "должно содержать только строки")
        return result

    def child(self, key: str) -> Node:
        found, value = self.get(key)
        node = Node(value if found else {}, f"{self.where}.{key}", self.errors)
        node.valid = node.valid and found
        return node


def read_json(path: Path, errors: list[str]) -> object:
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        errors.append(f"{path.name}: файл не читается")
    except ValueError as error:
        errors.append(f"{path.name}: неверный JSON ({error})")
    else:
        return data
    return None


def load_documents(path: Path, library: Library) -> None:
    before = len(library.errors)
    raw = read_json(path, library.errors)
    if len(library.errors) > before:
        return
    top = Node(raw, path.name, library.errors)
    library.checked = top.day("checked")
    for index, item in enumerate(top.items("documents")):
        node = Node(item, f"{path.name}: documents[{index}]", library.errors)
        designation = node.text("designation")
        if designation:
            node.where = f"{path.name}: {designation}"
            if designation in library.documents:
                library.errors.append(f"{node.where}: документ повторяется")
            library.documents.add(designation)
        title, kind, note = node.text("title"), node.text("kind"), node.text("note")
        node.text("evidence")
        status = node.choice("status", DOCUMENT_STATUSES)
        node.strings("replaces")
        replaced_by = node.strings("replaced_by")
        source_url = node.optional_text("source_url")
        node.day("checked")
        editions: list[DocumentEdition] = []
        files: list[str] = []
        for number, raw_edition in enumerate(node.items("editions")):
            edition = Node(raw_edition, f"{node.where}: editions[{number}]", library.errors)
            name = edition.text("name")
            start = edition.optional_day("valid_from")
            end = edition.optional_day("valid_to")
            edition.optional_text("act")
            check_order(edition.where, start, end, library.errors)
            editions.append(DocumentEdition(name, start))
        for number, raw_text in enumerate(node.items("texts")):
            text_node = Node(raw_text, f"{node.where}: texts[{number}]", library.errors)
            text_node.text("edition")
            files.append(text_node.text("file"))
        library.registry.append(
            Document(
                designation=designation,
                title=title,
                kind=kind,
                status=status,
                editions=tuple(editions),
                replaced_by=replaced_by,
                source_url=source_url,
                files=tuple(files),
                note=note,
            )
        )


def check_order(where: str, start: date | None, end: date | None, errors: list[str]) -> None:
    if start is not None and end is not None and start > end:
        errors.append(f"{where}: valid_from {start} позже valid_to {end}")


def refuse_verbatim(node: Node, name: str) -> None:
    if name in node.data:
        node.fail(name, f"— дословный текст нормы хранится вне git, в {QUOTES_FOLDER}/")


def parse_parameter(node: Node) -> Parameter:
    refuse_verbatim(node, "as_written")
    found, raw = node.get("value")
    value: Decimal | str | None = None
    if isinstance(raw, str):
        value = raw
    elif isinstance(raw, int | float) and not isinstance(raw, bool):
        value = Decimal(str(raw))
    elif found:
        node.fail("value", "должно быть числом или строкой")
    return Parameter(
        name=node.text("name"),
        value=value,
        unit=node.text("unit"),
        measured_to=node.text("measured_to"),
    )


def parse_edition(node: Node) -> Edition:
    refuse_verbatim(node, "quote")
    modality: str | None = None
    if node.data.get("modality") is not None:
        modality = node.choice("modality", MODALITIES)
    edition = Edition(
        document=node.text("document"),
        clause=node.text("clause"),
        text_file=node.text("text_file"),
        valid_from=node.optional_day("valid_from"),
        valid_to=node.optional_day("valid_to"),
        parameters=tuple(
            parse_parameter(Node(item, f"{node.where}: parameters[{index}]", node.errors))
            for index, item in enumerate(node.items("parameters"))
        ),
        modality=modality,
    )
    if Path(edition.text_file).is_absolute():
        node.fail("text_file", "— нужен путь относительно папки норм, а не абсолютный")
    check_order(node.where, edition.valid_from, edition.valid_to, node.errors)
    return edition


def parse_card(node: Node, source: str) -> Card:
    card_id = node.text("id")
    if card_id:
        node.where = f"{source}.json: {card_id}"
        if not ID_PATTERN.fullmatch(card_id):
            node.fail("id", "— допустимы только символы a-z, 0-9, «_» и «.»")
    conditions = node.child("conditions")
    generator = node.child("generator")
    editions = tuple(
        parse_edition(Node(item, f"{node.where}: editions[{index}]", node.errors))
        for index, item in enumerate(node.items("editions"))
    )
    if not editions:
        node.fail("editions", "— нужна хотя бы одна редакция")
    return Card(
        source=source,
        no=node.positive_int("no"),
        id=card_id,
        title=node.text("title"),
        system=node.text("system"),
        block=node.text("block"),
        modality=node.choice("modality", MODALITIES),
        requirement=node.text("requirement"),
        conditions=Conditions(
            building=conditions.optional_text("building"),
            height_above_m=conditions.optional_number("height_above_m"),
            height_up_to_m=conditions.optional_number("height_up_to_m"),
            room=conditions.optional_text("room"),
            note=conditions.text("note"),
        ),
        editions=editions,
        exceptions=node.strings("exceptions"),
        generator_params=generator.strings("params"),
        finding=generator.choice("finding", CARD_FINDINGS),
        gap=generator.optional_text("gap"),
        status=node.choice("status", CARD_STATUSES),
        approved_by=node.optional_text("approved_by"),
        approved_at=node.optional_day("approved_at"),
        open_question=node.optional_text("open_question"),
        proposal=node.optional_text("proposal"),
    )


def load_cards(path: Path, library: Library) -> None:
    before = len(library.errors)
    raw = read_json(path, library.errors)
    if len(library.errors) > before:
        return
    top = Node(raw, path.name, library.errors)
    library.scopes[path.stem] = top.text("scope")
    for index, item in enumerate(top.items("cards")):
        node = Node(item, f"{path.name}: cards[{index}]", library.errors)
        library.cards.append(parse_card(node, path.stem))


def load_params(path: Path, library: Library) -> None:
    before = len(library.errors)
    raw = read_json(path, library.errors)
    if len(library.errors) > before:
        return
    top = Node(raw, path.name, library.errors)
    top.choice("generator", (GENERATOR,))
    for index, item in enumerate(top.items("params")):
        node = Node(item, f"{path.name}: params[{index}]", library.errors)
        param = node.text("param")
        if param:
            node.where = f"{path.name}: {param}"
        library.params.append(
            ParamBasis(
                source=path.stem,
                param=param,
                basis=node.choice("basis", BASES),
                card_ids=node.strings("card_ids"),
                finding=node.choice("finding", PARAM_FINDINGS),
                comment=node.text("comment"),
            )
        )


def docs_dir(root: Path) -> Path:
    return root / "docs" / "eom-ss"


def load_library(root: Path, name: str | None = None) -> Library:
    """Все файлы справочника или только карточки и параметры одного имени."""
    library = Library()
    rules = docs_dir(root) / "rules"
    if name is None:
        load_documents(docs_dir(root) / "documents.json", library)
        for path in sorted(rules.glob("*.json")):
            loader = load_params if path.name.endswith("-params.json") else load_cards
            loader(path, library)
    else:
        load_cards(rules / f"{name}.json", library)
        params = rules / f"{name}-params.json"
        if params.exists():
            load_params(params, library)
    return library


# --- Смысловые проверки ---


def normalize(text: str) -> str:
    text = text.replace("**", "").replace("\\", "").replace("|", " ").translate(CHARACTERS)
    text = re.sub("[«»“”„‟‘’‚‛‹›'\"]", '"', text)
    text = re.sub("[‐‑‒–—―−]", "-", text)
    return UNIT_GAP.sub("", re.sub(r"\s+", " ", text).strip())


def quote_parts(quote: str) -> list[str]:
    return [part for part in map(normalize, re.split(r"…|\.\.\.", quote)) if part]


def missing_part(text: str, quote: str) -> str | None:
    """Первая часть цитаты, не найденная в нормализованном тексте по порядку."""
    position = 0
    for part in quote_parts(quote):
        found = text.find(part, position)
        if found < 0:
            return part
        position = found + len(part)
    return None


def length_unit(match: re.Match[str]) -> str:
    if match.group("mm"):
        return "мм"
    return "см" if match.group("cm") else "м"


def number_matches(value: Decimal, unit: str, as_written: str) -> bool:
    text = normalize(as_written)
    unit = unit.strip().rstrip(".")
    for match in NUMBER_PATTERN.finditer(text):
        word = match.group("word")
        if word:
            number = Decimal(NUMBER_WORDS[word.lower()])
        else:
            number = Decimal(match.group("digits").replace(" ", "").replace(",", "."))
        if unit not in LENGTH_TO_MM:
            if number == value:
                return True
            continue
        # Число без своей единицы берёт ближайшую следующую («от 2 до 3 м»).
        following = LENGTH_PATTERN.search(text, match.end())
        written = length_unit(following) if following else unit
        if number * LENGTH_TO_MM[written] == value * LENGTH_TO_MM[unit]:
            return True
    return False


class NormTexts:
    """Тексты норм вне git в одной папке; text_file — путь относительно неё."""

    def __init__(self, root: Path) -> None:
        folder = os.environ.get("EOM_NORMS")
        self.folder = Path(folder) if folder else root / "private" / "ntd"
        self.cache: dict[str, str | None] = {}

    def get(self, name: str) -> str | None:
        if name not in self.cache:
            self.cache[name] = self._read(name)
        return self.cache[name]

    def _read(self, name: str) -> str | None:
        if not name or Path(name).is_absolute():
            return None
        path = self.folder / name
        try:
            if path.is_file():
                return normalize(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return None
        return None


# Имя карточки, документ, пункт, начало действия.
QuoteKey = tuple[str, str, str, date | None]


def quote_key(card: Card, edition: Edition) -> QuoteKey:
    return card.id, edition.document, edition.clause, edition.valid_from


class Quotes:
    """Цитаты вне git: <папка норм>/citaty/<имя файла карточек>.json."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder / QUOTES_FOLDER
        self.errors: list[str] = []
        self.cache: dict[str, dict[QuoteKey, Quote] | None] = {}

    def load(self, source: str) -> dict[QuoteKey, Quote] | None:
        """None — файла нет: цитаты не проверены, но и не потеряны."""
        if source not in self.cache:
            path = self.folder / f"{source}.json"
            self.cache[source] = self._read(path) if path.is_file() else None
        return self.cache[source]

    def _read(self, path: Path) -> dict[QuoteKey, Quote]:
        result: dict[QuoteKey, Quote] = {}
        top = Node(read_json(path, self.errors), f"{QUOTES_FOLDER}/{path.name}", self.errors)
        cards = top.child("cards")
        for card_id in cards.data:
            for index, item in enumerate(cards.items(card_id)):
                node = Node(item, f"{top.where}: {card_id}[{index}]", self.errors)
                written = node.child("as_written")
                document, clause = node.text("document"), node.text("clause")
                key = (card_id, document, clause, node.optional_day("valid_from"))
                if key in result:
                    self.errors.append(f"{node.where}: цитата этой редакции повторяется")
                result[key] = Quote(
                    text=node.text("quote"),
                    as_written={name: written.text(name) for name in written.data},
                )
        return result

    def get(self, card: Card, edition: Edition) -> Quote | None:
        return (self.load(card.source) or {}).get(quote_key(card, edition))


def overlaps(first: Edition, second: Edition) -> bool:
    return (first.valid_from or date.min) <= (second.valid_to or date.max) and (
        second.valid_from or date.min
    ) <= (first.valid_to or date.max)


def check_edition(
    card: Card, edition: Edition, texts: NormTexts, quotes: Quotes, report: Report
) -> None:
    where = f"{card.source}.json: {card.id}: {edition.document}, п. {edition.clause}"
    report.quotes_total += 1
    if edition.text_file.startswith((SCAN_FOLDER, RECOGNIZED_FOLDER)):
        message = f"{where}: цитата из распознанного текста, сверить с точным или со сканом"
        (report.errors if card.status == APPROVED else report.warnings).append(message)
    if quotes.load(card.source) is None:
        report.missing_quotes.append(where)
        return
    found = quotes.get(card, edition)
    if found is None:
        report.errors.append(f"{where}: нет цитаты в {QUOTES_FOLDER}/{card.source}.json")
        return
    if not quote_parts(found.text):
        report.errors.append(f"{where}: пустая цитата")
    else:
        text = texts.get(edition.text_file)
        if text is None:
            report.missing_texts.append(f"{where}: {edition.text_file or 'text_file пуст'}")
        else:
            report.quotes_checked += 1
            part = missing_part(text, found.text)
            if part is not None:
                report.errors.append(f"{where}: цитаты нет в тексте: «{part[:90]}»")
    quote = normalize(found.text)
    for parameter in edition.parameters:
        prefix = f"{where}: параметр {parameter.name}"
        written = normalize(found.as_written.get(parameter.name, ""))
        if not written or written not in quote:
            report.errors.append(f"{prefix}: as_written «{written}» нет в цитате")
        if isinstance(parameter.value, Decimal) and not number_matches(
            parameter.value, parameter.unit, written
        ):
            report.errors.append(
                f"{prefix}: value {parameter.value} {parameter.unit} не равно числу "
                f"в as_written «{written}»"
            )
    for name in sorted(found.as_written.keys() - {p.name for p in edition.parameters}):
        report.errors.append(f"{where}: в цитатах лишний параметр {name}")
    modality = edition.modality or card.modality
    stems = MODALITY_STEMS.get(modality)
    if stems is not None:
        lowered = quote.lower()
        tabular = modality == "обязательно" and "|" in found.text
        if not tabular and not any(stem in lowered for stem in stems):
            report.warnings.append(f"{where}: в цитате нет слова для «{modality}»")


def bare_words(text: str) -> list[str]:
    return re.findall(r"[а-яa-z]+|\d+(?:[.,]\d+)*", normalize(text).lower())


def verbatim_run(text: str, sources: Sequence[str]) -> str | None:
    """Первые VERBATIM_WORDS слов подряд, которые есть в источнике слово в слово."""
    words = bare_words(text)
    for start in range(len(words) - VERBATIM_WORDS + 1):
        run = " ".join(words[start : start + VERBATIM_WORDS])
        if any(f" {run} " in source for source in sources):
            return run
    return None


def check_verbatim(library: Library, texts: NormTexts, quotes: Quotes, report: Report) -> None:
    """Дословный текст нормы не должен попасть в git через другие поля карточки."""
    cache: dict[str, str] = {}

    def source(name: str) -> str | None:
        if name not in cache:
            text = texts.get(name)
            if text is None:
                return None
            cache[name] = f" {' '.join(bare_words(text))} "
        return cache[name]

    everywhere: list[str] = []
    for card in library.cards:
        found = [q.text for e in card.editions if (q := quotes.get(card, e)) is not None]
        own = [f" {' '.join(bare_words(text))} " for text in found]
        everywhere += own
        own += [text for e in card.editions if (text := source(e.text_file)) is not None]
        fields = {
            "title": card.title,
            "requirement": card.requirement,
            "conditions.note": card.conditions.note,
            "exceptions": " / ".join(card.exceptions),
            "gap": card.gap or "",
            "open_question": card.open_question or "",
            "proposal": card.proposal or "",
        }
        for name, value in fields.items():
            run = verbatim_run(value, own)
            if run:
                report.errors.append(
                    f"{card.source}.json: {card.id}: {name}: дословно из нормы: «{run}…»"
                )
    for item in library.params:
        run = verbatim_run(item.comment, everywhere)
        if run:
            report.errors.append(f"{item.param}: comment: дословно из нормы: «{run}…»")


def latest_editions(card: Card) -> list[Edition]:
    """Самые поздние по началу действия; сначала среди не имеющих срока окончания."""
    pool = [e for e in card.editions if e.valid_to is None] or list(card.editions)
    newest = max((e.valid_from or date.min for e in pool), default=date.min)
    return [e for e in pool if (e.valid_from or date.min) == newest]


def card_links(card: Card) -> set[str]:
    texts = (
        card.requirement,
        card.conditions.note,
        *card.exceptions,
        card.gap,
        card.open_question,
        card.proposal,
    )
    return {link for text in texts if text for link in CARD_LINK.findall(text)}


def check_cards(library: Library, texts: NormTexts, quotes: Quotes, report: Report) -> None:
    known = {card.id for card in library.cards}
    used: set[QuoteKey] = set()
    for card_id, count in Counter(card.id for card in library.cards if card.id).items():
        if count > 1:
            report.errors.append(f"{card_id}: id карточки повторяется ({count} раза)")
    for number, count in Counter(card.no for card in library.cards if card.no).items():
        if count > 1:
            report.errors.append(f"no {number}: номер карточки повторяется ({count} раза)")
    for card in library.cards:
        where = f"{card.source}.json: {card.id}"
        if card.proposal is not None and not (card.open_question or "").strip():
            report.errors.append(f"{where}: proposal без open_question недопустим")
        current = current_editions(card, None)
        if current and all(e.modality not in (None, card.modality) for e in current):
            report.errors.append(
                f"{where}: modality карточки «{card.modality}» не совпадает "
                "ни с одной действующей редакцией"
            )
        for index, edition in enumerate(card.editions):
            if edition.document not in library.documents:
                missing = f"документа «{edition.document}» нет в documents.json"
                report.errors.append(f"{where}: {missing}")
            for other in card.editions[index + 1 :]:
                same = (other.document, other.clause) == (edition.document, edition.clause)
                if same and overlaps(edition, other):
                    report.errors.append(
                        f"{where}: периоды редакций {edition.document}, "
                        f"п. {edition.clause} пересекаются"
                    )
            used.add(quote_key(card, edition))
            check_edition(card, edition, texts, quotes, report)
        for link in sorted(card_links(card) - known):
            report.errors.append(f"{where}: в тексте ссылка на карточку «{link}», её нет")
        if card.status == APPROVED:
            if not (card.approved_by or "").strip() or card.approved_at is None:
                report.errors.append(f"{where}: «утверждено» требует approved_by и approved_at")
        elif card.approved_by is not None or card.approved_at is not None:
            report.errors.append(
                f"{where}: при статусе «{card.status}» approved_by и approved_at должны быть null"
            )
    for name in dict.fromkeys(card.source for card in library.cards):
        stray = (quotes.load(name) or {}).keys() - used
        for card_id, document, clause, start in sorted(stray, key=str):
            report.errors.append(
                f"{QUOTES_FOLDER}/{name}.json: {card_id}: {document}, п. {clause}, "
                f"с {start or '?'}: такой редакции в карточке нет"
            )


def generator_params(root: Path, report: Report) -> set[str] | None:
    override = os.environ.get("EOM_GENERATOR_PARAMS")
    path = (
        Path(override)
        if override
        else root.parent / "CAD_engine" / "generators" / GENERATOR / "params" / "v1.json"
    )
    if not path.is_file():
        report.generator_unchecked = f"нет файла параметров генератора {path}"
        return None
    before = len(report.errors)
    raw = read_json(path, report.errors)
    if len(report.errors) > before:
        return None
    if not isinstance(raw, dict):
        report.errors.append(f"{path.name}: ожидается объект параметров генератора")
        return None
    return {
        str(key)
        for key, value in raw.items()
        if isinstance(value, dict) and value.get("source") in ("observed", "assumed")
    }


def check_params(library: Library, root: Path, report: Report) -> None:
    ids = {card.id for card in library.cards}
    for item in library.params:
        where = f"{item.source}.json: {item.param}"
        for card_id in item.card_ids:
            if card_id not in ids:
                report.errors.append(f"{where}: карточки «{card_id}» нет")
        for link in sorted(set(CARD_LINK.findall(item.comment)) - ids):
            report.errors.append(f"{where}: в комментарии ссылка на карточку «{link}», её нет")
        if item.basis == "норма" and not item.card_ids:
            report.errors.append(f"{where}: основание «норма» требует хотя бы одну карточку")
    counts = Counter(item.param for item in library.params if item.param)
    for param, count in counts.items():
        if count > 1:
            report.errors.append(f"{param}: параметр повторяется в *-params.json ({count} раза)")
    expected = generator_params(root, report)
    if expected is None:
        return
    for param in sorted(expected - counts.keys()):
        report.errors.append(f"{param}: параметр генератора без основания в *-params.json")
    for param in sorted(counts.keys() - expected):
        report.errors.append(f"{param}: лишний параметр, у генератора нет observed/assumed с ним")


def check(root: Path) -> Report:
    library = load_library(root)
    report = Report(errors=list(library.errors))
    texts = NormTexts(root)
    quotes = Quotes(texts.folder)
    check_cards(library, texts, quotes, report)
    check_verbatim(library, texts, quotes, report)
    check_params(library, root, report)
    report.errors += quotes.errors
    return report


# --- Выбор редакции, лист инженера, числа ---


def select_edition(card: Card, on_date: date) -> Selection:
    """Границы периода включительные; неизвестное начало не считается действующим."""
    alive = [e for e in card.editions if e.valid_to is None or on_date <= e.valid_to]
    return Selection(
        editions=tuple(e for e in alive if e.valid_from is not None and e.valid_from <= on_date),
        uncertain=tuple(e for e in alive if e.valid_from is None),
    )


def at_lines(cards: Iterable[Card], on_date: date) -> list[str]:
    lines: list[str] = []
    for card in cards:
        selection = select_edition(card, on_date)
        head = f"{card.id} [{card.status}]"

        def line(edition: Edition, card: Card = card, head: str = head) -> str:
            modality = edition.modality or card.modality
            return f"{head} | {edition.document} | п. {edition.clause} | {modality}"

        lines += [line(e) for e in newest_first(selection.editions)]
        lines += [f"{line(e)} | НАЧАЛО ДЕЙСТВИЯ НЕИЗВЕСТНО, проверить" for e in selection.uncertain]
        if not selection.editions and not selection.uncertain:
            lines.append(f"{head} | нет редакции на {on_date}")
    return lines


def one_line(value: str) -> str:
    return re.sub(r"\s*[\r\n]+\s*", " ", value).strip()


def md(value: str) -> str:
    """Свободный текст без разметки: в одну строку, служебные символы экранированы."""
    return re.sub(r"([\\|<>*_`])", r"\\\1", one_line(value))


def with_numbers(value: str, numbers: Mapping[str, int]) -> str:
    """Имя карточки внутри текста инженеру ничего не говорит: вместо него — номер."""
    return CARD_LINK.sub(
        lambda m: f"карт. {numbers[m[0]]}" if m[0] in numbers else m[0],
        value,
    )


def row(*values: str) -> str:
    """Ячейки приходят уже экранированными."""
    return "| " + " | ".join(value or "—" for value in values) + " |"


def table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    return [row(*header), "|" + " --- |" * len(header), *(row(*values) for values in rows), ""]


def period(edition: Edition) -> str:
    start, end = edition.valid_from, edition.valid_to
    if start is None:
        return "начало не установлено" + (f", по {end}" if end else "")
    return f"{start} — {end}" if end else f"с {start}"


def conditions_text(conditions: Conditions) -> str:
    pairs = (
        ("здание", conditions.building),
        ("высота более, м", conditions.height_above_m),
        ("высота до, м", conditions.height_up_to_m),
        ("помещение", conditions.room),
        ("примечание", conditions.note or None),
    )
    return "; ".join(f"{label}: {value}" for label, value in pairs if value not in (None, ""))


def newest_first(editions: Iterable[Edition]) -> list[Edition]:
    """По убыванию valid_from, неизвестное начало — последними."""
    return sorted(
        editions,
        key=lambda e: (e.valid_from is not None, e.valid_from or date.min),
        reverse=True,
    )


def current_editions(card: Card, on_date: date | None) -> list[Edition]:
    """Действующие на дату; без даты — без срока окончания, а если таких нет — самые поздние."""
    if on_date is not None:
        return newest_first(select_edition(card, on_date).editions)
    return newest_first([e for e in card.editions if e.valid_to is None] or latest_editions(card))


def ordered_editions(card: Card, on_date: date | None) -> list[Edition]:
    """Сначала действующие, потом прежние."""
    current = current_editions(card, on_date)
    return [*current, *newest_first(e for e in card.editions if e not in current)]


def norm_reference(card: Card, on_date: date | None) -> str:
    editions = current_editions(card, on_date)
    if on_date is not None:
        editions += select_edition(card, on_date).uncertain
    if not editions:
        return f"нет редакции на {on_date}"
    return "; ".join(
        f"{md(e.document)}, п. {md(e.clause)}"
        + ("" if e.valid_from else " (начало не установлено)")
        for e in editions
    )


def card_section(
    card: Card, numbers: Mapping[str, int], on_date: date | None, quotes: Quotes | None
) -> list[str]:
    def text(value: str) -> str:
        return md(with_numbers(value, numbers))

    parts = [
        f"### {card.no}. {md(card.title)}",
        text(card.requirement),
        f"*{card.modality}* · {card.status} · `{card.id}`",
    ]
    references: list[str] = []
    for edition in ordered_editions(card, on_date):
        modality = edition.modality or card.modality
        tail = f"; {modality}" if modality != card.modality else ""
        reference = f"{md(edition.document)}, п. {md(edition.clause)}, {period(edition)}{tail}"
        found = quotes.get(card, edition) if quotes else None
        if found:
            parts.append(f"> «{md(found.text)}» — {reference}")
        else:
            references.append(f"- {reference}")
    if references:
        parts.append("\n".join(references))
    conditions = conditions_text(card.conditions)
    if conditions:
        parts.append(f"Условия: {text(conditions)}")
    if card.exceptions:
        parts.append("Исключения: " + "; ".join(text(item) for item in card.exceptions))
    generator = "Генератор: " + card.finding.removeprefix("генератор ")
    if card.gap:
        generator += f" — {text(card.gap)}"
    if card.generator_params:
        generator += f" ({', '.join(card.generator_params)})"
    parts.append(generator)
    if card.open_question:
        question = f"Вопрос: {text(card.open_question)}"
        if card.proposal:
            question += f" Предложение: {text(card.proposal)}"
        parts.append(question)
    return [line for part in parts for line in (part, "")]


def render_sheet(
    name: str,
    library: Library,
    numbers: dict[str, int],
    on_date: date | None = None,
    quotes: Quotes | None = None,
) -> str:
    cards = library.cards

    def text(value: str) -> str:
        return md(with_numbers(value, numbers))

    option = (f" --date {on_date}" if on_date else "") + (" --quotes" if quotes else "")
    about_quotes = (
        "Лист с цитатами из норм: в git не класть."
        if quotes
        else f"Цитаты из норм лежат вне git. Лист с ними: `sheet {name} --quotes`."
    )
    lines = [
        f"# Карточки правил: {one_line(library.scopes.get(name, name))}",
        "",
        (
            "Файл генерируется командой "
            f"`python3 tools/eom_rules/eom_rules.py sheet {name}{option}`, руками не править."
        ),
        "",
        about_quotes,
        "",
        (
            "Как утверждать: назовите номера, например “утверждаю 1–40, кроме 12”. "
            "До утверждения генератор карточки не читает."
        ),
        "",
        "<!-- prettier-ignore-start -->",
        "",
        "## Сводка",
        "",
    ]
    statuses = Counter(card.status for card in cards)
    summary = [(status, str(statuses[status])) for status in CARD_STATUSES]
    lines += table(("Статус", "Карточек"), [*summary, ("всего", str(len(cards)))])
    findings = Counter(card.finding for card in cards)
    lines += table(("Генератор", "Карточек"), ((f, str(findings[f])) for f in CARD_FINDINGS))
    lines += ["## Сначала решить", ""]
    decide = [
        (str(c.no), text(c.open_question or ""), text(c.proposal))
        for c in cards
        if c.proposal is not None
    ]
    lines += table(("№", "Вопрос", "Предложение"), decide) if decide else ["Таких нет.", ""]
    lines += ["## Где генератор расходится с нормой", ""]
    differ = [
        (str(c.no), text(c.requirement), norm_reference(c, on_date), text(c.gap or ""))
        for c in cards
        if c.finding == "расходится"
    ]
    header = ("№", "Требование", "Норма", "Расхождение")
    lines += table(header, differ) if differ else ["Таких нет.", ""]
    for block in dict.fromkeys(card.block for card in cards):
        lines += [f"## {md(block) or 'Без блока'}", ""]
        for card in cards:
            if card.block == block:
                lines += card_section(card, numbers, on_date, quotes)
    lines += ["## Основания параметров генератора", ""]
    if library.params:
        lines += table(
            ("Параметр", "Основание", "Карточки (номера)", "Итог", "Комментарий"),
            (
                (
                    f"`{p.param}`",
                    p.basis,
                    ", ".join(str(numbers[i]) if i in numbers else md(i) for i in p.card_ids),
                    p.finding,
                    text(p.comment),
                )
                for p in library.params
            ),
        )
    else:
        lines += ["Параметры не описаны.", ""]
    lines.append("<!-- prettier-ignore-end -->")
    return "\n".join(lines) + "\n"


# --- Реестр документов ---


def text_kind(document: Document) -> str:
    if any(name.startswith(EXACT_FOLDERS) for name in document.files):
        return "точный"
    if any(name.startswith(SCAN_FOLDER) for name in document.files):
        return "со скана"
    if any(name.startswith(RECOGNIZED_FOLDER) for name in document.files):
        return "распознанный"
    return "нет"


def document_row(document: Document, checked: date) -> tuple[str, ...]:
    name = md(document.designation)
    if document.source_url:
        url = re.sub(r"[\s()<>|]", lambda m: f"%{ord(m[0]):02X}", document.source_url)
        name = f"[{name}]({url})"
    started = [(e.valid_from, e) for e in document.editions if e.valid_from is not None]
    past = [pair for pair in started if pair[0] <= checked]
    unknown = [e for e in document.editions if e.valid_from is None]
    latest: DocumentEdition | None = None
    if past:
        latest = max(past, key=lambda pair: pair[0])[1]
    elif unknown:
        latest = unknown[-1]
    future = sorted((pair for pair in started if pair[0] > checked), key=lambda pair: pair[0])
    notes = [f"с {start}: {md(e.name)}" for start, e in future]
    if document.note:
        notes.append(md(document.note))
    status = document.status
    if document.replaced_by:
        status += f" → {', '.join(map(md, document.replaced_by))}"
    return (
        f"{name}<br>{md(document.title)}",
        status,
        md(latest.name) if latest else "",
        str(latest.valid_from) if latest and latest.valid_from else "",
        text_kind(document),
        ". ".join(note.rstrip(".") for note in notes),
    )


def render_registry(library: Library) -> str:
    documents, checked = library.registry, library.checked or date.min
    lines = [
        "# Реестр документов ЭОМ и СС",
        "",
        f"Дата проверки: {checked}.",
        "",
        (
            "Файл генерируется командой `python3 tools/eom_rules/eom_rules.py registry`, "
            "руками не править."
        ),
        "",
        "<!-- prettier-ignore-start -->",
        "",
        "## Сводка",
        "",
    ]
    statuses = Counter(d.status for d in documents)
    summary = [(status, str(statuses[status])) for status in DOCUMENT_STATUSES]
    lines += table(("Статус", "Документов"), [*summary, ("всего", str(len(documents)))])
    kinds = Counter(text_kind(d) for d in documents)
    lines += table(("Текст", "Документов"), ((k, str(kinds[k])) for k in TEXT_KINDS))
    header = ("Документ", "Статус", "Последняя редакция", "Действует с", "Текст", "Примечание")
    for group in dict.fromkeys(d.kind for d in documents):
        lines += [f"## {md(group) or 'Без вида'}", ""]
        lines += table(header, (document_row(d, checked) for d in documents if d.kind == group))
    lines += ["## Нет точного текста", ""]
    wanted = [
        f"- {md(d.designation)}"
        for d in documents
        if d.status == "действует" and text_kind(d) in ("распознанный", "нет")
    ]
    lines += [*(wanted or ["Таких нет."]), ""]
    if wanted:
        lines += [
            (
                "Скачанное класть в `private/ntd/zagruzka/`: исходник в Word, RTF или PDF, "
                "рядом — распознанный текст, если он есть, с тем же именем."
            ),
            "",
        ]
    lines.append("<!-- prettier-ignore-end -->")
    return "\n".join(lines) + "\n"


def stats_lines(library: Library) -> list[str]:
    def section(title: str, values: Iterable[str], order: Sequence[str] = ()) -> list[str]:
        counts = Counter(values)
        keys = list(order) or sorted(counts)
        return [f"{title}:", *(f"  {key}: {counts[key]}" for key in keys)]

    cards = library.cards
    return [
        f"карточек: {len(cards)}",
        *section("по статусам", (c.status for c in cards), CARD_STATUSES),
        *section("по блокам", (c.block for c in cards)),
        *section("по обязательности", (c.modality for c in cards), MODALITIES),
        f"параметров: {len(library.params)}",
        *section("по основаниям", (p.basis for p in library.params), BASES),
        f"открытых вопросов: {sum(1 for c in cards if c.open_question)}",
    ]


# --- Утверждение ---


def parse_numbers(value: str) -> set[int]:
    """«1-40,45» → множество номеров."""
    result: set[int] = set()
    for part in value.split(","):
        match = re.fullmatch(r"\s*(\d+)(?:\s*[-–]\s*(\d+))?\s*", part)
        if not match:
            raise argparse.ArgumentTypeError(f"номера нужны в виде 1-40,45, а не «{value}»")
        first, last = int(match[1]), int(match[2] or match[1])
        if first > last:
            raise argparse.ArgumentTypeError(f"диапазон «{part.strip()}» задан наоборот")
        result.update(range(first, last + 1))
    return result


def run_approve(root: Path, name: str, by: str, day: date, selected: set[int]) -> int:
    """Все отказы — до записи: файл меняется целиком или никак."""
    library = Library()
    path = docs_dir(root) / "rules" / f"{name}.json"
    load_cards(path, library)
    if fail_on_form(library):
        return 1
    by = by.strip()
    cards = {card.no: card for card in library.cards}
    errors: list[str] = []
    if not by:
        errors.append("пустое имя в --by")
    if not selected:
        errors.append("после --except не осталось ни одного номера")
    if len(cards) != len(library.cards):
        errors.append(f"в {path.name} повторяются номера карточек")
    unknown = sorted(selected - cards.keys())
    if unknown:
        errors.append(f"нет карточек с номерами: {', '.join(map(str, unknown))}")
    errors += [
        f"карточка {number} отклонена, утвердить нельзя"
        for number in sorted(selected & cards.keys())
        if cards[number].status == "отклонено"
    ]
    for line in errors:
        print(f"ошибка: {line}")
    if errors:
        return 1
    data: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("cards"), list):
        print(f"ошибка: {path.name}: нет списка cards")
        return 1
    print(f"Утверждает {by}, {day}:")
    for number in sorted(selected):
        print(f"  {number}. {one_line(cards[number].title)}")
    for raw in data["cards"]:
        if isinstance(raw, dict) and raw.get("no") in selected:
            raw.update(status=APPROVED, approved_by=by, approved_at=day.isoformat())
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode())
    print(f"записано карточек: {len(selected)} в {path.name}")
    return 0


# --- Команды ---


def run_check(root: Path, strict: bool) -> int:
    report = check(root)
    errors = list(report.errors)
    unchecked = [f"не проверено, нет текста: {line}" for line in report.missing_texts]
    unchecked += [f"не проверено, нет цитаты: {line}" for line in report.missing_quotes]
    if report.generator_unchecked:
        unchecked.append(f"не проверено: {report.generator_unchecked}")
    if strict:
        errors += unchecked
    for line in errors:
        print(f"ошибка: {line}")
    for line in report.warnings:
        print(f"предупреждение: {line}")
    if not strict:
        for line in unchecked:
            print(line)
    generator = "не проверены" if report.generator_unchecked else "сверены"
    print(
        f"Итог: ошибок {len(errors)}, предупреждений {len(report.warnings)}; "
        f"цитат проверено {report.quotes_checked} из {report.quotes_total}, "
        f"не проверено, нет текста: {len(report.missing_texts)}, "
        f"нет цитаты: {len(report.missing_quotes)}; "
        f"параметры генератора {generator}"
    )
    return 1 if errors else 0


def fail_on_form(library: Library) -> bool:
    for line in library.errors:
        print(f"ошибка: {line}")
    return bool(library.errors)


def parse_day(value: str) -> date:
    if not DATE_PATTERN.fullmatch(value):
        raise argparse.ArgumentTypeError("дата нужна в виде ГГГГ-ММ-ДД")
    return date.fromisoformat(value)


def parse_name(value: str) -> str:
    name = value.removesuffix(".json")
    if not NAME_PATTERN.fullmatch(name) or name.endswith("-params") or name == "documents":
        raise argparse.ArgumentTypeError("нужно имя файла карточек из docs/eom-ss/rules")
    return name


def emit(target: Path, content: str, compare: bool, source: str) -> int:
    """Записать генерируемый файл или только сравнить с ним."""
    if not compare:
        target.write_bytes(content.encode())
        print(f"записан {target}")
        return 0
    if target.is_file() and target.read_bytes() == content.encode():
        print(f"{target.name}: совпадает")
        return 0
    print(f"{target.name}: расходится с {source} или отсутствует")
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Проверка справочника правил ЭОМ и СС")
    commands = parser.add_subparsers(dest="command", required=True)
    check_command = commands.add_parser("check", help="проверить весь справочник")
    check_command.add_argument("--strict", action="store_true", help="«не проверено» — ошибка")
    at_command = commands.add_parser("at", help="редакции на дату проекта")
    at_command.add_argument("date", type=parse_day)
    at_command.add_argument("--file", type=parse_name)
    sheet_command = commands.add_parser("sheet", help="собрать лист для инженера")
    sheet_command.add_argument("name", type=parse_name)
    sheet_command.add_argument("--check", action="store_true", help="только сравнить с файлом")
    sheet_command.add_argument("--date", type=parse_day, help="норма на дату проекта")
    sheet_command.add_argument(
        "--quotes", action="store_true", help="лист с цитатами — в папку норм, вне git"
    )
    approve = commands.add_parser("approve", help="только по прямому слову инженера")
    approve.add_argument("name", type=parse_name)
    approve.add_argument("--by", required=True)
    approve.add_argument("--date", type=parse_day, required=True)
    approve.add_argument("--no", type=parse_numbers, required=True)
    approve.add_argument("--except", type=parse_numbers, default=set(), dest="skip")
    registry = commands.add_parser("registry", help="реестр документов docs/eom-ss/documents.md")
    registry.add_argument("--check", action="store_true", help="только сравнить с файлом")
    commands.add_parser("stats", help="числа по справочнику")
    return parser


def main(argv: Sequence[str] | None = None, root: Path = ROOT) -> int:
    args = build_parser().parse_args(argv)
    command: str = args.command
    if command == "check":
        strict: bool = args.strict
        return run_check(root, strict)
    if command == "at":
        only: str | None = args.file
        on_date: date = args.date
        library = load_library(root, only)
        if fail_on_form(library):
            return 1
        print("\n".join(at_lines(library.cards, on_date)) or "карточек нет")
        return 0
    if command == "approve":
        target_name: str = args.name
        by: str = args.by
        day: date = args.date
        numbers: set[int] = args.no
        skip: set[int] = args.skip
        stray = sorted(skip - numbers)
        if stray:
            print(f"ошибка: в --except номера вне --no: {', '.join(map(str, stray))}")
            return 1
        return run_approve(root, target_name, by, day, numbers - skip)
    if command == "sheet":
        name: str = args.name
        sheet_date: date | None = args.date
        compare: bool = args.check
        library = load_library(root, name)
        if fail_on_form(library):
            return 1
        # Номера карточек из других файлов — для ссылок в таблице параметров.
        known = {card.id: card.no for card in load_library(root).cards}
        with_quotes: bool = args.quotes
        if not with_quotes:
            content = render_sheet(name, library, known, sheet_date)
            return emit(docs_dir(root) / f"{name}.md", content, compare, "карточками")
        quotes = Quotes(NormTexts(root).folder)
        if quotes.load(name) is None:
            print(f"ошибка: нет файла цитат {quotes.folder / f'{name}.json'}")
            return 1
        for line in quotes.errors:
            print(f"ошибка: {line}")
        if quotes.errors:
            return 1
        content = render_sheet(name, library, known, sheet_date, quotes)
        return emit(quotes.folder / f"{name}.md", content, compare, "карточками")
    if command == "registry":
        only_compare: bool = args.check
        library = Library()
        load_documents(docs_dir(root) / "documents.json", library)
        if fail_on_form(library):
            return 1
        target = docs_dir(root) / "documents.md"
        return emit(target, render_registry(library), only_compare, "documents.json")
    library = load_library(root)
    if fail_on_form(library):
        return 1
    print("\n".join(stats_lines(library)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
