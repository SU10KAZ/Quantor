"""Класс и владелец помещения по названию и разделу экспликации (ADR-0072).

Словарь общий, без имён объекта. Выведенный класс - подсказка: в итог помещение попадает только
после решения человека, и он же может класс исправить. Название, которого словарь не знает, -
«вид не определён», а не «сухое»: пропустить мокрое помещение хуже, чем лишний раз спросить.
По разделителям и номерам в марке владелец не определяется.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.contracts.cad_waterproofing import EngineRoomKind, RoomClass, RoomOwner, WallsRooms

# Латинские буквы, неотличимые от русских: в тексте PDF встречается «C/У» с латинской C.
_LOOKALIKES: Final = str.maketrans("ABCEHKMOPTXYaceopxy", "АВСЕНКМОРТХУасеорху")


def _words(*parts: str) -> re.Pattern[str]:
    """Начала слов: «душ» - это «душевая», но не «воздушный»."""
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + ")")


_WET: Final[tuple[tuple[re.Pattern[str], RoomClass], ...]] = (
    (
        _words(
            r"сан(?:итарн\w*)?\.?[\s-]*уз",
            r"с\s?[./\\]\s?у(?!\w)",
            r"су(?:-?\d+)?(?!\w)",
            r"санитарн\w*\s+(?:комнат|кабин)",
            r"ванн",
            r"душ",
            r"туалет",
            r"уборн",
            r"умывальн",
        ),
        "bathroom",
    ),
    (_words(r"постироч", r"прачечн", r"стиральн"), "laundry"),
    (_words(r"уборочн", r"пуи(?!\w)", r"куи(?!\w)"), "cleaning"),
    (_words(r"моечн", r"мойк", r"мыть[ея]", r"лапомо", r"посудомо"), "washing"),
    (_words(r"кухн\w*[\s-]*ниш", r"ниш\w*[\s-]*кухн", r"кухонн\w*\s+(?:зон|ниш)"), "kitchen"),
)
_DISPUTED: Final = _words(
    r"цех", r"отход", r"мусор", r"т[бк]о(?!\w)", r"пресс?[\s-]*компакт", r"насосн"
)
_KITCHEN: Final = _words(r"кухн")
_DRY: Final = _words(
    r"кухн",
    r"коридор",
    r"холл",
    r"тамбур",
    r"шлюз",
    r"прихож",
    r"передн",
    r"гардероб",
    r"раздевал",
    r"кладов",
    r"хранени",
    r"спальн",
    r"гостин",
    r"столов",
    r"жил",
    r"детск",
    r"кабинет",
    r"балкон",
    r"лодж",
    r"террас",
    r"веранд",
    r"вестибюл",
    r"лобби",
    r"лестн",
    r"лк(?!\w)",
    r"лифт",
    r"электрощит",
    r"щитов",
    r"венткам",
    r"итп(?!\w)",
    r"серверн",
    r"машинн",
    r"колясочн",
    r"велосипед",
    r"охран",
    r"диспетчер",
    r"консьерж",
    r"ресепш",
    r"зал(?!\w)",
    r"торгов",
    r"офис",
    r"персонал",
    r"администра",
    r"склад",
    r"загрузоч",
    r"парков",
    r"автостоян",
    r"рамп",
    r"касс",
    r"переговорн",
    r"проход",
    r"галере",
    r"студи",
)
# Общие слова: решают, только если ничего точнее в названии нет («Душевая комната» - душевая).
_DRY_WEAK: Final = _words(r"комнат", r"тех(?:ническ|н?\.)")

_MOP: Final = _words(r"моп(?!\w)", r"общего\s+пользован", r"общедомов")
_APARTMENT: Final = _words(r"квартир", r"кв\.?\s*(?:№\s*)?\d", r"апартамент")
# Раздел из одного номера - квартира, только если в нём живут: так нумеруют и арендаторов.
_NUMBER: Final = re.compile(r"\d+")
_DWELLING: Final = _words(
    r"жил(?:ая|ое|ые|ых)(?!\w)", r"общая\s+комнат", r"спальн", r"гостин(?:ая|ой)(?!\w)"
)
_TENANT: Final = _words(
    r"аренд",
    r"магазин",
    r"кафе",
    r"ресторан",
    r"супермаркет",
    r"фитнес",
    r"спорт",
    r"аптек",
    r"салон",
    r"офис",
    r"торгов",
    r"коммерч",
    r"общественн\w*\s+питани",
    # Предприятия бытового обслуживания и помещения без конкретной технологии.
    r"пбо(?!\w)",
    r"бкт(?!\w)",
    r"бытов\w*\s+обслуж",
    r"без\s+конкретн\w*\s+технолог",
)


@dataclass(frozen=True, slots=True)
class RoomGuess:
    room_class: RoomClass
    # Кухня целиком (кухня, кухня-столовая): в итог идёт не она, а её кухонная зона.
    whole_kitchen: bool = False


def _normal(text: str) -> str:
    return " ".join(text.translate(_LOOKALIKES).lower().replace("ё", "е").split())


def _wet(text: str) -> tuple[int, RoomClass] | None:
    """Мокрое слово, которое стоит в названии раньше других."""
    found = [
        (match.start(), room_class)
        for pattern, room_class in _WET
        if (match := pattern.search(text)) is not None
    ]
    return min(found, default=None, key=lambda item: item[0])


def classify(name: str, kind: EngineRoomKind = "room") -> RoomGuess:
    if kind == "kitchen_zone":
        return RoomGuess("kitchen")
    # «wc» латиницей ищется до замены похожих букв.
    if re.search(r"(?<!\w)wc(?!\w)", name.lower()):
        return RoomGuess("bathroom")
    text = _normal(name)
    wet, disputed, dry = _wet(text), _DISPUTED.search(text), _DRY.search(text)
    if disputed is not None and (wet is None or disputed.start() < wet[0]):
        return RoomGuess("disputed")
    if wet is not None:
        # «Коридор душевых», «Тамбур с/у»: мокрое слово только уточняет - решает человек.
        # «Кладовая уборочного инвентаря» - то же, что ПУИ.
        doubt = dry is not None and dry.start() < wet[0] and wet[1] != "cleaning"
        return RoomGuess("unknown" if doubt else wet[1])
    if dry is not None:
        kitchen = _KITCHEN.search(text)
        return RoomGuess("other", kitchen is not None and kitchen.start() == dry.start())
    return RoomGuess("other" if _DRY_WEAK.search(text) else "unknown")


def section_names(rooms: WallsRooms) -> dict[str, list[str]]:
    """Названия помещений каждого раздела листа, в том числе марок без грани."""
    names: dict[str, list[str]] = {}
    pairs = [(item.section_title, item.name) for item in rooms.items]
    pairs += [(mark.section_title, mark.name) for mark in rooms.marks_unplaced]
    for title, name in pairs:
        names.setdefault(title, []).append(name)
    return names


def _is_dwelling(name: str) -> bool:
    guess = classify(name)
    if guess.whole_kitchen or guess.room_class == "kitchen":
        return True
    return _DWELLING.search(_normal(name)) is not None


def guess_owner(
    name: str, section_title: str, section_rooms: Sequence[str] = ()
) -> RoomOwner | None:
    """Владелец по разделу экспликации; раздел ничего не говорит - `None`, задаёт человек.

    `section_rooms` - названия всех помещений раздела: по ним номер квартиры отличается от номера
    арендатора.
    """
    title = _normal(section_title)
    if _MOP.search(title) or _MOP.search(_normal(name)):
        return "mop"
    if _APARTMENT.search(title):
        return "apartment"
    if _NUMBER.fullmatch(title) and any(_is_dwelling(room) for room in section_rooms):
        return "apartment"
    return "tenant" if _TENANT.search(title) else None
