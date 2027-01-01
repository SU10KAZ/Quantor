"""Контракт оболочки фасада, легенды отделки и ручных решений (ADR-0082)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

FACADES_SCHEMA_V2 = "cad_facades.v2"

FacadeElementKind = Literal[
    "window",
    "curtain_wall",
    "balcony",
    "loggia",
    "balcony_door",
    "entrance_door",
    "plinth",
    "blind_area",
    "belt_course",
    "cornice",
    "parapet",
    "cladding_zone",
]
FacadeCladdingSystem = Literal[
    "nvf",
    "sftk",
    "brick",
    "panel",
    "stucco",
    "metal_cassette",
    "stone",
    "unknown",
]
FacadeSourceKind = Literal["observed", "matched_legend", "manual_override"]
FacadeBindingStatus = Literal["linked", "weak", "ambiguous", "unlinked", "conflict", "manual"]
FacadeStatus = Literal["candidate", "accepted", "rejected"]
_PositiveMm = Annotated[float, Field(gt=0, allow_inf_nan=False)]
_Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r"^[^\x00]+$")
]
_Channel = Annotated[float, Field(ge=0, le=255)]
_RGB = tuple[_Channel, _Channel, _Channel]
_Point = tuple[float, float]
_Data = dict[str, JsonValue]


def has_nul(value: object) -> bool:
    """Символ `\u0000` в любой строке (в том числе в ключах) - PostgreSQL его не принимает."""
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, list):
        return any(has_nul(item) for item in value)
    if isinstance(value, dict):
        return any(has_nul(key) or has_nul(item) for key, item in value.items())
    return False


class FacadeElementV2(BaseModel):
    """Элемент с устойчивым ключом в пределах вида. Геометрия в долях листа и мм."""

    model_config = ConfigDict(allow_inf_nan=False)

    element_id: _Text = Field(validation_alias=AliasChoices("element_id", "id"))
    element_kind: FacadeElementKind = Field(validation_alias=AliasChoices("element_kind", "kind"))
    view_id: str | None = None
    bbox: tuple[float, float, float, float] | None = None
    polygon: list[_Point] = Field(default_factory=list)
    u0_mm: float | None = None
    u1_mm: float | None = None
    z_bottom_mm: float | None = None
    z_top_mm: float | None = None
    width_mm: float | None = None
    height_mm: float | None = None
    floor: int | None = None
    legend_key: str | None = None
    hatch_signature: _Data | None = None
    fill_rgb: _RGB | None = None
    system: FacadeCladdingSystem = "unknown"
    material_label: str | None = None
    source_kind: FacadeSourceKind = "observed"
    status: FacadeStatus = "candidate"
    decided_by: UUID | None = None
    decided_at: datetime | None = None


class FacadeLegendItemFile(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    legend_key: _Text = Field(validation_alias=AliasChoices("legend_key", "id"))
    label: str
    system: FacadeCladdingSystem = "unknown"
    material_label: str = ""
    hatch_signature: _Data | None = None
    fill_rgb: _RGB | None = None
    finish_thickness_mm: _PositiveMm | None = None
    reveal_depth_mm: _PositiveMm | None = None
    source_kind: FacadeSourceKind = "observed"


class FacadeLegendItemRead(FacadeLegendItemFile):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID
    revision_id: UUID
    status: FacadeStatus
    decided_by: UUID | None
    decided_at: datetime | None
    created_at: datetime


class FacadeGroups(BaseModel):
    """Группы вида. Общая легенда файла может встречаться и на отдельных видах."""

    model_config = ConfigDict(allow_inf_nan=False)

    elements_v2: list[FacadeElementV2] = Field(default_factory=list)
    curtain_walls: list[FacadeElementV2] = Field(default_factory=list)
    balconies: list[FacadeElementV2] = Field(default_factory=list)
    doors: list[FacadeElementV2] = Field(default_factory=list)
    plinths: list[FacadeElementV2] = Field(default_factory=list)
    blind_areas: list[FacadeElementV2] = Field(default_factory=list)
    bands: list[FacadeElementV2] = Field(default_factory=list)
    cladding_zones: list[FacadeElementV2] = Field(default_factory=list)
    legend_items: list[FacadeLegendItemFile] = Field(default_factory=list)
    ground_line_points: list[_Point] = Field(default_factory=list)

    def elements(self) -> list[FacadeElementV2]:
        return [
            *self.elements_v2,
            *self.curtain_walls,
            *self.balconies,
            *self.doors,
            *self.plinths,
            *self.blind_areas,
            *self.bands,
            *self.cladding_zones,
        ]


class _FacadePatch(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    system: FacadeCladdingSystem | None = None
    material_label: _Text | None = None
    status: FacadeStatus | None = None

    @model_validator(mode="after")
    def check_patch(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Не задано ни одного изменения")
        for field in self.model_fields_set - {"finish_thickness_mm", "reveal_depth_mm"}:
            if getattr(self, field) is None:
                raise ValueError(f"Поле {field} нельзя обнулить")
        return self


class FacadeLegendPatch(_FacadePatch):
    finish_thickness_mm: _PositiveMm | None = None
    reveal_depth_mm: _PositiveMm | None = None


class FacadeElementReclassifyRequest(_FacadePatch):
    element_kind: FacadeElementKind | None = None


class _BindingGeometry(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    orientation_deg: float | None = None
    axis_transform: _Data | None = None
    segments: list[_Data] | None = None
    depth_planes: list[_Data] | None = None
    storey_alignment: _Data | list[_Data] | None = None
    covered_edge_ids: list[_Text] | None = None


class FacadeBindingManualRequest(_BindingGeometry):
    model_config = ConfigDict(extra="forbid")

    group_key: _Text

    @model_validator(mode="before")
    @classmethod
    def check_json(cls, value: object) -> object:
        if has_nul(value):
            raise ValueError("Нулевой символ в данных привязки недопустим")
        return value


class FacadeBindingRead(_BindingGeometry):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    facade_view_id: UUID
    group_key: str | None
    binding_status: FacadeBindingStatus
    issues: list[_Data] | None
    decided_by: UUID | None
    decided_at: datetime | None
    updated_at: datetime
    created_at: datetime
