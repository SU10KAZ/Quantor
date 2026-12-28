"""Слова подсказок ВОР для гидроизоляции: кровля, мокрые помещения, подземная часть (ADR-0072).

«Гидроизоляция» есть во всех трёх, поэтому к общему слову добавлены свои и чужие. Чужое слово балл
понижает, а не исключает строку: связь ставит человек, и строка с обоими словами не должна пропасть.
Без моделей и без базы.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from app.contracts.vor_fill import VorQuantityUnit

SCORE_BOOST: Final = 2
# Чужая строка с подходящей единицей - ниже нейтральной без неё (слово 4, единица 3).
SCORE_FOREIGN: Final = -4


def _words(*parts: str) -> re.Pattern[str]:
    """Начала слов в `name_norm` (нижний регистр, «ё» как «е»): «душ», но не «воздушный»."""
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + ")")


_ROOF: Final = (r"кров(?:л|ел)",)
_WET: Final = (r"сан(?:итарн\w*)?\.?[\s-]*уз", r"с/у(?!\w)", r"мокр")
_GROUND: Final = (r"фундамент", r"подземн")
_PIT: Final = r"приям(?:к|ок)"


@dataclass(frozen=True, slots=True)
class SuggestRule:
    # Нужно хотя бы одно: по этим подстрокам строки выбираются из базы.
    any: tuple[str, ...]
    boost: re.Pattern[str]
    foreign: re.Pattern[str]
    units: tuple[VorQuantityUnit, ...]

    def adjustment(self, name_norm: str) -> int:
        """Поправка к баллу строки: свои слова повышают, чужие понижают, каждые - один раз."""
        score = SCORE_BOOST if self.boost.search(name_norm) else 0
        return score + (SCORE_FOREIGN if self.foreign.search(name_norm) else 0)


# Ключ - первая часть ключа группы.
RULES: Final[Mapping[str, SuggestRule]] = {
    "roof": SuggestRule(
        any=("кровл", "кровел", "гидроизол", "утеплител", "пароизол", "мембран"),
        # «Ковёр» и «ковра», но не «ковролин» и «коврик».
        boost=_words(*_ROOF, r"ков(?:ер|р(?:а|у|е|ом))(?!\w)", r"рулон"),
        foreign=_words(*_WET, *_GROUND),
        units=("m2", "m3"),
    ),
    "wet": SuggestRule(
        any=("гидроизол",),
        boost=_words(*_WET, r"ванн", r"душ", r"помещен", r"обмазоч"),
        foreign=_words(*_ROOF, *_GROUND, _PIT),
        units=("m2",),
    ),
    "underground": SuggestRule(
        any=("гидроизол",),
        # «Плита» и «плиты», но не «плитка».
        boost=_words(*_GROUND, r"стен", r"плит(?!к|оч)", _PIT, r"деформац"),
        foreign=_words(*_ROOF, *_WET),
        units=("m2",),
    ),
}


def rule_for(key: str) -> SuggestRule | None:
    head, separator, _rest = key.partition("|")
    return RULES.get(head) if separator else None
