"""Контракты гидроизоляции мокрых помещений (ADR-0072): блок `rooms` walls.json и схемы API.

Грань, марку и проёмы даёт движок (cad_walls), класс помещения портал выводит из названия, состав и
решение задаёт человек. Количества считаются при чтении и не хранятся. Стоимости и цен нет.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Final, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

TEXT_MAX: Final = 200
MAX_COATS: Final = 5
THICKNESS_MAX_MM: Final = 1000.0
UPSTAND_MAX_MM: Final = 1500.0
MAX_DECISIONS: Final = 200
MAX_CONTOUR_POINTS: Final = 500

RoomsStatus = Literal["ok", "partial", "missing", "not_floor"]
RoomStatus = Literal["ok", "check"]
EngineRoomKind = Literal["room", "kitchen_zone"]
OpeningKind = Literal["door", "gap"]
ManualEdgeKind = Literal["door", "open"]

# Классы, которые можно принять; `disputed` считается, но всегда вне итога.
WetRoomClass = Literal["bathroom", "laundry", "cleaning", "washing", "kitchen", "disputed"]
RoomClass = Literal[
    "bathroom", "laundry", "cleaning", "washing", "kitchen", "disputed", "other", "unknown"
]
RoomOwner = Literal["apartment", "tenant", "mop"]
WaterproofingBasis = Literal["requirement", "assumption", "owner"]
WaterproofingScope = Literal["rooms", "underground"]
WetDecision = Literal["accepted", "excluded"]

ROOM_CLASS_NOTE: Final = (
    "bathroom - с/у, ванная, туалет, душевая; laundry - постирочная; cleaning - ПУИ; washing - "
    "моечная, лапомойка; kitchen - кухня-ниша и кухонная зона; disputed - цех, отходы, "
    "пресскомпактор, насосная (вне итога)"
)

WetWarningCode = Literal[
    # Блока помещений нет (старый файл), он не построен или движок не нашёл марок на листе, который
    # по заголовку - план этажа: не посчитано, это не ноль.
    "rooms_not_computed",
    # Решения есть, а кадр листа не подтверждён: решения и ручные контуры не определены.
    "frame_missing",
    "decision_lost",
    # На помещение пришлось два решения.
    "decision_conflict",
    # Одно место принято дважды: комната и её кухонная зона, грань и ручной контур.
    "rooms_overlap",
    # Площадь, длина завода, класс или владелец изменились после решения.
    "decision_outdated",
    "unreviewed",
    "class_unknown",
    "no_template",
    # Состав решения больше не подходит классу или владельцу помещения: считается «без состава».
    "template_mismatch",
    # Марка мокрого или нераспознанного помещения без грани, без ручного контура и не снятая.
    "marks_unplaced",
    # Мокрое или нераспознанное помещение экспликации не подписано на плане, не обведено и не снято.
    "expl_unplaced",
    # Кухонная зона не найдена: у кухни с гранью (id помещения), у марки кухни (id марки) или у
    # кухни из экспликации, не подписанной на плане (id строки).
    "kitchen_zone_missing",
    # Проёмы и открытые границы длиннее периметра: длина завода не определена.
    "upstand_undefined",
    # Предел работы движка отменил часть шагов: помещения листа могли найтись не все.
    "engine_skipped",
]

# --------------------------------------------------------------------------- walls.json

MmPoint = tuple[float, float]
MmLine = tuple[MmPoint, MmPoint]
MmRing = Annotated[list[MmPoint], Field(min_length=3)]


class _Engine(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)


class WallsRoomOpening(_Engine):
    opening_id: str | None = None
    kind: OpeningKind
    width_mm: float = Field(ge=0)
    line: MmLine


class WallsRoomOpenEdge(_Engine):
    """Граница без стены: ниша, кухонная зона. Завода на ней нет."""

    line: MmLine
    length_mm: float = Field(ge=0)


class WallsRoom(_Engine):
    """Помещение с замкнутой гранью: координаты - мм вида, та же система, что у конструкций."""

    id: str = Field(min_length=1, max_length=64)
    mark: str = ""
    name: str = ""
    section_title: str = ""
    expl_area_m2: float | None = None
    status: RoomStatus
    # Коды движка строкой: новый код не роняет блок.
    reasons: list[str] = []
    kind: EngineRoomKind = "room"
    zone_label_m2: float | None = None
    mark_mm: MmPoint
    shell: MmRing
    holes: list[MmRing] = []
    area_mm2: float = Field(ge=0)
    perimeter_mm: float = Field(ge=0)
    holes_perimeter_mm: float = Field(default=0.0, ge=0)
    openings: list[WallsRoomOpening] = []
    open_edges: list[WallsRoomOpenEdge] = []
    wall_ids: list[str] = []


class WallsUnplacedMark(_Engine):
    mark: str = ""
    name: str = ""
    section_title: str = ""
    expl_area_m2: float | None = None
    mark_mm: MmPoint
    reason: str


class WallsExplRow(_Engine):
    """Строка экспликации, для которой на плане нет подписи помещения: места на листе у неё нет."""

    mark: str = ""
    name: str = ""
    section_title: str = ""
    expl_area_m2: float | None = None


# Нужно только файлам cad_walls v1.38: ключа `steps_skipped` в них ещё нет, число - в сообщении.
_SKIPPED_V138: Final = re.compile(
    r"линий на чертеже больше, чем блок обрабатывает: пропущено шагов (\d+), часть помещений"
)


class WallsRooms(_Engine):
    version: Literal[1]
    status: RoomsStatus
    message: str = ""
    marks_total: int = Field(default=0, ge=0)
    items: list[WallsRoom] = []
    marks_unplaced: list[WallsUnplacedMark] = []
    # В файлах первых сборок v1.38 ключа нет.
    expl_unplaced: list[WallsExplRow] = []
    # Строки экспликации квартир без единой подписи на виде; `null` - блок не построен.
    expl_absent_rows: int | None = Field(default=None, ge=0)
    # Сколько шагов отменил предел работы движка; в старых файлах ключа нет.
    steps_skipped: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _unique_ids(self) -> WallsRooms:
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError("id помещений повторяются")
        return self

    @model_validator(mode="after")
    def _steps_of_v138(self) -> WallsRooms:
        if "steps_skipped" not in self.model_fields_set:
            found = _SKIPPED_V138.search(self.message)
            self.steps_skipped = None if found is None else int(found[1])
        return self


# --------------------------------------------------------------------------- составы


def _unique[T](values: list[T]) -> list[T]:
    return list(dict.fromkeys(values))


def _strip(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TEXT_MAX)]
OptionalText = Annotated[str, StringConstraints(max_length=TEXT_MAX), BeforeValidator(_strip)]
Coats = Annotated[int, Field(ge=1, le=MAX_COATS, description="Число слоёв: в площадь не входит")]
Thickness = Annotated[float, Field(gt=0, le=THICKNESS_MAX_MM, allow_inf_nan=False)]
Upstand = Annotated[
    float,
    Field(ge=0, le=UPSTAND_MAX_MM, allow_inf_nan=False, description="Высота завода на стены, мм"),
]
RoomClasses = Annotated[list[WetRoomClass], Field(max_length=20, description=ROOM_CLASS_NOTE)]
RoomOwners = Annotated[list[RoomOwner], Field(max_length=10)]


class CadWaterproofingTemplateWrite(BaseModel):
    """Состав гидроизоляции: одна мембрана. Умолчаний нет - значения вводит человек."""

    model_config = ConfigDict(extra="forbid")

    scope: WaterproofingScope = "rooms"
    name: Text
    work: Text
    material: Text
    coats: Coats
    thickness_mm: Thickness | None = None
    upstand_mm: Upstand | None = None
    basis: WaterproofingBasis = Field(
        description="requirement - требование ПД; assumption - допущение; owner - решение владельца"
    )
    room_classes: RoomClasses = []
    owners: RoomOwners = []

    @model_validator(mode="after")
    def _scope_fields(self) -> CadWaterproofingTemplateWrite:
        self.room_classes = _unique(self.room_classes)
        self.owners = _unique(self.owners)
        if self.scope == "rooms":
            if self.upstand_mm is None:
                raise ValueError("Укажите высоту завода на стены (0 - завода нет)")
            if not self.room_classes or not self.owners:
                raise ValueError("Укажите, для каких помещений и владельцев этот состав")
        elif self.room_classes or self.owners:
            raise ValueError("Классы помещений и владельцы задаются только мокрым помещениям")
        return self


class CadWaterproofingTemplatePatch(BaseModel):
    """Частичная правка: переданное заменяет хранимое; `null` очищает только толщину."""

    model_config = ConfigDict(extra="forbid")

    name: Text | None = None
    work: Text | None = None
    material: Text | None = None
    coats: Coats | None = None
    thickness_mm: Thickness | None = None
    upstand_mm: Upstand | None = None
    basis: WaterproofingBasis | None = None
    room_classes: RoomClasses | None = None
    owners: RoomOwners | None = None

    @model_validator(mode="after")
    def _no_null(self) -> CadWaterproofingTemplatePatch:
        for field in self.model_fields_set - {"thickness_mm"}:
            if getattr(self, field) is None:
                raise ValueError(f"Поле {field} не очищается")
        return self


class CadWaterproofingTemplateRead(BaseModel):
    id: UUID
    project_id: UUID
    scope: WaterproofingScope
    name: str
    work: str
    material: str
    coats: int
    thickness_mm: float | None
    upstand_mm: float | None
    basis: WaterproofingBasis
    room_classes: list[WetRoomClass]
    owners: list[RoomOwner]
    created_at: datetime
    updated_at: datetime


# --------------------------------------------------------------------------- решения человека

SeenSha = Annotated[
    str,
    Field(min_length=1, max_length=64, description="Отпечаток расчёта, который видел человек"),
]


class CadWetRoomDecisionWrite(BaseModel):
    """Решение по помещению. Класс и владелец не переданы - действуют прежние или выведенные."""

    model_config = ConfigDict(extra="forbid")

    room_id: str = Field(
        min_length=1,
        max_length=64,
        description="Id помещения, марки из `unplaced` или строки из `expl_unplaced`: марку и "
        "строку можно только исключить",
    )
    decision: WetDecision
    room_class: WetRoomClass | None = Field(default=None, description=ROOM_CLASS_NOTE)
    owner: RoomOwner | None = None
    template_id: UUID | None = None

    @model_validator(mode="after")
    def _only_for_accepted(self) -> CadWetRoomDecisionWrite:
        if self.decision == "excluded" and (
            self.room_class is not None or self.owner is not None or self.template_id is not None
        ):
            raise ValueError("Класс, владелец и состав задаются только принятому помещению")
        return self


class CadWetRoomDecisionsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    walls_sha256: SeenSha
    decisions: list[CadWetRoomDecisionWrite] = Field(min_length=1, max_length=MAX_DECISIONS)

    @model_validator(mode="after")
    def _unique_rooms(self) -> CadWetRoomDecisionsWrite:
        if len({item.room_id for item in self.decisions}) != len(self.decisions):
            raise ValueError("Помещение указано дважды")
        return self


NormCoordinate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
NormPoint = tuple[NormCoordinate, NormCoordinate]


class CadWetManualEdge(BaseModel):
    """Ребро ручного контура без завода: от вершины `index` к следующей (последнее замыкает)."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    kind: ManualEdgeKind


class CadWetManualRoomWrite(BaseModel):
    """Помещение без грани: контур рисует человек, площадь и длину завода считает сервер."""

    model_config = ConfigDict(extra="forbid")

    walls_sha256: SeenSha
    mark: OptionalText = ""
    name: OptionalText = ""
    contour: list[NormPoint] = Field(
        min_length=3,
        max_length=MAX_CONTOUR_POINTS,
        description="Нормализованные точки страницы, без повтора первой",
    )
    edges: list[CadWetManualEdge] = Field(
        default=[], max_length=MAX_CONTOUR_POINTS, description="Рёбра двери и открытой границы"
    )
    room_class: WetRoomClass = Field(description=ROOM_CLASS_NOTE)
    owner: RoomOwner
    mark_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="Id марки из `unplaced`, которую закрывает контур; у марки кухни целиком это "
        "её кухонная зона, точку марки контур накрывать не обязан",
    )
    template_id: UUID | None = None

    @model_validator(mode="after")
    def _edges_of_the_contour(self) -> CadWetManualRoomWrite:
        indexes = [edge.index for edge in self.edges]
        if len(set(indexes)) != len(indexes):
            raise ValueError("Ребро контура отмечено дважды")
        if any(index >= len(self.contour) for index in indexes):
            raise ValueError("Отмечено ребро, которого в контуре нет")
        return self


# --------------------------------------------------------------------------- ведомость


class CadWetPreviousRead(BaseModel):
    """Устаревшее решение: что было на момент принятия - предложить при повторном."""

    decision: WetDecision
    area_m2: float
    upstand_length_m: float | None
    room_class: RoomClass
    owner: RoomOwner | None
    template_id: UUID | None
    # Замечания движка, с которыми помещение приняли.
    reasons: list[str]


class CadWetRoomRead(BaseModel):
    # Устойчив в пределах одного расчёта; у ручного контура - `manual-<uuid>`.
    id: str
    kind: Literal["room", "kitchen_zone", "manual"]
    mark: str
    name: str
    section_title: str
    status: RoomStatus
    reasons: list[str]
    # Площадь экспликации - только проверка движка, в расчёт не идёт.
    expl_area_m2: float | None
    zone_label_m2: float | None
    mark_mm: MmPoint | None
    # Мм вида; у ручного контура без подтверждённого кадра пусто.
    shell: list[MmPoint]
    holes: list[list[MmPoint]]
    openings: list[WallsRoomOpening]
    open_edges: list[WallsRoomOpenEdge]
    wall_ids: list[str]
    # Пол, периметр вместе с отверстиями и длина завода; `null` - не определены, это не ноль.
    area_m2: float | None
    perimeter_m: float | None
    upstand_length_m: float | None
    # Класс и владелец: выведенные из названия и раздела и действующие.
    auto_class: RoomClass
    auto_owner: RoomOwner | None
    room_class: RoomClass
    owner: RoomOwner | None
    # `null` - не проверено (в том числе при двух решениях на одно помещение).
    decision: WetDecision | None
    # Два решения на помещение либо место принято дважды: в итог не входит.
    conflict: bool
    overlaps_with: list[str]
    # Номера других видов этой страницы, где то же место уже принято.
    overlaps_views: list[int]
    # Марка из `unplaced`, которую закрывает ручной контур.
    linked_mark_id: str | None
    previous: CadWetPreviousRead | None
    template_id: UUID | None
    template_name: str | None
    basis: WaterproofingBasis | None
    # Единственный состав, подходящий классу и владельцу.
    suggested_template_id: UUID | None
    upstand_mm: float | None
    upstand_m2: float | None
    # Пол + завод; на число слоёв не умножается.
    total_m2: float | None
    # Величина вошла в «принято» листа.
    counted: bool


class CadWetUnplacedRead(BaseModel):
    """Марка без замкнутой грани: обвести вручную или не считать."""

    # Устойчив в пределах одного расчёта: им снимают марку и привязывают к ней контур.
    id: str
    mark: str
    name: str
    section_title: str
    expl_area_m2: float | None
    mark_mm: MmPoint
    reason: str
    room_class: RoomClass
    owner: RoomOwner | None
    # Кухня целиком: обводят не её, а кухонную зону.
    whole_kitchen: bool
    # Ручной контур, привязанный к марке или накрывший её; у кухни целиком - только кухонная зона.
    covered_by: str | None
    # «Не считать»: человек снял марку (нет помещения, образец в условных обозначениях).
    decision: Literal["excluded"] | None
    # Из-за этой марки лист неполон.
    unresolved: bool


class CadWetExplRead(BaseModel):
    """Помещение есть в экспликации, а на плане не подписано: обвести вручную или не считать."""

    # Устойчив в пределах одного расчёта: им снимают строку.
    id: str
    mark: str
    name: str
    section_title: str
    # Только подсказка: в величины не идёт.
    expl_area_m2: float | None
    room_class: RoomClass
    owner: RoomOwner | None
    # Кухня целиком: обводят не её, а кухонную зону.
    whole_kitchen: bool
    # На странице есть решённое помещение с этим номером и видом; одно помещение закрывает одну
    # строку.
    covered: bool
    # «Не считать»: человек снял строку.
    decision: Literal["excluded"] | None
    # Из-за этой строки лист неполон.
    unresolved: bool


class CadWetSumRead(BaseModel):
    rooms: int
    floor_m2: float
    # `null` - завод определён не у всех помещений суммы (нет состава).
    upstand_m2: float | None
    total_m2: float | None


class CadWetTotalsRead(BaseModel):
    """Суммы вида листа на один этаж. `null` - не посчитано, а не ноль."""

    accepted: CadWetSumRead | None
    # Принятое по основанию состава.
    requirement: CadWetSumRead | None
    assumption: CadWetSumRead | None
    owner: CadWetSumRead | None
    # Всё остальное в «принято» не входит.
    no_template: CadWetSumRead | None
    unreviewed: CadWetSumRead | None
    disputed: CadWetSumRead | None
    unknown: CadWetSumRead | None
    excluded: CadWetSumRead | None


class CadWetWarningRead(BaseModel):
    code: WetWarningCode
    # Помещения; у `kitchen_zone_missing` - и марки кухонь без грани, и строки экспликации.
    room_ids: list[str]


class CadWetSheetRead(BaseModel):
    """Мокрые помещения вида листа."""

    revision_id: UUID
    page_index: int
    view: int
    # Отпечаток файла walls.json: запись решения принимается только по нему.
    walls_sha256: str
    # `null` - блока помещений в файле нет.
    status: RoomsStatus | None
    message: str | None
    marks_total: int | None
    rooms: list[CadWetRoomRead]
    # Комнаты, коридоры и прочее: не показываются, только счётчики.
    other_rooms: int
    unplaced: list[CadWetUnplacedRead]
    other_unplaced: int
    # Мокрые и нераспознанные помещения экспликации, которые на плане не подписаны.
    expl_unplaced: list[CadWetExplRead]
    # Строки экспликации квартир, которых на плане нет совсем: справка, итог листа не меняют.
    expl_absent_rows: int
    totals: CadWetTotalsRead
    lost_decisions: int
    # Итог листа неполон: причины - в `warnings`.
    incomplete: bool
    warnings: list[CadWetWarningRead]
