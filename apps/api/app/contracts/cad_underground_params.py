"""Части подземной гидроизоляции: виды, размеры и отметки, которые вводит человек (ADR-0073)."""

from __future__ import annotations

from itertools import pairwise
from typing import Annotated, Final, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

TEXT_MAX: Final = 200
MAX_ROWS: Final = 200
MAX_MARKS: Final = 100
MAX_DOORS: Final = 50
SIZE_MAX_MM: Final = 1_000_000.0
# Ломаная вдоль стен длиннее стороны листа в несколько раз.
AT_MAX_MM: Final = 10_000_000.0
HEIGHT_MAX_MM: Final = 100_000.0
ELEVATION_MAX_MM: Final = 10_000_000.0
# Положе скосов не бывает, а прибавка делится на тангенс угла.
SLOPE_MIN_DEG: Final = 5.0

PartKind = Literal["slab", "slope", "step", "edge", "shelf", "wall", "yard_wall", "deck_step"]
WallLocation = Literal["facade", "yard", "ramp", "roof_strip"]

PART_KIND_NOTE: Final = (
    "slab - низ плиты; slope - скосы и отвесные грани приямков и утолщений; step - уступ низа "
    "плиты; edge - край плиты; shelf - полка; wall - стена в грунте; yard_wall - стена секции в "
    "засыпке двора; deck_step - уступ плиты покрытия и бок рампы"
)


def clean_text(value: object) -> object:
    """Без пробелов по краям; нулевой символ база не хранит."""
    if not isinstance(value, str):
        return value
    if "\0" in value:
        raise ValueError("Недопустимый символ в тексте")
    return value.strip()


Size = Annotated[float, Field(gt=0, le=SIZE_MAX_MM, allow_inf_nan=False)]
Height = Annotated[float, Field(gt=0, le=HEIGHT_MAX_MM, allow_inf_nan=False)]
Elevation = Annotated[float, Field(ge=-ELEVATION_MAX_MM, le=ELEVATION_MAX_MM, allow_inf_nan=False)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ElevationMark(Strict):
    """Отметка в точке участка. Между отметками - линейно, за крайними - как у крайней."""

    at_mm: float = Field(
        ge=-AT_MAX_MM,
        le=AT_MAX_MM,
        allow_inf_nan=False,
        description="Расстояние вдоль участка от его первой точки; отметка угла может лежать за "
        "началом (меньше нуля) или за концом",
    )
    elevation_mm: Elevation


def _ordered(marks: list[ElevationMark]) -> list[ElevationMark]:
    ordered = sorted(marks, key=lambda mark: mark.at_mm)
    if any(a.at_mm == b.at_mm for a, b in pairwise(ordered)):
        raise ValueError("Две отметки в одной точке участка")
    return ordered


Absent = Annotated[
    bool,
    Field(description="По проекту здесь ничего нет: только место на контуре, размеры не задаются"),
]


class SlabParams(Strict):
    kind: Literal["slab"]


class SlopeRow(Strict):
    """Типоразмер скосов. `rect` - приямок или утолщение: скос по четырём сторонам; `strip` - полоса
    вдоль линии: длина - по середине скоса."""

    shape: Literal["rect", "strip"]
    name: Annotated[str, StringConstraints(max_length=TEXT_MAX), BeforeValidator(clean_text)] = ""
    length_mm: Size
    width_mm: Size | None = Field(default=None, description="Только у `rect`")
    size_at: Literal["wide", "narrow"] = Field(
        default="wide", description="Размеры - по широкой или по узкой стороне скоса"
    )
    depth_mm: Height
    angle_deg: float = Field(
        ge=SLOPE_MIN_DEG,
        le=90,
        allow_inf_nan=False,
        description="Угол к горизонтали; 90 - отвесная грань",
    )
    count: int = Field(ge=1, le=10_000)

    @model_validator(mode="after")
    def _shape_fields(self) -> SlopeRow:
        if (self.shape == "rect") != (self.width_mm is not None):
            raise ValueError("Ширина задаётся приямку и утолщению, у полосы её нет")
        return self


class SlopeParams(Strict):
    """Прибавка к площади плиты в плане; наложения соседних скосов не вычитаются."""

    kind: Literal["slope"]
    rows: list[SlopeRow] = Field(default=[], max_length=MAX_ROWS)


class StepParams(Strict):
    kind: Literal["step"]
    height_mm: Height | None = None


class EdgeParams(Strict):
    kind: Literal["edge"]
    absent: Absent = False
    height_mm: Height | None = None

    @model_validator(mode="after")
    def _no_size_when_absent(self) -> EdgeParams:
        if self.absent and self.height_mm is not None:
            raise ValueError("Края здесь нет: высота не задаётся")
        return self


class ShelfParams(Strict):
    kind: Literal["shelf"]
    width_mm: Size | None = None


class WallParams(Strict):
    """Стена от верха фундаментной плиты: у фасада - до земли с заведением, в остальных местах - до
    заданного верха (плита двора, въезд, полоса ковра)."""

    kind: Literal["wall"]
    location: WallLocation
    absent: Absent = False
    bottom_mm: Elevation | None = Field(
        default=None, description="Низ стены от нуля; пусто - верх фундаментной плиты объекта"
    )
    ground: list[ElevationMark] = Field(
        default=[], max_length=MAX_MARKS, description="Абсолютные отметки земли; только у фасада"
    )
    top: list[ElevationMark] = Field(
        default=[], max_length=MAX_MARKS, description="Верх стены от нуля; везде, кроме фасада"
    )

    @model_validator(mode="after")
    def _one_top(self) -> WallParams:
        if self.absent and (self.ground or self.top or self.bottom_mm is not None):
            raise ValueError("Стены здесь нет: отметки не задаются")
        if self.location == "facade" and self.top:
            raise ValueError("Верх стены у фасада задают отметки земли")
        if self.location != "facade" and self.ground:
            raise ValueError("Отметки земли задаются только стене у фасада")
        self.ground, self.top = _ordered(self.ground), _ordered(self.top)
        return self


class DoorRow(Strict):
    width_mm: Size
    count: int = Field(ge=1, le=1000)
    at_mm: float | None = Field(
        default=None,
        ge=0,
        le=AT_MAX_MM,
        allow_inf_nan=False,
        description="От начала участка до ближнего края двери; нужно участку, который режет стык",
    )

    @model_validator(mode="after")
    def _one_place(self) -> DoorRow:
        if self.at_mm is not None and self.count != 1:
            raise ValueError("Место задаётся одной двери: внесите двери по одной")
        return self


class YardWallParams(Strict):
    """Стена секции от верха плиты двора до земли с заведением; у двери заведения нет."""

    kind: Literal["yard_wall"]
    deck: list[ElevationMark] = Field(
        default=[], max_length=MAX_MARKS, description="Верх плиты покрытия у стены, от нуля"
    )
    ground: list[ElevationMark] = Field(
        default=[], max_length=MAX_MARKS, description="Абсолютные отметки земли"
    )
    doors: list[DoorRow] = Field(default=[], max_length=MAX_DOORS)

    @model_validator(mode="after")
    def _marks(self) -> YardWallParams:
        self.deck, self.ground = _ordered(self.deck), _ordered(self.ground)
        return self


class DeckStepParams(Strict):
    """Уступ плиты покрытия или бок рампы: высота меняется от начала к концу линейно."""

    kind: Literal["deck_step"]
    height_start_mm: float | None = Field(default=None, ge=0, le=HEIGHT_MAX_MM, allow_inf_nan=False)
    height_end_mm: float | None = Field(default=None, ge=0, le=HEIGHT_MAX_MM, allow_inf_nan=False)

    @model_validator(mode="after")
    def _some_height(self) -> DeckStepParams:
        if self.height_start_mm == 0 and self.height_end_mm == 0:
            raise ValueError("Уступ без высоты")
        return self


PartParams = Annotated[
    SlabParams
    | SlopeParams
    | StepParams
    | EdgeParams
    | ShelfParams
    | WallParams
    | YardWallParams
    | DeckStepParams,
    Field(discriminator="kind", description=PART_KIND_NOTE),
]


def is_absent(params: PartParams) -> bool:
    """«По проекту здесь нет»: место закрыто решением человека, а не стеной или краем."""
    return isinstance(params, WallParams | EdgeParams) and params.absent
