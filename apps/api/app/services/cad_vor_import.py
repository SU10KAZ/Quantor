"""Разбор XLSX с ВОР Заказчика для контура «Конструкции CAD» (ADR-0038 п. 5).

ВОР здесь - только объект сверки: строки и количества читаются для показа и поиска, на расчёт
конструкций не влияют, во внешние сервисы не уходят. Файл пользовательский и недоверенный, поэтому:

- до открытия проверяется суммарный несжатый размер архива (защита от zip-бомбы);
- читается только `read_only=True, data_only=True`: формулы не вычисляются, внешние связи не
  загружаются;
- число строк и размер файла ограничены, скрытые листы пропускаются.

Модуль - чистые функции без базы и хранилища. Любая причина, по которой файл нельзя принять как
ВОР, - `VorParseError` с понятным текстом; API превращает его в 422 `CAD_VOR_PARSE_FAILED`.
"""

from __future__ import annotations

import re
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import chain, islice
from math import isfinite
from typing import IO, Final, Literal

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

MAX_FILE_BYTES: Final = 20 * 1024 * 1024
MAX_ROWS: Final = 20_000
MAX_UNCOMPRESSED_BYTES: Final = 200 * 1024 * 1024
# Сколько первых строк листа просматривается в поисках заголовка таблицы.
HEADER_SCAN_ROWS: Final = 60
# Лист, который начинается с такого числа пустых строк, таблицей ВОР не считается.
MAX_LEADING_BLANK_ROWS: Final = 30
# Сколько строк может занимать составная шапка с объединёнными ячейками.
MAX_HEADER_ROWS: Final = 3
# Меньше подписанных колонок - не составная шапка, а реквизиты над таблицей.
MIN_COMPOSITE_COLUMNS: Final = 3
# Сколько уровней разделов хранится у строки; лишние верхние отбрасываются.
MAX_SECTION_DEPTH: Final = 8
# Сколько строк листа вообще просматривается: пустые «хвосты» листа не должны зацикливать разбор.
MAX_SCAN_ROWS: Final = 100_000
MAX_ZIP_ENTRIES: Final = 10_000

KindHint = Literal["masonry", "monolith"]
# Подробный вид - только у разобранной строки: в базе у `kind_hint` два значения.
ExtendedKindHint = Literal[
    "masonry",
    "monolith",
    "door",
    "lift",
    "stair",
    "slab",
    "beam",
    "finish",
    "roof",
    "waterproofing",
    "facade",
]
ColumnRole = Literal["code", "name", "unit", "quantity"]

_QUANTITY_RE: Final = re.compile(r"кол-?во|колич|кол\.|объ[её]м")
_NUMBER_RE: Final = re.compile(r"-?\d+(?:\.\d+)?")
_MAX_ABS_QUANTITY: Final = Decimal(10) ** 15

# Размеры блока «200х300х600» - не толщина: вырезаются до поиска «NNN мм».
# Старт только на границе числа (?<!\d): иначе длинные цифровые строки дают ReDoS (перебор O(n²)).
_DIMENSIONS_RE: Final = re.compile(r"(?<!\d)\d+(?:[.,]\d+)?(?:\s*[хx×*]\s*\d+(?:[.,]\d+)?)+")
# Сколько первых символов наименования анализируется на толщину; полное имя хранится как есть.
THICKNESS_HINT_MAX_CHARS: Final = 1000
_THICKNESS_RES: Final = (
    re.compile(r"толщ\w*\.?\s*[:=]?\s*(\d{2,3})(?!\d)"),
    re.compile(r"δ\s*=?\s*(\d{2,3})(?!\d)"),
    re.compile(r"(?<![\d.,])(\d{2,3})\s*мм"),
)
_MASONRY_RE: Final = re.compile(r"кладк|перегород|блок|кирпич|газобетон|\bпгп\b")
_MONOLITH_RE: Final = re.compile(
    r"монолит|железобетон|ж\s*[/.]\s*б\b|(?<!газо)(?<!пено)бетон\w*\s+(?:\w+\s+)?(?:стен|пилон|колонн)"
)


def _starts(*parts: str) -> re.Pattern[str]:
    """Начала слов нормализованного текста."""
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + ")")


# Кладка, с которой начинается работа. «Блок» сюда не входит: бывает и «блок дверной».
_MASONRY_LEAD_RE: Final = _starts(r"кладк", r"перегород", r"кирпич", r"газобетон")
_SLAB: Final = r"плит(?!к|оч)"
_STAIR_LANDING: Final = r"площад(?:к|ок)"
# При совпадении с одного места важен порядок: «двери шахты лифта» - лифт, «окраска фасада» - фасад.
_EXTENDED_KINDS: Final[tuple[tuple[ExtendedKindHint, re.Pattern[str]], ...]] = (
    ("lift", _starts(r"(?:двер|проем)\w*\W+(?:\w+\W+){0,6}лифт", r"лифт", r"подъемник")),
    ("door", _starts(r"блок\w*\W+двер", r"двер")),
    (
        "facade",
        _starts(
            r"(?:отделк|штукатур|окраск|покраск|облицов)\w*\W+(?:\w+\W+){0,3}фасад",
            r"фасад",
            r"витраж",
        ),
    ),
    ("waterproofing", _starts(r"гидроизол")),
    ("roof", _starts(r"кров(?:л|ел)")),
    (
        "stair",
        _starts(
            r"лестниц",
            rf"лестничн\w*\W+(?:марш|{_STAIR_LANDING})",
            rf"{_STAIR_LANDING}\w*\W+лестни",
            r"марш(?!рут)",
            r"ступен",
        ),
    ),
    (
        "slab",
        # Плита утеплителя - не конструкция: рядом должно стоять слово о перекрытии или бетоне.
        _starts(
            rf"(?:монолитн|железобетонн|фундаментн|ж/б)\w*\W+{_SLAB}",
            rf"{_SLAB}\w*\W+(?:\w+\W+){{0,2}}(?:перекрыт|покрыт|фундамент|монолитн|железобетон)",
            r"перекрыт",
        ),
    ),
    ("beam", _starts(r"балк(?!он)", r"балок", r"ригел")),
    (
        "finish",
        _starts(
            r"отдел(?:к|оч)",
            r"штукатур",
            r"шпатл",
            r"окраск",
            r"покраск",
            r"облицов",
            r"стяжк",
            r"обо(?:и|ев|ями)(?!\w)",
            r"плит(?:к|оч)",
            r"керамогранит",
            r"ламинат",
            r"линолеум",
            r"потол(?:к|ок)",
        ),
    ),
)

_TOTAL_COLUMN_RE: Final = re.compile(
    r"(?:(?:объем|кол-?во|количество)\s+)?(?:всего|итого|общ(?:ий|ее|ая))"
    r"(?:\s+(?:объем|кол-?во|количество))?"
)
_TOTAL_ROW_RE: Final = re.compile(r"(?:всего|итого)(?!\w)")
_SECTION_NAMED_RE: Final = re.compile(r"(под)?(?:раздел|глава)\s*№?\s*(\d+(?:\.\d+)*)")
# Номер без слова «раздел» - только с точкой или скобкой: «2 этаж» номером раздела не считается.
_SECTION_BARE_RE: Final = re.compile(r"(\d+(?:\.\d+)+)\.?(?=\s)|(\d+)[.)](?=\s|[^\W\d])")
_SECTION_CODE_RE: Final = re.compile(r"(\d+(?:\.\d+)*)\.?")


class VorParseError(Exception):
    """Файл нельзя принять как ВОР; текст безопасен для показа пользователю."""


@dataclass(frozen=True, slots=True)
class ParsedItem:
    """Строка ВОР после разбора."""

    sheet: str
    row_no: int
    code: str | None
    name: str
    unit: str | None
    quantity: Decimal | None
    section: str | None
    name_norm: str
    thickness_hint_mm: int | None
    kind_hint: KindHint | None
    # Разделы от верхнего к ближайшему. В отличие от `section` строки «Итого» сюда не попадают.
    section_path: tuple[str, ...] = ()
    extended_kind_hint: ExtendedKindHint | None = None


@dataclass(frozen=True, slots=True)
class ParsedSheet:
    """Лист с найденной таблицей: строка заголовка, колонки и строки."""

    sheet: str
    # У составной шапки - последняя её строка.
    header_row: int
    # Роль колонки -> номер колонки, с единицы.
    columns: dict[ColumnRole, int]
    items: list[ParsedItem]


@dataclass(frozen=True, slots=True)
class ParsedWorkbook:
    sheets: list[ParsedSheet]

    @property
    def items_count(self) -> int:
        return sum(len(sheet.items) for sheet in self.sheets)


@dataclass(slots=True)
class _Budget:
    """Сколько непустых строк ещё можно прочитать из книги."""

    remaining: int = MAX_ROWS

    def take(self) -> None:
        self.remaining -= 1
        if self.remaining < 0:
            raise VorParseError(f"В файле больше {MAX_ROWS} строк: разбейте ВОР на части")


# --------------------------------------------------------------------------- тексты и числа


def normalize_text(value: str) -> str:
    """Для поиска: нижний регистр, «ё» как «е», пробелы схлопнуты."""
    return " ".join(value.lower().replace("ё", "е").split())


def cell_text(value: object) -> str | None:
    """Ячейка как текст без лишних пробелов; целое число без «.0»; пусто - None."""
    if value is None:
        return None
    text = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    return " ".join(text.split()) or None


def parse_number(value: object) -> Decimal | None:
    """Количество из ячейки: число, либо текст с запятой и пробелами. Не число - None."""
    parsed: Decimal
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not isfinite(value):
            return None
        parsed = Decimal(repr(value))
    elif isinstance(value, Decimal):
        if not value.is_finite():
            return None
        parsed = value
    elif isinstance(value, str):
        compact = "".join(value.split()).replace(",", ".")
        if not _NUMBER_RE.fullmatch(compact):
            return None
        parsed = Decimal(compact)
    else:
        return None
    if abs(parsed) >= _MAX_ABS_QUANTITY:
        return None
    return round(parsed, 4)


def thickness_hint(name_norm: str) -> int | None:
    """Толщина в мм из наименования: «толщиной 100», «δ=100», «100 мм»; не нашлась - None."""
    cleaned = _DIMENSIONS_RE.sub(" ", name_norm[:THICKNESS_HINT_MAX_CHARS])
    for pattern in _THICKNESS_RES:
        found = pattern.search(cleaned)
        if found is not None:
            return int(found.group(1))
    return None


def kind_hint(name_norm: str) -> KindHint | None:
    """Вид конструкции по словам; слова обоих видов сразу - неоднозначно, подсказки нет."""
    masonry = _MASONRY_RE.search(name_norm) is not None
    monolith = _MONOLITH_RE.search(name_norm) is not None
    if masonry == monolith:
        return None
    return "masonry" if masonry else "monolith"


def extended_kind_hint(name_norm: str) -> ExtendedKindHint | None:
    """Подробный вид: решает слово, которое стоит раньше - в наименовании сначала называют работу.

    «Окраска дверей» - отделка, «дверь с отделкой» - дверь. Монолит уступает конкретному элементу
    («монолитная плита» - плита), кроме шахты лифта: её стены - монолит (ADR-0081). Нет новых слов -
    ответ `kind_hint`.
    """
    found = [
        (match.start(), kind)
        for kind, pattern in _EXTENDED_KINDS
        if (match := pattern.search(name_norm)) is not None
    ]
    if not found:
        return kind_hint(name_norm)
    start, kind = min(found, key=lambda entry: entry[0])
    masonry = _MASONRY_LEAD_RE.search(name_norm)
    if masonry is not None and masonry.start() < start:
        return "masonry"
    if kind == "lift":
        monolith = _MONOLITH_RE.search(name_norm)
        if monolith is not None and monolith.start() < start:
            return "monolith"
    return kind


# --------------------------------------------------------------------------- заголовок таблицы


type _Captions = Sequence[str | None]
type _Header = tuple[int, dict[ColumnRole, int]]


def _role_of(header: str) -> ColumnRole | None:
    if _QUANTITY_RE.search(header):
        return "quantity"
    if header.startswith("ед"):
        return "unit"
    if header.startswith(("№", "шифр", "код")) or "п/п" in header:
        return "code"
    if "наименован" in header or "работ" in header:
        return "name"
    return None


def _captions(row: Sequence[object]) -> list[str | None]:
    texts = map(cell_text, row)
    return [None if text is None else normalize_text(text) for text in texts]


def _filled(captions: _Captions) -> int:
    return sum(text is not None for text in captions)


def _is_caption_row(captions: _Captions) -> bool:
    """Непустая строка без чисел: продолжением шапки не может быть строка с данными."""
    texts = [text for text in captions if text is not None]
    return bool(texts) and all(parse_number(text) is None for text in texts)


def _roles(captions: _Captions) -> dict[ColumnRole, int]:
    """Роль колонки - по первой подходящей ячейке."""
    columns: dict[ColumnRole, int] = {}
    for position, text in enumerate(captions, start=1):
        role = None if text is None else _role_of(text)
        if role is not None and role not in columns:
            columns[role] = position
    return columns


def _is_complete(columns: dict[ColumnRole, int]) -> bool:
    return "name" in columns and "quantity" in columns


def _pad(captions: _Captions, width: int) -> list[str | None]:
    return [*captions, *([None] * (width - len(captions)))]


def _merge_captions(upper: _Captions, lower: _Captions) -> list[str | None]:
    """Подписи двух строк шапки по колонкам.

    Объединённая ячейка читается как значение в левой колонке и пустые правее, поэтому верхняя
    подпись продолжается вправо до следующей - но только над колонками, где есть нижняя.
    """
    width = max(len(upper), len(lower))
    merged: list[str | None] = []
    group: str | None = None
    for above, below in zip(_pad(upper, width), _pad(lower, width), strict=True):
        group = above if above is not None else group
        if below is None:
            merged.append(above)
        else:
            merged.append(below if group is None else f"{group} {below}")
    return merged


def _composite_roles(upper: _Captions, lower: _Captions) -> dict[ColumnRole, int]:
    """Роли по двум строкам: сначала по своей подписи колонки, затем по подписи вместе с группой."""
    merged = _merge_captions(upper, lower)
    below = _pad(lower, len(merged))
    columns = _roles(
        [own if own is not None else text for own, text in zip(below, merged, strict=True)]
    )
    taken = set(columns.values())
    rest = [None if at in taken else text for at, text in enumerate(merged, start=1)]
    for role, position in _roles(rest).items():
        columns.setdefault(role, position)
    for position, (own, text) in enumerate(zip(below, merged, strict=True), start=1):
        if own is None or text is None or not _TOTAL_COLUMN_RE.fullmatch(own):
            continue
        if _role_of(text) == "quantity":
            columns["quantity"] = position
            break
    return columns


def _with_subheader(
    rows: Sequence[_Captions], index: int, columns: dict[ColumnRole, int]
) -> _Header:
    """Полная строка шапки и, если есть, строка подписей под её объединёнными ячейками."""
    header: _Header = (index + 1, columns)
    upper = rows[index]
    lower = rows[index + 1] if index + 1 < len(rows) else []
    if not _is_caption_row(lower):
        return header
    own = _roles(lower)
    if _is_complete(own) and _filled(lower) > _filled(upper):
        # Сверху только названия групп: «Работы», «Объём».
        return index + 2, own
    quantity = columns["quantity"]
    other = {position for role, position in columns.items() if role != "quantity"}
    if any(
        text is not None and (position < quantity or position in other)
        for position, text in enumerate(lower, start=1)
    ):
        # Заголовок раздела или строка таблицы, а не подписи под «Количеством».
        return header
    below: dict[int, str] = {}
    for position in range(quantity, len(lower) + 1):
        if position > quantity and position <= len(upper) and upper[position - 1] is not None:
            break
        text = lower[position - 1]
        if text is not None:
            below[position] = text
    unit = next((at for at, text in below.items() if _role_of(text) == "unit"), None)
    values = {at: text for at, text in below.items() if at != unit}
    if not values:
        return header
    total = next((at for at, text in values.items() if _TOTAL_COLUMN_RE.fullmatch(text)), None)
    exact = next((at for at, text in values.items() if _role_of(text) == "quantity"), None)
    refined = dict(columns)
    refined["quantity"] = total or exact or next(iter(values))
    if unit is not None:
        refined.setdefault("unit", unit)
    return index + 2, refined


def _composite_header(rows: Sequence[_Captions], index: int, depth: int) -> _Header | None:
    """Шапка ровно из `depth` строк, начиная с `index`; ни одна из них сама по себе не полная."""
    if index + depth > len(rows) or _filled(rows[index]) < 2:
        return None
    lines = rows[index : index + depth]
    if not all(_is_caption_row(line) for line in lines):
        return None
    upper: _Captions = lines[0]
    for line in lines[1:-1]:
        upper = _merge_captions(upper, line)
    columns = _composite_roles(upper, lines[-1])
    if not _is_complete(columns):
        return None
    if _filled(_merge_captions(upper, lines[-1])) < MIN_COMPOSITE_COLUMNS:
        return None
    return index + depth, columns


def find_header(
    rows: Sequence[Sequence[object]], header_scan_rows: int = HEADER_SCAN_ROWS
) -> tuple[int, dict[ColumnRole, int]] | None:
    """Строка заголовка среди первых строк листа: (номер строки с единицы, роль -> колонка).

    Заголовком считается строка, где есть и наименование, и количество; единица и шифр
    необязательны. Составная шапка ищется, только когда такой строки нет, и номер у неё -
    последней строки. Начинаться шапка должна в первых `header_scan_rows` строках.
    """
    captions = [_captions(row) for row in rows[: header_scan_rows + MAX_HEADER_ROWS - 1]]
    if not any(_filled(row) for row in captions[:MAX_LEADING_BLANK_ROWS]):
        return None
    starts = range(min(header_scan_rows, len(captions)))
    for index in starts:
        columns = _roles(captions[index])
        if _is_complete(columns):
            return _with_subheader(captions, index, columns)
    for depth in range(2, MAX_HEADER_ROWS + 1):
        for index in starts:
            header = _composite_header(captions, index, depth)
            if header is not None:
                return header
    return None


# --------------------------------------------------------------------------- разделы


def _section_level(heading: str, code: str | None) -> int | None:
    """Уровень раздела по номеру: «Раздел 1» - 1, «1.2 Стены» - 2; номера нет - None."""
    text = normalize_text(heading)
    named = _SECTION_NAMED_RE.match(text)
    if named is not None:
        level = named.group(2).count(".") + 1
        return max(level, 2) if named.group(1) else level
    bare = _SECTION_BARE_RE.match(text)
    if bare is not None:
        return (bare.group(1) or bare.group(2)).count(".") + 1
    numbered = None if code is None else _SECTION_CODE_RE.fullmatch(code)
    return None if numbered is None else numbered.group(1).count(".") + 1


@dataclass(slots=True)
class _Sections:
    """Путь разделов. Уровень даёт номер, а без номера - заголовки подряд: второй внутри первого."""

    path: tuple[str, ...] = ()
    _numbered: list[tuple[int, str]] = field(default_factory=list)
    _plain: list[str] = field(default_factory=list)
    # Заголовки без номера, между которыми не было строк таблицы.
    _run: list[str] = field(default_factory=list)

    def item(self) -> None:
        self._run = []

    def heading(self, text: str, code: str | None = None) -> None:
        if _TOTAL_ROW_RE.match(normalize_text(text)):
            return
        level = _section_level(text, code)
        if level is None:
            self._run = [*self._run, text][-MAX_SECTION_DEPTH:]
            self._plain = self._run if len(self._run) > 1 else [*self._plain[:-1], text]
        else:
            while self._numbered and self._numbered[-1][0] >= level:
                self._numbered.pop()
            self._numbered.append((level, text))
            self._plain, self._run = [], []
        names = [name for _level, name in self._numbered[-MAX_SECTION_DEPTH:]]
        self.path = tuple([*names, *self._plain][-MAX_SECTION_DEPTH:])


# --------------------------------------------------------------------------- разбор листа


def _at(row: Sequence[object], column: int | None) -> object:
    if column is None or column > len(row):
        return None
    return row[column - 1]


def _parse_body(
    sheet: str,
    header_row: int,
    columns: dict[ColumnRole, int],
    rows: Iterable[Sequence[object]],
    budget: _Budget,
) -> list[ParsedItem]:
    """Строки под заголовком; `rows` начинается со строки с номером `header_row + 1`."""
    items: list[ParsedItem] = []
    section: str | None = None
    sections = _Sections()
    for row_no, row in enumerate(rows, start=header_row + 1):
        if all(cell_text(value) is None for value in row):
            continue
        budget.take()
        name = cell_text(_at(row, columns.get("name")))
        unit = cell_text(_at(row, columns.get("unit")))
        quantity = parse_number(_at(row, columns.get("quantity")))
        if name is None and quantity is None and unit is None:
            # Заголовок раздела часто стоит в объединённой ячейке не под «Наименованием».
            heading = next((text for text in map(cell_text, row) if text is not None), None)
            if heading is not None and any(char.isalpha() for char in heading):
                section = heading
                sections.heading(heading)
            continue
        if name is None or name.isdigit():
            # Нет наименования (итоги, подписи) или строка нумерации колонок «1 2 3 4».
            continue
        code = cell_text(_at(row, columns.get("code")))
        if quantity is None and unit is None:
            # Без количества и единицы, но с текстом - заголовок раздела.
            section = name
            sections.heading(name, code)
            continue
        name_norm = normalize_text(name)
        sections.item()
        items.append(
            ParsedItem(
                sheet=sheet[:255],
                row_no=row_no,
                code=code[:128] if code else None,
                name=name,
                unit=unit[:64] if unit else None,
                quantity=quantity,
                section=section,
                name_norm=name_norm,
                thickness_hint_mm=thickness_hint(name_norm),
                kind_hint=kind_hint(name_norm),
                section_path=sections.path,
                extended_kind_hint=extended_kind_hint(name_norm),
            )
        )
    return items


def parse_sheet(
    sheet: str,
    rows: Iterable[Sequence[object]],
    budget: _Budget | None = None,
    *,
    header_scan_rows: int = HEADER_SCAN_ROWS,
) -> ParsedSheet | None:
    """Таблица листа или None, если заголовок среди первых строк не найден."""
    iterator = iter(rows)
    # Составная шапка может начаться в последней просматриваемой строке.
    head = list(islice(iterator, header_scan_rows + MAX_HEADER_ROWS - 1))
    header = find_header(head, header_scan_rows)
    if header is None:
        return None
    header_row, columns = header
    body = chain(head[header_row:], iterator)
    items = _parse_body(sheet, header_row, columns, body, budget or _Budget())
    return ParsedSheet(sheet=sheet, header_row=header_row, columns=columns, items=items)


# --------------------------------------------------------------------------- книга


def check_archive(source: IO[bytes]) -> None:
    """Суммарный несжатый размер архива и число частей - до того, как книгу откроет openpyxl."""
    try:
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
    except zipfile.BadZipFile as error:
        raise VorParseError("Файл не является книгой XLSX") from error
    if len(entries) > MAX_ZIP_ENTRIES:
        raise VorParseError("Архив XLSX содержит слишком много частей")
    if sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_BYTES:
        raise VorParseError(
            f"Содержимое XLSX после распаковки больше {MAX_UNCOMPRESSED_BYTES // (1024 * 1024)} МБ"
        )
    source.seek(0)


def parse_workbook(
    source: IO[bytes], *, header_scan_rows: int = HEADER_SCAN_ROWS
) -> ParsedWorkbook:
    """Разбирает книгу: все видимые листы, на которых нашлась таблица ВОР.

    `source` - файл с указателем в начале; `header_scan_rows` - в скольких первых строках листа
    ищется шапка. Ошибки формата и лимитов - `VorParseError`.
    """
    check_archive(source)
    budget = _Budget()
    sheets: list[ParsedSheet] = []
    try:
        workbook = load_workbook(source, read_only=True, data_only=True, keep_links=False)
    except (
        zipfile.BadZipFile,
        InvalidFileException,
        KeyError,
        ValueError,
        OSError,
        SyntaxError,
        TypeError,
        AttributeError,
        IndexError,
    ) as error:
        raise VorParseError("Файл не читается как книга XLSX") from error
    try:
        for worksheet in workbook.worksheets:
            if worksheet.sheet_state != "visible":
                continue
            rows = worksheet.iter_rows(values_only=True, max_row=MAX_SCAN_ROWS)
            parsed = parse_sheet(worksheet.title, rows, budget, header_scan_rows=header_scan_rows)
            if parsed is not None:
                sheets.append(parsed)
    except (
        zipfile.BadZipFile,
        KeyError,
        ValueError,
        OSError,
        SyntaxError,
        TypeError,
        AttributeError,
        IndexError,
    ) as error:
        raise VorParseError("Файл повреждён: листы книги не читаются") from error
    finally:
        workbook.close()
    if not sheets:
        raise VorParseError(
            "Не найдена строка заголовка таблицы ВОР: в первых "
            f"{header_scan_rows} строках листа нужны колонки «Наименование» и «Количество»"
        )
    if sum(len(sheet.items) for sheet in sheets) == 0:
        raise VorParseError("Под заголовком таблицы нет строк с наименованием и количеством")
    return ParsedWorkbook(sheets=sheets)
