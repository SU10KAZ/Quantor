"""Слова подсказок ВОР: кровля и гидроизоляция (ADR-0072), монолит КР, двери, лифты, лестницы и
заполнение под окнами (ADR-0081).

«Гидроизоляция» есть и в кровле, и в мокрых помещениях, и в подземной части, а «дверь» - и в обычной
двери, и в лифтовой, поэтому к общему слову добавлены свои и чужие. Чужое слово балл понижает, а не
исключает строку: связь ставит человек, и строка с обоими словами не должна пропасть.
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


def _near(first: str, second: str, gap: int) -> str:
    """Слово на `first`, за ним слово на `second`; между ними не больше `gap` слов."""
    return rf"{first}\w*\W+(?:\w+\W+){{0,{gap}}}{second}"


_ROOF: Final = (r"кров(?:л|ел)",)
_WET: Final = (r"сан(?:итарн\w*)?\.?[\s-]*уз", r"с/у(?!\w)", r"мокр")
_GROUND: Final = (r"фундамент", r"подземн")
_PIT: Final = r"приям(?:к|ок)"
# «Двери шахты лифта», «проём пассажирского лифта».
_OPENING_OF_LIFT: Final = _near(r"(?:двер|проем)", r"лифт", 6)
_LANDING: Final = r"площад(?:к|ок)"
_LANDING_OF_STAIR: Final = (
    rf"лестничн\w*\W+{_LANDING}",
    rf"{_LANDING}\w*\W+лестни",
    _near(r"межэтажн", _LANDING, 1),
)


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


_KR_MONOLITH: Final = SuggestRule(
    # «Плита» и «балка» целиком: «плитк» и «балкон» в выборку не нужны.
    any=(
        "бетон",
        "ж/б",
        "ж.б",
        "монолит",
        "перекрыт",
        "плита",
        "плиты",
        "плиту",
        "балка",
        "балки",
        "балок",
        "пилон",
        "колонн",
        "капител",
        "утолщен",
    ),
    boost=_words(
        r"бетон",
        r"железобетон",
        r"ж\s?[/.]\s?б(?!\w)",
        r"монолит",
        r"перекрыт",
        r"плит(?!к|оч)",
        r"балк(?!он)",
        r"балок",
        r"пилон",
        r"колонн",
        r"капител",
        r"утолщен",
    ),
    # Опалубка и арматура называют ту же конструкцию, но это не её бетон.
    foreign=_words(r"опалуб", r"арматур", r"армир"),
    units=("m3",),
)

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
    # Ключи монолита КР начинаются с `kr|`, вид объекта называется `kr_monolith`.
    "kr": _KR_MONOLITH,
    "kr_monolith": _KR_MONOLITH,
    "door": SuggestRule(
        any=("двер",),
        boost=_words(r"двер"),
        foreign=_words(r"лифт", r"шахт"),
        units=("pcs",),
    ),
    "lift_door": SuggestRule(
        # Обычные двери остаются в списке, но ниже: в ВОР лифтовые бывают не выделены.
        any=("двер", "лифт"),
        boost=_words(
            _OPENING_OF_LIFT,
            _near(r"лифт", r"(?:двер|проем)", 3),
            _near(r"шахт", r"лифт", 2),
        ),
        foreign=_words(r"кладк", r"бетонирован", r"опалуб", r"арматур"),
        units=("pcs",),
    ),
    "lift_shaft": SuggestRule(
        any=("лифт", "кабин", "подъемник"),
        boost=_words(r"лифт", r"кабин", r"подъемник"),
        # Стены шахты уже учтены в монолите и кладке (ADR-0081), двери - в `lift_door`.
        foreign=_words(r"кладк", r"бетон", r"железобетон", r"душев", _OPENING_OF_LIFT),
        units=("pcs", "m"),
    ),
    "stair_flight": SuggestRule(
        any=("марш", "лестничн", "лестниц", "ступен"),
        boost=_words(r"марш(?!рут)", r"лестни[чц]", r"ступен"),
        foreign=_words(_near(r"плит", r"перекрыт", 2), *_LANDING_OF_STAIR),
        units=("m3", "pcs"),
    ),
    "stair_landing": SuggestRule(
        any=("площадк", "площадок"),
        boost=_words(*_LANDING_OF_STAIR),
        foreign=_words(r"марш(?!рут)", *_ROOF),
        units=("m3", "m2"),
    ),
    "infill": SuggestRule(
        any=("заполнен", "подоконн", "парапет"),
        boost=_words(r"заполнен", r"подоконн", r"парапет"),
        # «Заполнение дверных проёмов» и «заполнение швов» - не участок под окном.
        foreign=_words(r"двер", r"шв(?:ы|ов|ам)", r"шов(?!\w)"),
        units=("m2", "m", "pcs"),
    ),
}


def rule_for(key: str) -> SuggestRule | None:
    head, separator, rest = key.partition("|")
    if not separator:
        return None
    if head == "door" and rest.startswith("|"):
        # Дверь без типа (`door||900x2100`) подсказывает `vor_fill` по своим словам.
        return None
    return RULES.get(head)
