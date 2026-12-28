"""Контракты подземной гидроизоляции объекта (ADR-0073).

Человек один раз на объект обводит плиту, проводит участки и вводит отметки; длины и площади считает
сервер по калибровке листа. Размеры и отметки - мм: отметки нуля и земли - абсолютные, остальные -
от нуля. Количества считаются при чтении и не хранятся. Не определено - `null`, а не 0. Цен нет.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Final, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints, model_validator

from app.contracts.cad_underground_params import (
    TEXT_MAX,
    Elevation,
    PartKind,
    PartParams,
    Strict,
    clean_text,
    is_absent,
)

SOURCE_MAX: Final = 500
MAX_PARTS: Final = 500
MAX_POINTS: Final = 500
# Точек во всех частях объекта: больше ведомость считалась бы дольше секунды.
MAX_PROJECT_POINTS: Final = 10_000
MAX_JOINTS: Final = 20
MAX_PAGE_INDEX: Final = 9_999
RAISE_MAX_MM: Final = 1500.0

PartDecision = Literal["accepted", "excluded"]
JointMode = Literal["cut", "overlay", "separate"]

# Почему площадь части не определена или часть не вошла в итог.
PartReason = Literal[
    "source_missing",
    # Страница без геометрии или калибровки.
    "geometry_missing",
    "calibration_missing",
    # Калибровка листа появилась или сменилась после сохранения части: подтвердить решение.
    "calibration_changed",
    "geometry_invalid",
    # Размер, перепад или высота не введены.
    "size_missing",
    "rows_missing",
    # Отметка нуля, заведение над землёй, низ стены (верх плиты под ней), земля, верх стены.
    "zero_missing",
    "raise_missing",
    "bottom_missing",
    "ground_missing",
    "top_missing",
    # Верх ниже низа хотя бы в одной точке участка либо равен ему везде.
    "height_negative",
    # Земля ниже низа стены (у стены двора - ниже плиты): осталось бы одно заведение над землёй.
    "ground_below_bottom",
    # Двери шире стены, оставшейся по эту сторону стыка, либо дверь за концом участка.
    "doors_too_wide",
    # Участок режет стык, а где на нём двери - не указано (`doors[].at_mm`).
    "door_place_missing",
    # Часть целиком за линией стыка листов: её считают на соседнем листе.
    "outside_joint",
    # Части этого вида есть и на другом листе, а как листы стыкуются, не указано.
    "sheets_not_joined",
    # То же место уже занято другой частью этого вида.
    "parts_overlap",
]

UndergroundWarningCode = Literal[
    # Есть части без площади: причины - в `reasons` частей.
    "part_undefined",
    "unreviewed",
    # Приняты без состава: в итог входят, в строки ВОР - нет.
    "no_template",
    "sheets_not_joined",
    "parts_overlap",
    # Стык не сходится: длины отрезка на двух листах разные либо лист без масштаба.
    "joint_broken",
    # Точки стыка ближе 10 м друг к другу: вдали от них листы разойдутся.
    "joint_short",
    # Листы по точкам стыка развёрнуты почти на 180 градусов: точки, похоже, в обратном порядке.
    "joint_turned",
    # Отрезано стыком, а на соседнем листе не продолжено (`value_m` - участки, `value_m2` - плита).
    "joint_cut_lost",
    # Плиты двух листов накладываются меньше чем на 2 %: обе в итоге, наложение - в `value_m2`.
    "slabs_overlap_slightly",
    "slab_missing",
    # Вдоль контура плиты нет ни стены, ни края (в `value_m` - сколько метров).
    "walls_gap",
    "edges_gap",
    # Кусок контура плиты закрыт и стеной (краем), и местом, где их по проекту нет: верно что-то
    # одно (в `value_m` - сколько метров). Линии при этом не совпадают, иначе это `parts_overlap`.
    "absent_conflict",
    # Листы плиты и стен не связаны: пропуски и наложения стен проверить нельзя.
    "sheets_not_linked",
    # Стена двора начинается ниже верха стены под двором (в `value_m2` - площадь наложения).
    "yard_wall_overlaps_wall",
    # Принятому составу кровли задан завод на стены: у стен дворов он лежит на той же грани.
    "roof_upstand",
    # Напоминание: наложения соседних скосов не вычтены (в `value_m2` - прибавка скосов в итоге).
    "slope_overlaps_kept",
    # Справка: по проекту здесь нет стен или краёв, так решил человек (длина - в `value_m`).
    "parts_absent",
]


Name = Annotated[
    str, StringConstraints(min_length=1, max_length=TEXT_MAX), BeforeValidator(clean_text)
]
SourceNote = Annotated[
    str,
    StringConstraints(max_length=SOURCE_MAX),
    BeforeValidator(clean_text),
    Field(description="Откуда размеры и отметки; без источника часть в итог не входит"),
]
Seen = Annotated[
    str,
    Field(min_length=1, max_length=64, description="Отпечаток ведомости, которую видел человек"),
]
Raise = Annotated[
    float,
    Field(ge=0, le=RAISE_MAX_MM, allow_inf_nan=False, description="Заведение над землёй, мм"),
]
NormCoordinate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
NormPoint = tuple[NormCoordinate, NormCoordinate]
NormLine = tuple[NormPoint, NormPoint]


class CadUndergroundSheetRef(Strict):
    revision_id: UUID
    page_index: int = Field(ge=0, le=MAX_PAGE_INDEX)


class CadUndergroundPartWrite(Strict):
    """Часть целиком: и создание, и замена."""

    seen_sha256: Seen
    name: Name
    source_note: SourceNote = ""
    assumption: bool = Field(default=False, description="Допущение: в итоге - отдельной суммой")
    decision: PartDecision | None = Field(
        default=None, description="accepted - принято, excluded - не считать, null - не проверено"
    )
    template_id: UUID | None = Field(default=None, description="Состав области `underground`")
    sheet: CadUndergroundSheetRef | None = Field(
        default=None, description="Обязателен всем, кроме скосов"
    )
    points: list[NormPoint] = Field(
        default=[],
        max_length=MAX_POINTS,
        description="Нормализованные точки листа: контур плиты (без повтора первой) или ломаная",
    )
    params: PartParams

    @model_validator(mode="after")
    def _drawn(self) -> CadUndergroundPartWrite:
        kind = self.params.kind
        if is_absent(self.params):
            if self.template_id is not None:
                raise ValueError("Состав не задаётся там, где по проекту ничего нет")
            if self.assumption:
                raise ValueError(
                    "«По проекту нет» - не допущение: снимите отметку «допущение» и назовите лист"
                )
        if kind == "slope":
            if self.points:
                raise ValueError("Скосы задаются размерами, а не обводкой")
            return self
        if self.sheet is None:
            raise ValueError("Укажите лист, на котором проведён участок")
        if len(self.points) < (3 if kind == "slab" else 2):
            raise ValueError("Мало точек: контур плиты - от трёх, участок - от двух")
        return self


class CadUndergroundDecisionsWrite(Strict):
    """Решение сразу по нескольким частям, целиком или никак. Подтверждает и новую калибровку."""

    seen_sha256: Seen
    part_ids: list[UUID] = Field(min_length=1, max_length=MAX_PARTS)
    decision: PartDecision | None


# --------------------------------------------------------------------------- настройки


class JointSide(CadUndergroundSheetRef):
    line: NormLine | None = Field(
        default=None, description="Две точки объекта; на обоих листах - те же и в том же порядке"
    )


class CadUndergroundJoint(Strict):
    """Как связаны два листа.

    `cut` - листы продолжают друг друга: линия через две точки - стык, за ней на каждом листе не
    считается; `overlay` - одно место на двух листах, только для проверки наложений; `separate` - на
    листах разные места.
    """

    mode: JointMode
    first: JointSide
    second: JointSide
    keep: NormPoint | None = Field(
        default=None, description="Точка первого листа по ту сторону стыка, которую на нём считают"
    )

    @model_validator(mode="after")
    def _fields_of_the_mode(self) -> CadUndergroundJoint:
        first, second = self.first, self.second
        if (first.revision_id, first.page_index) == (second.revision_id, second.page_index):
            raise ValueError("Стык связывает два разных листа")
        lines = (first.line, second.line)
        if self.mode == "separate":
            if lines != (None, None) or self.keep is not None:
                raise ValueError("Листам с разными местами линия не нужна")
            return self
        for line in lines:
            if line is None or line[0] == line[1]:
                raise ValueError("Отметьте две разные точки стыка на каждом листе")
        if (self.mode == "cut") != (self.keep is not None):
            raise ValueError("Точка считаемой стороны задаётся стыку листов и только ему")
        return self


class CadUndergroundSettings(Strict):
    zero_abs_mm: Elevation | None = Field(
        default=None, description="Абсолютная отметка нуля здания"
    )
    raise_mm: Raise | None = None
    slab_top_mm: Elevation | None = Field(
        default=None, description="Верх фундаментной плиты от нуля: низ стен по умолчанию"
    )
    joints: list[CadUndergroundJoint] = Field(default=[], max_length=MAX_JOINTS)

    @model_validator(mode="after")
    def _one_joint_per_pair(self) -> CadUndergroundSettings:
        pairs = [
            frozenset((side.revision_id, side.page_index) for side in (joint.first, joint.second))
            for joint in self.joints
        ]
        if len(set(pairs)) != len(pairs):
            raise ValueError("Два стыка между одними и теми же листами")
        return self


class CadUndergroundSettingsWrite(CadUndergroundSettings):
    seen_sha256: Seen


# --------------------------------------------------------------------------- ведомость


class CadUndergroundPartRead(BaseModel):
    id: UUID
    kind: PartKind
    name: str
    source_note: str
    assumption: bool
    decision: PartDecision | None
    template_id: UUID | None
    template_name: str | None
    # Допущение - сама часть или основание её состава; по нему считается сумма допущений.
    assumed: bool
    sheet: CadUndergroundSheetRef | None
    points: list[NormPoint]
    params: PartParams
    # Величины без части за линией стыка; `null` - не определены, это не ноль.
    length_m: float | None
    # Высота: средняя, наименьшая и наибольшая; у плиты, скосов и полок пусто.
    height_mean_m: float | None
    height_min_m: float | None
    height_max_m: float | None
    # Вычет у дверей (уже вычтен из площади) и заведение над землёй в составе площади.
    doors_m2: float | None
    raise_m2: float | None
    # Прибавка каждой строки скосов, по порядку `params.rows`.
    rows_m2: list[float]
    area_m2: float | None
    # Наибольшее расстояние вдоль участка до ближайшей отметки земли.
    ground_gap_m: float | None
    # Отрезано линией стыка: площадь плиты или длина участка.
    cut_m2: float | None
    cut_m: float | None
    reasons: list[PartReason]
    overlaps_with: list[UUID]
    # Площадь вошла в «принято»; у места без стены или края (`params.absent`) площади нет.
    counted: bool
    created_at: datetime
    updated_at: datetime


class CadUndergroundSumRead(BaseModel):
    parts: int
    # `null` - площадь не определена хотя бы у одной части суммы.
    area_m2: float | None


class CadUndergroundKindRead(BaseModel):
    """Итог вида: принятое, из него допущения; остальное в итог не входит.

    Места, где по проекту ничего нет, не считаются ни в одной сумме: стен и краёв там нет.
    """

    kind: PartKind
    accepted: CadUndergroundSumRead | None
    assumption: CadUndergroundSumRead | None
    unreviewed: CadUndergroundSumRead | None
    excluded: CadUndergroundSumRead | None
    # Приняты, но в итог не вошли: причины - в `reasons` частей.
    left_out: int


class CadUndergroundTotalsRead(BaseModel):
    """Подземная часть - одна на объект: ни этажность, ни число слоёв площадь не умножают."""

    # Принято вместе с допущениями; `null` - ничего не принято, а не ноль.
    accepted: CadUndergroundSumRead | None
    assumption: CadUndergroundSumRead | None
    no_template: CadUndergroundSumRead | None
    unreviewed: CadUndergroundSumRead | None
    excluded: CadUndergroundSumRead | None
    left_out: int
    by_kind: list[CadUndergroundKindRead]


class CadUndergroundWarningRead(BaseModel):
    code: UndergroundWarningCode
    part_ids: list[UUID] = []
    value_m: float | None = None
    value_m2: float | None = None
    # Составы кровли с заводом на стены.
    names: list[str] = []


class CadUndergroundRead(BaseModel):
    """Подземная гидроизоляция объекта: настройки, части, итоги, предупреждения."""

    project_id: UUID
    # Отпечаток введённого и калибровок: запись принимается только по нему.
    sha256: str
    settings: CadUndergroundSettings
    parts: list[CadUndergroundPartRead]
    totals: CadUndergroundTotalsRead
    incomplete: bool
    warnings: list[CadUndergroundWarningRead]
