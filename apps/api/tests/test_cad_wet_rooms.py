"""Класс и владелец помещения по названию и разделу экспликации (ADR-0072)."""

from __future__ import annotations

import pytest

from app.contracts.cad_waterproofing import WallsRooms
from app.services.cad_waterproofing_rooms import engine_rooms
from app.services.cad_wet_rooms import classify, guess_owner, section_names
from tests.cad_waterproofing_support import block, mark, room


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("С/У", "bathroom"),
        ("C/У", "bathroom"),  # латинская C
        ("С/у МГН", "bathroom"),
        ("Сан. узел", "bathroom"),
        ("Санузел персонала", "bathroom"),
        ("СУ-2", "bathroom"),
        ("WC", "bathroom"),
        ("Ванная комната", "bathroom"),
        ("Душевая Ж", "bathroom"),
        ("Уборная", "bathroom"),
        ("Туалет", "bathroom"),
        ("Постирочная", "laundry"),
        ("Прачечная", "laundry"),
        ("ПУИ", "cleaning"),
        ("Помещение уборочного инвентаря", "cleaning"),
        ("Кладовая уборочного инвентаря", "cleaning"),
        ("Моечная кухонной посуды", "washing"),
        ("Моечная столовой посуды", "washing"),
        ("Лапомойка", "washing"),
        ("Помещение для мытья лап", "washing"),
        ("Кухня-ниша", "kitchen"),
        ("Кухонная зона", "kitchen"),
        ("Горячий цех с зоной приготовления", "disputed"),
        ("Пом. временного хранения отходов", "disputed"),
        ("Помещение пресскомпактора", "disputed"),
        ("ЛК (насосная)", "disputed"),
        ("Мусорокамера", "disputed"),
        ("Насосная с с/у", "disputed"),
        ("Комната", "other"),
        ("Коридор", "other"),
        ("Кухня-столовая", "other"),
        ("Гардероб", "other"),
        ("Техническое помещение", "other"),
        ("Торговый зал", "other"),
        # Мокрое слово только уточняет сухое помещение: решает человек, а не словарь.
        ("Коридор душевых", "unknown"),
        ("Тамбур с/у", "unknown"),
        ("Гостиная с кухней-нишей", "unknown"),
        ("", "unknown"),
        ("Хамам", "unknown"),
        ("Помещение 12", "unknown"),
        # «душ», «су», «ванн» - только начала слов.
        ("Воздушный клапан", "unknown"),
        ("Досуговая", "unknown"),
    ],
)
def test_class_by_name(name: str, expected: str) -> None:
    assert classify(name).room_class == expected


def test_kitchen_zone_is_a_kitchen_by_kind_and_whole_kitchen_is_marked() -> None:
    assert classify("Комната", "kitchen_zone").room_class == "kitchen"
    assert classify("Кухня-гостиная").whole_kitchen
    assert classify("Кухня").whole_kitchen
    assert not classify("Кухня-ниша").whole_kitchen
    assert not classify("Коридор у кухни").whole_kitchen


@pytest.mark.parametrize(
    ("name", "title", "expected"),
    [
        ("С/У", "МОП", "mop"),
        ("С/У МОП", "", "mop"),
        ("ПУИ", "Помещения общего пользования", "mop"),
        ("С/У", "Квартира № 12", "apartment"),
        ("С/У", "Кв. 7", "apartment"),
        ("С/У", "Магазин 2", "tenant"),
        ("С/У", "Арендатор 1", "tenant"),
        # Раздел ничего не говорит о владельце: его задаёт человек.
        ("С/У", "", None),
        ("С/У", "Экспликация помещений", None),
        ("С/У", "Общедомовые помещения", "mop"),
        ("С/У", "МОП (Культура)", "mop"),
        ("С/У", "Апартамент 5", "apartment"),
        ("С/У", "ПБО 1.1", "tenant"),
        ("С/У", "БКТ 6.5", "tenant"),
        ("С/У", "Предприятие бытового обслуживания", "tenant"),
        ("С/У", "Помещение без конкретной технологии", "tenant"),
        # «пбо», «бкт» - только целые слова.
        ("С/У", "БКТП", None),
        ("С/У", "Тех. помещение", None),
        ("С/У", "Диспетчерская", None),
        ("Рампа", "Автостоянка", None),
        # Номер без сведений о помещениях раздела - чей угодно.
        ("С/У", "3141", None),
    ],
)
def test_owner_by_section_title(name: str, title: str, expected: str | None) -> None:
    assert guess_owner(name, title) == expected


@pytest.mark.parametrize(
    ("title", "names", "expected"),
    [
        ("3141", ["С/У", "Спальня"], "apartment"),
        ("3141", ["С/У", "Общая комната"], "apartment"),
        ("3141", ["С/У", "Жилая комната"], "apartment"),
        ("3141", ["С/У", "Кухня-столовая"], "apartment"),
        ("3141", ["С/У", "Кухня-ниша"], "apartment"),
        # В разделе не живут: номер может быть и у арендатора.
        ("12", ["С/У", "Торговый зал", "Моечная кухонной посуды"], None),
        ("12", ["С/У", "Нежилое помещение"], None),
        # Не только цифры - не номер квартиры.
        ("3.1", ["С/У", "Кухня"], None),
        ("БКТ 3", ["С/У", "Кухня"], "tenant"),
        ("МОП", ["С/У", "Кухня"], "mop"),
    ],
)
def test_numbered_section_is_an_apartment_only_when_people_live_there(
    title: str, names: list[str], expected: str | None
) -> None:
    assert guess_owner("С/У", title, names) == expected


def test_section_names_include_marks_without_a_face() -> None:
    """Жилые комнаты часто остаются без грани: их названия тоже говорят о разделе."""
    bath = room("r001", (0, 0, 2000, 3000), "С/У", section_title="3141")
    rooms = WallsRooms.model_validate(
        block(bath, marks_unplaced=[mark("т-1", "Спальня", section="3141")])
    )
    assert section_names(rooms) == {"3141": ["С/У", "Спальня"]}
    (found,) = engine_rooms(rooms)
    assert found.auto_owner == "apartment"
    alone = WallsRooms.model_validate(block(bath))
    assert engine_rooms(alone)[0].auto_owner is None
