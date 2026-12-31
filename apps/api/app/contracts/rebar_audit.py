"""Предварительная проверка армирования одной плиты (ADR-0079)."""

from __future__ import annotations

import math
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    field_validator,
    model_validator,
)

_Text = Annotated[str, Field(pattern=r"\S", max_length=256)]
_Point = Annotated[list[float], Field(min_length=2, max_length=2)]
_Ring = Annotated[list[_Point], Field(min_length=3)]
_Rect = Annotated[list[float], Field(min_length=4, max_length=4)]
_Color = Literal["red", "yellow", "green", "grey"]
_Software = Literal["LIRA-SAPR", "SCAD++"]
LEGAL_DISCLAIMER = (
    "Предварительная проверка армирования. Не является расчётом несущей способности "
    "и не заменяет расчёт и подпись ответственного конструктора. Зелёный цвет "
    "означает, что дефицит не выявлен, а не что прочность обеспечена."
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class RebarAuditProvenance(_StrictModel):
    revision_id: _Text
    masks_job_id: _Text
    slab_global_id: _Text


class RebarAuditSection(_StrictModel):
    h_mm: PositiveFloat
    a_mm: PositiveFloat
    concrete_grade: Literal["B20", "B25", "B30", "B35", "B40"]
    steel_grade: Literal["A400", "A500", "A500C"]
    gamma_b: float = Field(default=0.9, gt=0.0, le=1.0)

    @model_validator(mode="after")
    def check_depth(self) -> Self:
        if self.a_mm >= self.h_mm:
            raise ValueError("Высота сечения должна быть больше a_mm")
        return self


class RebarAuditProvided(_StrictModel):
    """Армирование по направлениям и граням в мм²/м."""

    x_top: NonNegativeFloat
    y_top: NonNegativeFloat
    x_bot: NonNegativeFloat
    y_bot: NonNegativeFloat
    governed_by_anchorage: bool = False


class _Request(_StrictModel):
    provenance: RebarAuditProvenance
    slab: RebarAuditSection
    provided_rebar: RebarAuditProvided | dict[_Text, RebarAuditProvided] | None = None


class RebarAuditMetadata(_StrictModel):
    software: _Software
    software_version: _Text
    moment_unit: Literal["kNm/m", "tm/m", "Nm/m"]
    coord_unit: Literal["m", "mm"]
    sign_convention: _Text
    local_axes: _Text
    load_combination: _Text
    includes_gamma_f: bool


class RebarAuditModeBRequest(_Request):
    """Таблица усилий в осях армирования. Положительные Mx и My растягивают низ."""

    mode: Literal["mode_b_import"] = "mode_b_import"
    metadata: RebarAuditMetadata
    file_format: Literal["csv", "json"]
    table_text: str = Field(min_length=1, max_length=3_500_000)
    apply_gamma_f: float | None = Field(default=None, ge=1.0, le=2.0)

    @model_validator(mode="after")
    def check_gamma_f(self) -> Self:
        if self.metadata.includes_gamma_f:
            if self.apply_gamma_f is not None and not math.isclose(self.apply_gamma_f, 1.0):
                raise ValueError("Нельзя повторно умножать на gamma_f: усилия уже расчётные")
        elif self.apply_gamma_f is None:
            raise ValueError(
                "При includes_gamma_f=False необходимо явно задать apply_gamma_f >= 1.0"
            )
        return self


class RebarAuditRectMesh(_StrictModel):
    lx_m: PositiveFloat
    ly_m: PositiveFloat
    nx: PositiveInt
    ny: PositiveInt
    openings_rect: list[_Rect] = Field(default_factory=list)
    extra_x: list[float] = Field(default_factory=list)
    extra_y: list[float] = Field(default_factory=list)
    skew_factor: float = Field(default=0.0, gt=-1, lt=1)


class RebarAuditPolygonMesh(_StrictModel):
    outer_xy_m: _Ring
    target_h_m: PositiveFloat
    openings_xy_m: list[_Ring] = Field(default_factory=list)
    snap_coords_x: list[float] = Field(default_factory=list)
    snap_coords_y: list[float] = Field(default_factory=list)


class RebarAuditSupport(_StrictModel):
    support_id: _Text
    kind: Literal["wall", "pylon", "column", "edge_simple", "edge_clamped"]
    segment_or_polygon_m: list[_Point] = Field(min_length=1)
    excluded_reason: _Text | None = None

    @model_validator(mode="after")
    def check_support(self) -> Self:
        if self.kind not in ("column", "pylon") and len(self.segment_or_polygon_m) < 2:
            raise ValueError("Протяжённой опоре нужны хотя бы две точки")
        return self


class RebarAuditPlate(_StrictModel):
    mesh: RebarAuditRectMesh | RebarAuditPolygonMesh
    span_l_m: PositiveFloat
    thickness_m: PositiveFloat
    e_modulus_kpa: PositiveFloat
    nu: float = Field(gt=-1, lt=0.5)
    load_q_kpa: float
    winkler_k_kpa_m: NonNegativeFloat = 0.0
    supports: list[RebarAuditSupport]
    support_gaps_m: list[float] = Field(default_factory=list)
    boundary: Literal["simple", "clamped"] | None = None
    fixed_w_nodes: list[NonNegativeInt] | None = None
    fixed_rx_nodes: list[NonNegativeInt] | None = None
    fixed_ry_nodes: list[NonNegativeInt] | None = None
    point_loads: list[Annotated[tuple[NonNegativeInt, float], Field(strict=False)]] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def check_restraints(self) -> Self:
        nodes = (self.fixed_w_nodes, self.fixed_rx_nodes, self.fixed_ry_nodes)
        if self.boundary is not None and any(group is not None for group in nodes):
            raise ValueError("Задайте либо boundary, либо узлы закрепления")
        if len({s.support_id for s in self.supports}) != len(self.supports):
            raise ValueError("Повторяется идентификатор опоры")
        return self


class RebarAuditModeARequest(_Request):
    mode: Literal["mode_a_mitc4"] = "mode_a_mitc4"
    plate: RebarAuditPlate

    @model_validator(mode="after")
    def check_thickness(self) -> Self:
        if not math.isclose(self.slab.h_mm, self.plate.thickness_m * 1000):
            raise ValueError("Толщина плиты не соответствует сечению")
        return self


class RebarAuditCellRead(_StrictModel):
    cell_id: str = Field(min_length=1)
    area_m2: PositiveFloat
    status: _Color
    reasons: list[str] = Field(min_length=1)
    as_prov_mm2_per_m: NonNegativeFloat | None
    as_req_mm2_per_m: NonNegativeFloat | None
    as_min_mm2_per_m: NonNegativeFloat | None
    as_governing_mm2_per_m: NonNegativeFloat | None
    k_a: NonNegativeFloat | None
    punching_util: NonNegativeFloat | None
    acrc1_mm: NonNegativeFloat | None
    deficit_kg_m2: NonNegativeFloat
    constructive_excess_kg_m2: NonNegativeFloat
    economic_excess_kg_m2: NonNegativeFloat
    deficit_tonnes: NonNegativeFloat
    constructive_excess_tonnes: NonNegativeFloat
    economic_excess_tonnes: NonNegativeFloat


class RebarAuditSummaryRead(_StrictModel):
    total_cells: NonNegativeInt
    counts: dict[_Color, NonNegativeInt]
    area_m2: dict[_Color, NonNegativeFloat]
    undefined_deficit_cells: NonNegativeInt
    deficit_tonnes: NonNegativeFloat
    constructive_excess_tonnes: NonNegativeFloat
    economic_excess_tonnes: NonNegativeFloat


class RebarAuditResponse(RebarAuditProvenance):
    mode: Literal["mode_a_mitc4", "mode_b_import"]
    rules_version: _Text
    core_version: _Text
    source_sha256: str | None = Field(pattern=r"^[a-f0-9]{64}$")
    software: _Software | None
    software_version: _Text | None
    applied_gamma_f: float = Field(ge=1.0, le=2.0)
    applied_gamma_b: float = Field(gt=0.0, le=1.0)
    applied_a_mm: PositiveFloat
    submission_ready: Literal[False]
    legal_disclaimer: str
    not_checked_scope_note: str = Field(pattern=r"\S")
    worker_exit_code: int = Field(ge=0, le=1)
    status: str = Field(pattern=r"^(OK|HOLD|OUT_OF_LINEAR_RANGE|IMPORT_REJECTED)$")
    issues: list[str]
    cells: list[RebarAuditCellRead]
    summary: RebarAuditSummaryRead

    @field_validator("legal_disclaimer")
    @classmethod
    def check_disclaimer(cls, value: str) -> str:
        if value != LEGAL_DISCLAIMER:
            raise ValueError("Неверный текст предупреждения об ограничениях проверки")
        return value

    @field_validator("submission_ready", mode="before")
    @classmethod
    def preliminary_only(cls, value: object) -> Literal[False]:
        if value is not False:
            raise ValueError("Допустима только предварительная проверка")
        return False
