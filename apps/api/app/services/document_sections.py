"""Классификация документов по разделам проектной документации и участие в расчёте.

Порт правил из `apps/web/src/lib/documentSections.ts`, чтобы сервер и клиент одинаково
отделяли документы расчёта (АР, КР, ИОС1–ИОС7, ВОР/таблицы, BIM/IFC) от прочих
(ПЗ, ИРД, изыскания, ПЗУ, ПОС, ООС, ПБ, ОДИ, ЭЭ, сметы, прочее, пакеты распознавания).
"""

from __future__ import annotations

import re
from typing import Final, Literal

from app.domain import DocumentKind

SectionId = Literal[
    "general",
    "surveys",
    "ar",
    "kr",
    "ios1",
    "ios2",
    "ios3",
    "ios4",
    "ios5",
    "ios6",
    "ios7",
    "pzu",
    "pos",
    "oos",
    "pb",
    "odi",
    "ee",
    "sm",
    "tables",
    "bim",
    "other",
    "packages",
]

CALC_SECTIONS: Final[frozenset[SectionId]] = frozenset(
    {
        "ar",
        "kr",
        "ios1",
        "ios2",
        "ios3",
        "ios4",
        "ios5",
        "ios6",
        "ios7",
        "tables",
        "bim",
    }
)

_CODE_SECTIONS: Final[dict[str, SectionId]] = {
    "АР": "ar",
    "КР": "kr",
    "КЖ": "kr",
    "КМ": "kr",
    "ЭОМ": "ios1",
    "ЭС": "ios1",
    "ЭО": "ios1",
    "ЭМ": "ios1",
    "ВК": "ios2",
    "В": "ios2",
    "К": "ios3",
    "ОВ": "ios4",
    "ОВИК": "ios4",
    "СС": "ios5",
    "ТХ": "ios6",
    "ГС": "ios7",
    "ПЗУ": "pzu",
    "ГП": "pzu",
    "ПОС": "pos",
    "ООС": "oos",
    "ПБ": "pb",
    "МПБ": "pb",
    "ОДИ": "odi",
    "ЭЭ": "ee",
    "ЭЭФ": "ee",
    "СМ": "sm",
    "ПЗ": "general",
    "СП": "general",
    "ИРД": "general",
    "ИГДИ": "surveys",
    "ИГИ": "surveys",
    "ИЭИ": "surveys",
    "ИГМИ": "surveys",
}

_IOS_SECTIONS: Final[dict[str, SectionId]] = {
    "1": "ios1",
    "2": "ios2",
    "3": "ios3",
    "4": "ios4",
    "5": "ios5",
    "6": "ios6",
    "7": "ios7",
}

_STAGE_MARKS: Final[frozenset[str]] = frozenset({"П", "ПД", "Р", "РД"})

_BIM_KINDS: Final[frozenset[DocumentKind]] = frozenset(
    {DocumentKind.REVIT, DocumentKind.NAVISWORKS, DocumentKind.IFC}
)
_BIM_EXTENSIONS: Final[frozenset[str]] = frozenset({"rvt", "ifc", "nwd", "nwc"})
_TABLE_EXTENSIONS: Final[frozenset[str]] = frozenset({"xlsx", "xls", "csv"})

_LATIN_TO_CYRILLIC: Final[dict[str, str]] = {
    "A": "А",
    "B": "В",
    "C": "С",
    "E": "Е",
    "H": "Н",
    "K": "К",
    "M": "М",
    "O": "О",
    "P": "Р",
    "T": "Т",
    "X": "Х",
}

_TOKEN: Final = re.compile(r"(?<![^\W_])([^\W\d_]{1,4})(\d+(?:\.\d+)*)?(?![^\W_])")
_EXTENSION: Final = re.compile(r"\.([A-Za-z0-9]{2,5})$")
_VOR: Final = re.compile(r"(?<![^\W\d_])вор(?![^\W\d_])|смет|ведомост", re.IGNORECASE)


def _normalize_letters(letters: str) -> str:
    return "".join(_LATIN_TO_CYRILLIC.get(char, char) for char in letters.upper())


def file_extension(name: str) -> str:
    match = _EXTENSION.search(name)
    return match.group(1).lower() if match else ""


def base_name(name: str) -> str:
    return _EXTENSION.sub("", name)


def is_recognized_package(name: str, kind: DocumentKind) -> bool:
    return kind is DocumentKind.RECOGNIZED_PACKAGE or file_extension(name) == "zip"


def _token_section(letters: str, number: str) -> SectionId | None:
    if letters == "ИОС":
        return _IOS_SECTIONS.get(number[:1])
    return _CODE_SECTIONS.get(letters)


def _tokens(stem: str) -> list[tuple[str, str]]:
    return [
        (_normalize_letters(match.group(1)), match.group(2) or "")
        for match in _TOKEN.finditer(stem)
    ]


_TEXT_VOLUME = re.compile(
    r"(?<![а-яёa-z])(?:р?пз|рр)(?![а-яёa-z])|пояснительн\w*[\s_]+записк|узлы[\s_]+и[\s_]+детали",
    re.I,
)


def is_text_volume(name: str) -> bool:
    """Записки, расчёты и альбомы узлов исключаем из быстрого запуска модели."""
    return bool(_TEXT_VOLUME.search(name))


def is_monolith_volume(name: str) -> bool:
    """Для автозапуска нужен однозначный шифр КР или КЖ. КМ тоже в разделе КР, но это металл."""
    if is_text_volume(name) or document_section(name, DocumentKind.PDF) != "kr":
        return False
    # В графической части суффикс «ГЧ.К1» задаёт корпус. Самостоятельный
    # код К1 в смешанном томе может обозначать инженерную сеть.
    stem = re.sub(r"(?<=ГЧ)[._ -]+К[0-9]+$", "", base_name(name), flags=re.IGNORECASE)
    return all(
        letters in {"КР", "КЖ"}
        for letters, number in _tokens(stem)
        if _token_section(letters, number) is not None
    )


def document_section(name: str, kind: DocumentKind) -> SectionId:
    """Раздел документа по имени и виду."""
    if is_recognized_package(name, kind):
        return "packages"
    extension = file_extension(name)
    if kind in _BIM_KINDS or extension in _BIM_EXTENSIONS:
        return "bim"
    stem = base_name(name)
    if extension in _TABLE_EXTENSIONS or _VOR.search(stem):
        return "tables"

    found = _tokens(stem)
    stage = next(
        (
            idx
            for idx, (letters, number) in enumerate(found)
            if number == "" and letters in _STAGE_MARKS
        ),
        -1,
    )
    # «К1», «К5» — номер корпуса, а не канализация; шифром «К» с номером считается только
    # сразу после знака стадии («Дом-РД-К1»).
    codes = [
        (idx, letters, number)
        for idx, (letters, number) in enumerate(found)
        if letters != "К" or number == "" or (stage >= 0 and idx == stage + 1)
    ]
    after_stage = [code for code in codes if stage >= 0 and code[0] > stage]

    for _, letters, number in [*after_stage, *codes]:
        section = _token_section(letters, number)
        if section is not None:
            return section
    return "other"


def default_include_in_calc(name: str, kind: DocumentKind) -> bool:
    """Включён ли документ в расчёт по умолчанию (до ручной перекидки)."""
    return not is_recognized_package(name, kind) and document_section(name, kind) in CALC_SECTIONS


def effective_include_in_calc(name: str, kind: DocumentKind, override: bool | None) -> bool:
    """Итоговое участие документа в расчёте: ручной выбор приоритетнее автоопределения."""
    return override if override is not None else default_include_in_calc(name, kind)
