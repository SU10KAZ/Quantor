"""Высоты для просмотра пробной сборки. Не подтверждают конструкцию или объём."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CadDraftHeightEvidence(BaseModel):
    """Проверка двух отметок по ведомости и разрезу конкретного интервала."""

    next_top_mm: int
    matched: bool
    clear_mm: list[Annotated[int, Field(gt=0)]]
    pages: list[Annotated[int, Field(gt=0)]]
    notes: list[str]


class CadDraftHeightEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: UUID
    inputs_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    previous_version: int = Field(strict=True, ge=0)
    level: str = Field(pattern=r"^[1-9]\d{0,5}\.[1-9]\d{0,2}:-?\d{1,7}$")
    action: Literal["apply", "undo"]
    height_mm: int | None = Field(default=None, strict=True, gt=0, le=100000)
    thickness_mm: int | None = Field(default=None, strict=True, gt=0, le=10000)
    # None — весь этаж; индексы с нуля в verticals_m конкретного вида и уровня.
    parts: list[Annotated[int, Field(strict=True, ge=0)]] | None = Field(
        default=None, min_length=1, max_length=10000
    )
    source: str = Field(default="", max_length=256)


class CadDraftLevelHeightRead(BaseModel):
    thickness_mm: int | None
    # Только для отображения гипотезы; не участвует в ограничениях ручной правки.
    suggested_thickness_mm: int | None = Field(default=None, gt=0, le=10000)
    height_mm: int | None
    manual: bool
    parts_mm: dict[str, int]
    next_label: str | None
    next_top_mm: int | None
    next_thickness_mm: int | None
    suggested_mm: int | None
    can_undo: bool
    source: str


class CadDraftHeightsRead(BaseModel):
    inputs_sha256: str
    version: int
    levels: dict[str, CadDraftLevelHeightRead]
