"""Контракты кровли в пилоте CAD (ADR-0064): блок `roof` файла walls.json и схемы API.

Геометрию, площадь и отметки участков даёт движок (cad_walls v1.32) - портал их не пересчитывает.
Состав (шаблон со слоями) и решение по участку задаёт человек. Количества считаются при чтении и
не хранятся. Стоимости и цен нет.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TEXT_MAX: Final = 200
MAX_LAYERS: Final = 20
MAX_COATS: Final = 5
# Утеплитель и разуклонка кровли толще отделочных слоёв.
ROOF_THICKNESS_MAX_MM: Final = 1000.0

RoofStatus = Literal["ok", "partial", "missing", "not_roof"]
RoofAreaSource = Literal["facets", "lines"]
RoofDecision = Literal["accepted", "excluded"]
RoofWarningCode = Literal[
    # Блока кровли нет (старый файл) или он не читается: кровля не посчитана, это не ноль.
    "roof_not_computed",
    "roof_partial",
    "decision_lost",
    "decision_conflict",
    "no_template",
    # Участки по линиям ещё не проверены человеком.
    "lines_unreviewed",
    # Контур участка изменился после решения: решение не действует.
    "decision_outdated",
    # Лист «выход на кровлю» может повторять план кровли того же корпуса.
    "roof_exit_sheet",
    "parapets_not_included",
]

# --------------------------------------------------------------------------- walls.json

RoofRing = Annotated[list[tuple[float, float]], Field(min_length=3)]


class _Engine(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)


class WallsRoofArea(_Engine):
    """Участок кровли: координаты - мм вида, та же система, что у конструкций."""

    id: str = Field(min_length=1, max_length=64)
    area_mm2: int = Field(ge=0)
    perimeter_mm: int = Field(ge=0)
    holes_perimeter_mm: int = Field(ge=0)
    shell: RoofRing
    holes: list[RoofRing] = []
    low_mm: int | None = None
    high_mm: int | None = None
    other_marks_mm: list[int] = []
    slopes_permille: list[int] = []
    facets: int = 0
    evidence: str | None = None
    source: RoofAreaSource = "facets"


class WallsRoofRejected(_Engine):
    area_mm2: int
    reason: str
    shell: list[tuple[float, float]]


class WallsRoof(_Engine):
    status: RoofStatus
    message: str | None = None
    source: Literal["facets", "lines", "mixed"] | None = None
    areas: list[WallsRoofArea] = []
    rejected: list[WallsRoofRejected] = []
    slopes_total: int = 0
    slopes_unplaced: int = 0
    # Подписи уклона вне рамки вида (cad_walls v1.33): их число движок уже пишет в `message`.
    slopes_outside_view: int = 0
    area_mm2: int = 0

    @model_validator(mode="after")
    def _unique_ids(self) -> WallsRoof:
        if len({area.id for area in self.areas}) != len(self.areas):
            raise ValueError("id участков кровли повторяются")
        return self


# --------------------------------------------------------------------------- шаблоны состава


class CadRoofLayer(BaseModel):
    """Слой состава кровли: работа, материал, толщина, число слоёв, признак «по уклону»."""

    model_config = ConfigDict(extra="forbid")

    work: str = Field(min_length=1, max_length=TEXT_MAX)
    material: str | None = Field(default=None, max_length=TEXT_MAX)
    thickness_mm: float | None = Field(
        default=None, gt=0, le=ROOF_THICKNESS_MAX_MM, description="Толщина одного слоя"
    )
    coats: int = Field(default=1, ge=1, le=MAX_COATS, description="Число слоёв (раз)")
    by_slope: bool = Field(
        default=False, description="Слой по уклону: объём не определён (до этапа Э3)"
    )

    @field_validator("work", mode="before")
    @classmethod
    def _strip_work(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("material", mode="before")
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        return (value.strip() or None) if isinstance(value, str) else value


class CadRoofTemplateWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=TEXT_MAX)
    layers: list[CadRoofLayer] = Field(min_length=1, max_length=MAX_LAYERS)

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class CadRoofTemplatePatch(BaseModel):
    """Частичная правка: переданное заменяет хранимое, null не очищает."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=TEXT_MAX)
    layers: list[CadRoofLayer] | None = Field(default=None, min_length=1, max_length=MAX_LAYERS)

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _no_null(self) -> CadRoofTemplatePatch:
        for field in ("name", "layers"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"Поле {field} не очищается")
        return self


class CadRoofTemplateRead(BaseModel):
    id: UUID
    project_id: UUID
    name: str
    layers: list[CadRoofLayer]
    created_at: datetime
    updated_at: datetime


class CadRoofDecisionWrite(BaseModel):
    """Решение человека по участку: принять (с составом или без) либо исключить."""

    model_config = ConfigDict(extra="forbid")

    decision: RoofDecision
    template_id: UUID | None = None
    walls_sha256: str = Field(
        min_length=1, max_length=64, description="Отпечаток расчёта, который видел человек"
    )

    @model_validator(mode="after")
    def _template_only_for_accepted(self) -> CadRoofDecisionWrite:
        if self.decision == "excluded" and self.template_id is not None:
            raise ValueError("Состав задаётся только принятому участку")
        return self


# --------------------------------------------------------------------------- ведомость


class CadRoofLayerRead(BaseModel):
    work: str
    material: str | None
    thickness_mm: float | None
    coats: int
    by_slope: bool
    # Площадь участка x число слоёв.
    area_m2: float
    # `null` - не определён (нет толщины или слой по уклону), это не ноль.
    volume_m3: float | None


class CadRoofAreaRead(BaseModel):
    id: str
    area_m2: float
    perimeter_m: float
    holes_perimeter_m: float
    shell: list[tuple[float, float]]
    holes: list[list[tuple[float, float]]]
    low_mm: int | None
    high_mm: int | None
    other_marks_mm: list[int]
    slopes_permille: list[int]
    evidence: str | None
    source: RoofAreaSource
    # `null` - не проверен (в том числе при конфликте решений).
    decision: RoofDecision | None
    conflict: bool
    template_id: UUID | None
    template_name: str | None
    layers: list[CadRoofLayerRead]
    # Решение устарело (изменились площадь или источник контура): площадь на момент решения и
    # его состав, чтобы предложить при повторном принятии. Решения нет или оно действует - `null`.
    outdated_m2: float | None
    previous_template_id: UUID | None


class CadRoofWarningRead(BaseModel):
    code: RoofWarningCode
    area_ids: list[str]


class CadRoofSheetRead(BaseModel):
    """Кровля вида листа. Суммы `null` - кровля не посчитана или лист не кровля."""

    revision_id: UUID
    page_index: int
    view: int
    # Отпечаток файла walls.json: запись решения принимается только по нему.
    walls_sha256: str
    status: RoofStatus | None
    # Лист кровли: блок кровли не `not_roof`, без блока - заголовок «кровля» или «выход на кровлю».
    is_roof_sheet: bool
    message: str | None
    areas: list[CadRoofAreaRead]
    accepted_m2: float | None
    unreviewed_m2: float | None
    excluded_m2: float | None
    # Часть принятой площади, у которой состав не задан.
    no_template_m2: float | None
    lost_decisions: int
    warnings: list[CadRoofWarningRead]
