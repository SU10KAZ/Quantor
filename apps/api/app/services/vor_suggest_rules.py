"""Слова подсказок ВОР: кровля и гидроизоляция (ADR-0072), монолит КР, двери, лифты, лестницы и
заполнение под окнами (ADR-0081).

«Гидроизоляция» есть и в кровле, и в мокрых помещениях, и в подземной части, а «дверь» - и в обычной
двери, и в лифтовой, поэтому к общему слову добавлены свои и чужие. Чужое слово балл понижает, а не
исключает строку: связь ставит человек, и строка с обоими словами не должна пропасть.
Ключи, заголовки групп и единицы общие для сверки и подсказок.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_constructions import (
    CadConstructionGroupRead,
    CadGroupElement,
    CadOpeningRead,
)
from app.contracts.cad_finishes import FinishSurface
from app.contracts.cad_vor import EXTENDED_GROUP_PREFIXES, MAX_SUGGESTIONS, CadVorSuggestionRead
from app.models import CadVorItem
from app.services import cad_vor as vor_service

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


def facade_key(sub_kind: str, *identity: str) -> str:
    parts = [" ".join(s.casefold().split()) for s in identity]
    digest = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:16]
    return f"facade|{sub_kind}|{digest}"


def rule_for(key: str) -> SuggestRule | None:
    head, separator, rest = key.partition("|")
    if not separator:
        return None
    if head == "door" and rest.startswith("|"):
        # Дверь без типа (`door||900x2100`) подсказывает `vor_fill` по своим словам.
        return None
    if head == "facade":
        kind, _, digest = rest.partition("|")
        if not digest:
            return None
        if key == facade_key("opening", "reveals"):
            return _facade(("m", "m2"), "откос")
        if key == facade_key("opening", "drip"):
            return _facade(("m",), "отлив")
        return _FACADE_RULES.get(kind)
    return RULES.get(head)


_NEVER = re.compile(r"(?!)")


def _facade(units: tuple[VorQuantityUnit, ...], *words: str) -> SuggestRule:
    return SuggestRule(words, _words(*words), _NEVER, units)


_FACADE_RULES: Final = {
    "cladding": _facade(
        ("m2",),
        "фасад",
        "нвф",
        "вентфасад",
        "сфтк",
        "керамогранит",
        "фиброцемент",
        "облицов",
        "кирпич",
    ),
    "plinth": _facade(("m2",), "цокол", "отмостк"),
    "opening": _facade(("pcs", "m2", "m"), "окн", "окон", "остеклен", "откос", "отлив", "двер"),
    "curtain_wall": _facade(("m2", "m"), "витраж", "остеклен", "импост", "ригел"),
    "band": _facade(("m", "m2"), "поясок", "пояск", "карниз", "парапет"),
    "balcony": _facade(("m", "m2"), "лоджи", "балкон", "огражден"),
}


KIND_LABELS: Final[Mapping[str, str]] = {
    "masonry": "Кладка",
    "monolith_wall": "Монолитная стена",
    "monolith_pylon": "Пилон",
    "monolith_column": "Колонна",
    "frame_partition": "Каркасная перегородка",
    "floor_slab": "Плита перекрытия",
}
MATERIAL_LABELS: Final[Mapping[str, str]] = {
    "aerated_concrete": "газобетон",
    "expanded_clay_block": "керамзитобетонный блок",
    "ceramic_block": "керамический блок",
    "brick_solid": "кирпич полнотелый",
    "brick_hollow": "кирпич пустотелый",
    "silicate_block": "силикатный блок",
    "gypsum_tongue_groove": "пазогребневая плита",
    "monolith_concrete": "монолитный железобетон",
    "other": "другой материал",
}
SURFACE_LABELS: Final[Mapping[str, str]] = {"floor": "Пол", "walls": "Стены", "ceiling": "Потолок"}

_UNITS: Final[Mapping[str, VorQuantityUnit]] = {
    "m2": "m2",
    "m": "m",
    "pcs": "pcs",
    "м3": "m3",
    "мкуб": "m3",
    "кубм": "m3",
    "куб": "m3",
    "м2": "m2",
    "мкв": "m2",
    "квм": "m2",
    "кв": "m2",
    "м": "m",
    "мп": "m",
    "погм": "m",
    "пм": "m",
    "шт": "pcs",
    "штук": "pcs",
    "штука": "pcs",
}
_UNIT_NOISE: Final = re.compile(r"[\s.,/]")

DOOR_WORDS: Final = ("двер",)
SURFACE_WORDS: Final[Mapping[str, tuple[str, ...]]] = {
    "floor": ("пол", "стяжк", "плитк", "линолеум", "ламинат"),
    "walls": ("стен", "штукатур", "окраск", "покраск", "обои", "шпатл"),
    "ceiling": ("потол",),
}
SCORE_WORD: Final = 4
SCORE_UNIT: Final = 3


def normalize_unit(raw: str | None) -> VorQuantityUnit | None:
    """Единица позиции ВОР в виде движка; не распознана - `None` (не складывается)."""
    if raw is None:
        return None
    text = _UNIT_NOISE.sub("", raw.lower().replace("ё", "е").replace("³", "3").replace("²", "2"))
    return _UNITS.get(text)


def _digest(text: str, size: int) -> str:
    return hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()[:size]


def construction_title(total: CadConstructionGroupRead) -> str:
    return _title(total.kind, total.thickness_mm, total.material, total.element)


def _title(kind: str, thickness_mm: float, material: str | None, element: CadGroupElement) -> str:
    label = KIND_LABELS.get(kind, kind)
    head = f"{label}: перемычки над проёмами" if element == "lintel" else label
    parts = [head, f"{vor_service.format_thickness(thickness_mm)} мм"]
    if material:
        parts.append(MATERIAL_LABELS.get(material, material))
    return ", ".join(parts)


def door_key(opening: CadOpeningRead, height_mm: int | None) -> str:
    block = (opening.block_name or "").strip().lower()
    kind = _digest(block, 8) if block else ""
    height = "n" if height_mm is None else str(height_mm)
    return f"door|{kind}|{round(opening.width_mm)}x{height}"


def door_title(opening: CadOpeningRead, height_mm: int | None) -> str:
    height = "высота не определена" if height_mm is None else f"{height_mm} мм"
    block = f", блок {opening.block_name}" if opening.block_name else ""
    return f"Дверь {round(opening.width_mm)} x {height}{block}"


def finish_key(surface: FinishSurface, work: str, material: str | None) -> str:
    layer = f"{work}|{material or ''}"
    return f"finish|{surface}|{_digest(layer, 10)}"


def finish_title(surface: FinishSurface, work: str, material: str | None) -> str:
    label = SURFACE_LABELS.get(surface, surface)
    return f"{label} (МОП): {work}" + (f", {material}" if material else "")


def roof_key(
    work: str,
    material: str | None,
    thickness_mm: float | None,
    by_slope: bool = False,
    ramp: bool = False,
) -> str:
    """Завод и предел толщины в ключ не входят: они не меняют работу, связь со строкой остаётся."""
    thickness = "" if thickness_mm is None else vor_service.format_thickness(thickness_mm)
    layer = f"{work}|{material or ''}|{thickness}"
    # Слой по уклону не складывается с ровным той же толщины, слой рампы - со слоем кровли.
    if by_slope:
        layer += "|by_slope"
    if ramp:
        layer += "|ramp"
    return f"roof|{_digest(layer, 10)}"


def roof_title(
    work: str,
    material: str | None,
    thickness_mm: float | None,
    by_slope: bool = False,
    ramp: bool = False,
) -> str:
    parts = [f"{'Рампа' if ramp else 'Кровля'}: {work}"]
    if material:
        parts.append(material)
    if thickness_mm is not None:
        parts.append(f"{vor_service.format_thickness(thickness_mm)} мм")
    if by_slope:
        parts.append("по уклону")
    return ", ".join(parts)


_DOOR_KEY: Final = re.compile(r"^door\|")
_FINISH_KEY: Final = re.compile(r"^finish\|(?P<surface>floor|walls|ceiling)\|")


def is_fill_key(key: str) -> bool:
    head, separator, _ = key.partition("|")
    if separator and head in EXTENDED_GROUP_PREFIXES:
        return True
    if rule_for(key) is not None:
        return True
    return any(pattern.match(key) for pattern in (_DOOR_KEY, _FINISH_KEY))


def criteria(key: str) -> SuggestRule | None:
    if found := _FINISH_KEY.match(key):
        return SuggestRule(SURFACE_WORDS[found.group("surface")], _NEVER, _NEVER, ("m2",))
    if rule := rule_for(key):
        return rule
    if _DOOR_KEY.match(key):
        return SuggestRule(DOOR_WORDS, _NEVER, _NEVER, ("pcs",))
    return None


async def suggest(
    session: AsyncSession, *, document_id: uuid.UUID, key: str
) -> list[CadVorSuggestionRead]:
    """Подсказка строк ВОР для группы по словам и единице."""
    rule = criteria(key)
    if rule is None:
        return []
    words, want = rule.any, rule.units
    rows = await session.scalars(
        select(CadVorItem).where(
            CadVorItem.document_id == document_id,
            or_(*(CadVorItem.name_norm.contains(word, autoescape=True) for word in words)),
        )
    )
    ranked: list[tuple[int, str, int, CadVorSuggestionRead]] = []
    for item in rows:
        score = SCORE_WORD
        if normalize_unit(item.unit) in want:
            score += SCORE_UNIT
        score += rule.adjustment(item.name_norm)
        ranked.append(
            (
                score,
                item.sheet,
                item.row_no,
                CadVorSuggestionRead(
                    item=vor_service.item_read(item), score=score, reasons=["kind"]
                ),
            )
        )
    ranked.sort(key=lambda entry: (-entry[0], entry[1], entry[2]))
    return [entry[3] for entry in ranked[:MAX_SUGGESTIONS]]
