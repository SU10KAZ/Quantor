"""К какому этажу и секции относит лист КР его подпись: заголовок вида, листа, штамп и паспорт.

Геометрии здесь нет. `floors` - номера, названные прямо; `hints` - все, к которым лист может
относиться: по ним решается, не свой ли это лист остался непрочитанным.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.services.cad_site_passport import floors as strict_floors
from app.services.consistency.sheet_levels import parse_level

TECHNICAL: Final = "технический этаж"
ROOF: Final = "кровля"
# Уровни, у которых номера этажа не бывает. Подвал, паркинг и стилобат сюда не входят: это этажи.
_SPECIAL: Final = (
    (re.compile(r"(?<!\w)тех(?:\.|н|п|э|\s)", re.I), TECHNICAL),
    (re.compile(r"антресол", re.I), "антресоль"),
    (re.compile(r"чердак", re.I), "чердак"),
    (re.compile(r"кровл|покрыти", re.I), ROOF),
)
# «С4-С5», «С8-9-10», «секция 3», «секции 1, 2». Кириллическую С движок и люди путают с латинской.
_LIST: Final = (
    r"(\d{1,2}(?:\s*(?:[-–—,;]|и)\s*(?:[СC]\s?)?\d{1,2})*)(?!\d|[A-Za-zА-Яа-яЁё/]|[.,]\d)"
)
_SECTIONS: Final = (
    re.compile(rf"(?<![\w.,/+-])[СC]{_LIST}"),
    re.compile(rf"(?<!\w)сек(?:ци\w*|\.)\s*№?\s*(?:[СC]\s?)?{_LIST}", re.I),
)
_OVER: Final = re.compile(r"(?<!\w)над\s+[+−-]?\d", re.I)
# Длиннее диапазон секций не бывает: это уже не номера секций.
_MAX_SPAN: Final = 30


@dataclass(frozen=True, slots=True)
class Identity:
    floors: tuple[int, ...] = ()
    hints: tuple[int, ...] = ()
    sections: frozenset[int] = frozenset()
    special: str | None = None


def _listed(text: str) -> frozenset[int]:
    """Номера из списка: тире - диапазон, запятая и «и» - перечисление."""
    found: set[int] = set()
    last: int | None = None
    through = False
    for token in re.findall(r"\d+|[-–—]", text):
        if not token.isdigit():
            through = True
            continue
        number = int(token)
        if through and last is not None and 0 < number - last <= _MAX_SPAN:
            found.update(range(last, number))
        found.add(number)
        last, through = number, False
    return frozenset(found)


def sections(text: str | None) -> frozenset[int]:
    """Номера секций, названные в подписи."""
    rows = [_listed(m.group(1)) for own in _SECTIONS for m in own.finditer(text or "")]
    return frozenset().union(*rows)


def section_field(text: str | None) -> frozenset[int]:
    """Номера секций из поля «секция»: «1-2», «8,9,10», «С4-С5»; не номера - пусто."""
    if text is None or re.fullmatch(r"[\dСC\s,;и–—-]+", text.strip()) is None:
        return sections(text)
    return _listed(text)


def special_level(text: str | None) -> str | None:
    return next((name for own, name in _SPECIAL if text and own.search(text)), None)


def _numbers(title: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Номера, названные прямо, и все возможные. «Над 5 этажом» номера листу не даёт."""
    named = tuple(strict_floors(title))
    level = parse_level(title)
    if level is None or level.ordinal_from is None or level.ordinal_to is None:
        return named, named
    if _OVER.search(title):
        return (), ()
    wide = range(level.ordinal_from, level.ordinal_to + 1)
    if not named and not re.search(r"\d", level.snippet):
        # «Подвал», «минус первый этаж»: номер назван словом.
        named = tuple(wide)
    return named, tuple(sorted({*named, *wide}))


def identify(
    own: str | None,
    others: Sequence[str | None] = (),
    ordinals: tuple[int, int] | None = None,
    section: str | None = None,
    *,
    sole: bool = True,
) -> Identity:
    """Подпись самого вида главнее; молчит - берутся лист, штамп и паспорт (`others`, `ordinals` -
    этажи паспорта, `section` - его секция). Вид на листе не один (`sole`) - номер с подписи листа
    только возможный."""
    floors, hints = _numbers(own) if own else ((), ())
    special = None if hints else special_level(own)
    if not hints and special is None:
        rows = [_numbers(title) for title in others if title]
        named = {numbers for numbers, _wide in rows if numbers}
        # Прямым номер считается, только если подписи между собой не спорят.
        floors = named.pop() if sole and len(named) == 1 else ()
        wide = {number for _named, numbers in rows for number in numbers}
        if ordinals is not None and 0 <= ordinals[1] - ordinals[0] <= _MAX_SPAN * 2:
            wide.update(range(ordinals[0], ordinals[1] + 1))
        hints = tuple(sorted(wide))
        if not hints:
            special = next((found for t in others if (found := special_level(t))), None)
    listed = sections(own) or frozenset().union(
        *(sections(title) for title in others), section_field(section)
    )
    return Identity(floors, hints, listed, special)
