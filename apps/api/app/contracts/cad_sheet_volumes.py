"""Контракты предварительных объёмов монолита по листам и видам одной публикации масок."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SheetVolumeKind = Literal["slab", "zone", "beam", "capital", "upright"]


class _Draft(BaseModel):
    """Основание строки: движок и маски. Человек её не проверял."""

    generator_version: str
    masks_sha256: str
    accepted: Literal[False] = False


class CadSheetVolumeRowRead(_Draft):
    """Маски одного вида с общим размером: плита, участок, балки, капители, вертикали."""

    page: int
    view: str
    kind: SheetVolumeKind
    elements: list[str]
    area_m2: float | None
    size_mm: int | None = Field(description="Толщина плиты или высота вертикалей; иначе null")
    base_mm: int | None = Field(
        default=None, description="Толщина плиты под участком: в объём идёт разница"
    )
    plates: int = Field(description="Сколько плит посчитано строкой; высота пачки — уже сумма")
    volume_m3: float
    basis: str
    label_pt: list[float] | None = None
    above: str | None = Field(default=None, description="Лист, до плиты которого взята высота")
    repeated_m2: float | None = Field(
        default=None, description="Площадь, посчитанная на другом листе и вычтенная здесь"
    )
    repeated_sheet: str | None = Field(default=None, description="Лист, где она посчитана")


class CadSheetVolumeGapRead(BaseModel):
    """Не посчитано. Справочный объём в сумму не входит."""

    page: int
    view: str
    kind: SheetVolumeKind | Literal["sheet", "stairs", "review"]
    elements: list[str]
    reason: str
    area_m2: float | None = None
    candidate_mm: int | None = None
    candidate_m3: float | None = None


class CadSheetVolumeSheetRead(BaseModel):
    """Итог вида. Нет ключа в `volumes_m3` — не посчитано, а не ноль."""

    page: int
    view: str
    title: str | None
    floors: list[int]
    tops_mm: list[int]
    note: str | None
    volumes_m3: dict[SheetVolumeKind, float]
    total_m3: float | None
    gaps: int


class CadSheetVolumesRead(_Draft):
    """Черновик тома по маскам движка: не проверен человеком и не принят."""

    hold: str | None
    sheets: list[CadSheetVolumeSheetRead]
    rows: list[CadSheetVolumeRowRead]
    not_counted: list[CadSheetVolumeGapRead]
    unmasked_pages: list[int] = Field(
        description="Планы без единой опубликованной маски; причина — в `not_counted`"
    )
    other_pages: list[int] = Field(description="Листы без плана: разрезы, узлы, общие данные")
    volumes_m3: dict[SheetVolumeKind, float]
    total_m3: float | None
