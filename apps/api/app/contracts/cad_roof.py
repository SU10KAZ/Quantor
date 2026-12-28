"""Контракты кровли в пилоте CAD (ADR-0064): блок `roof` файла walls.json и схемы API.

Геометрию, площадь, отметки и подъём по уклону даёт движок (cad_walls v1.32, рампы и подъём - v1.35)
- портал их не пересчитывает.
Состав (шаблон со слоями) и решение по участку задаёт человек. Количества считаются при чтении и
не хранятся. Стоимости и цен нет.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Final, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)

TEXT_MAX: Final = 200
MAX_LAYERS: Final = 20
MAX_COATS: Final = 5
# Утеплитель и разуклонка кровли толще отделочных слоёв.
ROOF_THICKNESS_MAX_MM: Final = 1000.0
UPSTAND_MAX_MM: Final = 1500.0

RoofStatus = Literal["ok", "partial", "missing", "not_roof"]
RoofAreaSource = Literal["facets", "lines"]
RoofAreaKind = Literal["roof", "ramp"]
RoofRiseStatus = Literal["ok", "partial", "missing"]
# По чему посчитан подъём: отметки, подписанные уклоны или то и другое.
RoofRiseBasis = Literal["marks", "labels", "mixed"]
# Почему объём слоя не определён.
RoofVolumeReason = Literal[
    "no_thickness",
    # Подъёма в файле нет: лист посчитан старым движком.
    "rise_not_computed",
    "rise_missing",
    # Состав сохранён до запрета: слой по уклону с числом слоёв больше одного.
    "slope_coats",
    # Состав сохранён до запрета: слоёв по уклону больше одного, подъём сложился бы дважды.
    "slope_layers",
    # На рампе слой постоянной толщины: подъём для неё не считается.
    "ramp",
]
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
    # Завод на стены и парапет не задан ни одному слою участка.
    "parapets_not_included",
    # Слой по уклону толще предела из состава; объём не обрезается.
    "slope_over_limit",
    # Подъём есть, но с допущением или невязкой (причина - в `rise.reason`): проверить до приёмки.
    "rise_assumed",
    # Подписи уклона не сходятся с посчитанной поверхностью: чему верили - в `rise.basis`.
    "slope_labels_conflict",
]

# --------------------------------------------------------------------------- walls.json

RoofRing = Annotated[list[tuple[float, float]], Field(min_length=3)]


class _Engine(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)


class WallsRoofRise(_Engine):
    """Подъём поверхности над низшей точкой участка, без наименьшей толщины слоя.

    `partial` - число есть и относится ко всему участку, но с допущением или невязкой; `missing` -
    числа нет. `reason` - коды движка через запятую (раздел 47.2 контракта движка).
    """

    status: RoofRiseStatus
    reason: str | None = None
    volume_mm3: int | None = Field(default=None, ge=0)
    mean_mm: float | None = None
    max_mm: int | None = None
    residual_mm: int | None = None
    drains: int = 0
    basis: RoofRiseBasis | None = None
    # Подписи уклона, не сходящиеся с отметками.
    label_conflicts: int = 0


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
    kind: RoofAreaKind = "roof"
    # Площадь по наклонной поверхности; в файлах до cad_walls v1.35 нет.
    slope_area_mm2: int | None = Field(default=None, ge=0)
    rise: WallsRoofRise | None = None

    @field_validator("rise", mode="wrap")
    @classmethod
    def _tolerant_rise(cls, value: object, handler: ValidatorFunctionWrapHandler) -> object:
        """Битый подъём не роняет участок: площадь остаётся, подъём не определён."""
        try:
            return handler(value)
        except ValidationError:
            return WallsRoofRise(status="missing", reason="unreadable")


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
    # Площадь кровли; рампы - отдельно.
    area_mm2: int = 0
    ramps_area_mm2: int = 0

    @model_validator(mode="after")
    def _unique_ids(self) -> WallsRoof:
        if len({area.id for area in self.areas}) != len(self.areas):
            raise ValueError("id участков кровли повторяются")
        return self


# --------------------------------------------------------------------------- шаблоны состава


class CadRoofLayer(BaseModel):
    """Слой состава кровли, как он хранится. Связи полей проверяет запись (`CadRoofLayerWrite`):
    состав, сохранённый до появления правила, должен читаться."""

    model_config = ConfigDict(extra="forbid")

    work: str = Field(min_length=1, max_length=TEXT_MAX)
    material: str | None = Field(default=None, max_length=TEXT_MAX)
    thickness_mm: float | None = Field(
        default=None,
        gt=0,
        le=ROOF_THICKNESS_MAX_MM,
        description="Толщина одного слоя; у слоя по уклону - наименьшая, в низшей точке участка",
    )
    thickness_max_mm: float | None = Field(
        default=None,
        gt=0,
        le=ROOF_THICKNESS_MAX_MM,
        description="Предел толщины слоя по уклону из документации",
    )
    coats: int = Field(default=1, ge=1, le=MAX_COATS, description="Число слоёв (раз)")
    by_slope: bool = Field(
        default=False,
        description="Слой по уклону: объём = площадь x наименьшая толщина + подъём участка",
    )
    upstand_mm: float | None = Field(
        default=None,
        gt=0,
        le=UPSTAND_MAX_MM,
        description="Высота завода на стены и парапет по всей границе участка",
    )

    @field_validator("work", mode="before")
    @classmethod
    def _strip_work(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("material", mode="before")
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        return (value.strip() or None) if isinstance(value, str) else value


class CadRoofLayerWrite(CadRoofLayer):
    """Слой при записи состава."""

    @model_validator(mode="after")
    def _consistent(self) -> CadRoofLayerWrite:
        if self.by_slope:
            if self.coats > 1:
                raise ValueError("Слой по уклону считается один раз: число слоёв должно быть 1")
            if self.upstand_mm is not None:
                raise ValueError("Слою по уклону завод на стены и парапет не задаётся")
        elif self.thickness_max_mm is not None:
            raise ValueError("Предел толщины задаётся только слою по уклону")
        if (
            self.thickness_max_mm is not None
            and self.thickness_mm is not None
            and self.thickness_max_mm < self.thickness_mm
        ):
            raise ValueError("Предел толщины меньше наименьшей толщины")
        return self


def _one_slope_layer(layers: list[CadRoofLayerWrite]) -> list[CadRoofLayerWrite]:
    """Подъём участка один: два слоя по уклону посчитали бы его дважды."""
    if sum(layer.by_slope for layer in layers) > 1:
        raise ValueError("В составе может быть только один слой по уклону")
    return layers


RoofLayersWrite = Annotated[
    list[CadRoofLayerWrite],
    Field(min_length=1, max_length=MAX_LAYERS),
    AfterValidator(_one_slope_layer),
]


class CadRoofTemplateWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=TEXT_MAX)
    layers: RoofLayersWrite

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class CadRoofTemplatePatch(BaseModel):
    """Частичная правка: переданное заменяет хранимое, null не очищает."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=TEXT_MAX)
    layers: RoofLayersWrite | None = None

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
    low_thickness_mm: float | None = Field(
        default=None,
        gt=0,
        le=ROOF_THICKNESS_MAX_MM,
        description=(
            "Наименьшая толщина слоя по уклону на этом участке вместо заданной в составе; "
            "у состава без такого слоя не применяется. Поля нет в запросе - прежняя толщина "
            "действующего решения остаётся, `null` - снимается"
        ),
    )
    walls_sha256: str = Field(
        min_length=1, max_length=64, description="Отпечаток расчёта, который видел человек"
    )

    @model_validator(mode="after")
    def _template_only_for_accepted(self) -> CadRoofDecisionWrite:
        if self.decision == "excluded" and self.template_id is not None:
            raise ValueError("Состав задаётся только принятому участку")
        if self.decision == "excluded" and self.low_thickness_mm is not None:
            raise ValueError("Толщина задаётся только принятому участку")
        return self


# --------------------------------------------------------------------------- ведомость


class CadRoofLayerRead(BaseModel):
    work: str
    material: str | None
    # Толщина расчёта: у слоя по уклону её может заменить заданная по участку.
    thickness_mm: float | None
    template_thickness_mm: float | None
    thickness_by_area: bool
    coats: int
    by_slope: bool
    # Предел толщины слоя по уклону и высота завода - как в составе.
    thickness_max_mm: float | None
    upstand_mm: float | None
    # Площадь участка x число слоёв, без завода; у рампы - по наклонной поверхности.
    area_m2: float
    # Без завода; `null` - не определён, это не ноль, причина - в `volume_reason`.
    volume_m3: float | None
    volume_reason: RoofVolumeReason | None
    # Завод на стены и парапет по всей границе участка; `null` - не задан (объём - и без толщины).
    upstand_area_m2: float | None
    upstand_volume_m3: float | None


class CadRoofRiseRead(BaseModel):
    """Подъём поверхности над низшей точкой участка (без наименьшей толщины слоя)."""

    status: RoofRiseStatus
    reason: str | None
    volume_m3: float | None
    mean_mm: float | None
    max_mm: int | None
    residual_mm: int | None
    drains: int
    basis: RoofRiseBasis | None
    label_conflicts: int


class CadRoofAreaRead(BaseModel):
    id: str
    kind: RoofAreaKind
    # Площадь в плане.
    area_m2: float
    # Площадь по наклонной поверхности: по ней считаются рампы.
    slope_area_m2: float
    # `null` - лист посчитан движком без подъёма.
    rise: CadRoofRiseRead | None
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
    # Наименьшая толщина, заданная по участку; действует только на слой по уклону.
    low_thickness_mm: float | None
    # Решение устарело (изменились площадь или источник контура): площадь на момент решения и
    # его состав и толщина, чтобы предложить при повторном принятии. Решения нет или оно
    # действует - `null`.
    outdated_m2: float | None
    previous_template_id: UUID | None
    previous_low_thickness_mm: float | None


class CadRoofWarningRead(BaseModel):
    code: RoofWarningCode
    area_ids: list[str]


class CadRoofRampsRead(BaseModel):
    """Рампы листа, м² по наклонной поверхности: в суммы кровли не входят."""

    accepted_m2: float
    unreviewed_m2: float
    excluded_m2: float
    no_template_m2: float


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
    # `null` - рамп на листе нет или кровля не посчитана.
    ramps: CadRoofRampsRead | None
    lost_decisions: int
    warnings: list[CadRoofWarningRead]
