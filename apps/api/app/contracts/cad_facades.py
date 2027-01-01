"""Контракты задания «Фасады» и ответы API (ADR-0048, ADR-0082).

Векторы и текст PDF дают кандидатов. Окна сопоставляют с проёмами плана в
`cad_facade_windows.py` и переносят в здание в `cad_building3d_windows.py`.
Версия v2 добавляет элементы оболочки и легенду. Координаты заданы в долях страницы
от левого верхнего угла с учётом поворота (ADR-0008), высоты в мм от ±0,000.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from app.contracts.cad_facades_v2 import (
    FACADES_SCHEMA_V2,
    FacadeBindingRead,
    FacadeElementV2,
    FacadeGroups,
    FacadeLegendItemFile,
    FacadeLegendItemRead,
)

FACADES_SCHEMA = "cad_facades.v1"
MAX_DECIDE_VIEWS = 500
MAX_REQUEST_PAGES = 1000

# Прямоугольник [x0, y0, x1, y1] в долях отображаемой страницы.
Box = tuple[float, float, float, float]
ViewStatus = Literal["candidate", "accepted", "rejected"]
ViewBody = Literal["vector", "raster"]
ScaleStatus = Literal["fitted", "weak", "text_only", "none"]
Decision = Literal["accept", "reject", "reset"]


class FacadeScale(BaseModel):
    """Вертикальная привязка вида `z = z0 - (y - y0) * k` по остриям отметок."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    status: ScaleStatus
    mm_per_pt: float | None = None
    residual_mm: float | None = None
    marks_used: int = 0


class FacadeAxis(BaseModel):
    """Марка оси под видом; `u_mm` - мм вдоль фасада от марки `axis_from`, `None` без привязки."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    label: str
    label_full: str | None = None
    x: float
    y: float
    u_mm: int | None = None


class FacadeMark(BaseModel):
    """Отметка по тексту; `tip` - острие знака (доли страницы), `None` - знака в векторах нет."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    value_mm: int
    text: str
    bbox: Box
    tip: tuple[float, float] | None = None
    used: bool = False
    fit_dev_mm: int | None = None


class FacadeFloor(BaseModel):
    """Подпись этажа («2 этаж», «тех. пространство»); `mark_mm` - отметка на той же высоте."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    label: str
    floor: int | None = None
    mark_mm: int | None = None
    label_z_mm: int | None = None
    bbox: Box


class FacadeWindow(BaseModel):
    """Окно векторного вида: горизонталь - мм от оси `axis_from`, высоты - мм от ±0,000."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    bbox: Box
    u0_mm: int | None = None
    u1_mm: int | None = None
    width_mm: int
    z_bottom_mm: int
    z_top_mm: int
    height_mm: int
    cells: int = 0
    hatch: int = 0
    sash: int = 0
    source: Literal["observed"]


class FacadeWindowFile(FacadeWindow):
    """У окна v2 может быть собственный ключ для переклассификации."""

    element_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("element_id", "id"),
        exclude_if=lambda v: v is None,
    )


class FacadeIssue(BaseModel):
    """Замечание генератора по файлу или по виду."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    code: str
    message: str
    page_index: int | None = None
    bbox: Box | None = None


class FacadeViewFile(FacadeGroups):
    """Вид из `facades.json`: кандидат, поля сверх контракта сервер не читает."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    id: str
    page_index: Annotated[int, Field(ge=0)]
    bbox: Box
    title: str
    axis_from: str | None = None
    axis_to: str | None = None
    corps: str | None = None
    section: str | None = None
    body: ViewBody
    image_cover: float | None = None
    scale: FacadeScale
    axes: list[FacadeAxis] = Field(default_factory=list)
    marks: list[FacadeMark] = Field(default_factory=list)
    floors: list[FacadeFloor] = Field(default_factory=list)
    windows: list[FacadeWindowFile] = Field(default_factory=list)
    issues: list[FacadeIssue] = Field(
        default_factory=list, validation_alias=AliasChoices("issues", "issues_v2")
    )


class FacadesSource(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    pdf_sha256: str
    pages: list[int] = Field(default_factory=list)


class FacadesFile(FacadeGroups):
    """У старых вызовов без поля schema сохраняется v1. В файле исполнителя оно обязательно."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False, serialize_by_alias=True)

    schema_version: Literal["cad_facades.v1", "cad_facades.v2"] = Field(
        default="cad_facades.v1", alias="schema"
    )
    generator_version: str
    source: FacadesSource
    views: list[FacadeViewFile]
    issues: list[FacadeIssue] = Field(
        default_factory=list, validation_alias=AliasChoices("issues", "issues_v2")
    )

    @model_validator(mode="before")
    @classmethod
    def ignore_v1_extensions(cls, data: object) -> object:
        """У v1 поля сверх прежнего контракта по-прежнему игнорируются."""
        if not isinstance(data, dict) or data.get("schema", FACADES_SCHEMA) != FACADES_SCHEMA:
            return data
        clean = {
            k: v for k, v in data.items() if k not in FacadeGroups.model_fields and k != "issues_v2"
        }
        if isinstance(clean.get("views"), list):
            clean["views"] = [cls._legacy_view(view) for view in clean["views"]]
        return clean

    @staticmethod
    def _legacy_view(view: object) -> object:
        if not isinstance(view, dict):
            return view
        clean = {
            k: v
            for k, v in view.items()
            if k not in FacadeGroups.model_fields and k not in ("issues", "issues_v2")
        }
        if isinstance(clean.get("windows"), list):
            clean["windows"] = [
                {k: v for k, v in window.items() if k in FacadeWindow.model_fields}
                if isinstance(window, dict)
                else window
                for window in clean["windows"]
            ]
        return clean

    def legend(self) -> dict[str, FacadeLegendItemFile]:
        items: dict[str, FacadeLegendItemFile] = {}
        for group in (self, *self.views):
            for item in group.legend_items:
                if items.setdefault(item.legend_key, item) != item:
                    raise ValueError("Противоречивые образцы с одним ключом легенды")
        return items

    def elements_for(self, view: FacadeViewFile) -> list[FacadeElementV2]:
        elements = [
            *view.elements(),
            *(item for item in self.elements() if item.view_id in (None, view.id)),
        ]
        for index, window in enumerate(view.windows):
            elements.append(
                FacadeElementV2(
                    element_id=window.element_id or f"window-{index}",
                    element_kind="window",
                    bbox=window.bbox,
                    u0_mm=window.u0_mm,
                    u1_mm=window.u1_mm,
                    z_bottom_mm=window.z_bottom_mm,
                    z_top_mm=window.z_top_mm,
                    width_mm=window.width_mm,
                    height_mm=window.height_mm,
                )
            )
        return elements

    @model_validator(mode="after")
    def check_v2(self) -> Self:
        if self.schema_version != FACADES_SCHEMA_V2:
            return self
        if any(item.source_kind == "manual_override" for item in self.legend().values()):
            raise ValueError("Ручную правку легенды вносит инженер")
        ids = {view.id for view in self.views}
        if len(ids) != len(self.views):
            raise ValueError("Ключ вида фасада должен быть уникальным")
        if self.ground_line_points and len(ids) != 1:
            raise ValueError("Линия земли требует одного вида")
        for item in self.elements():
            if item.view_id not in ids and not (item.view_id is None and len(ids) == 1):
                raise ValueError("Не определён вид элемента фасада")
        for view in self.views:
            elements = self.elements_for(view)
            if len({item.element_id for item in elements}) != len(elements):
                raise ValueError("Повтор ключа элемента фасада")
            if any(item.view_id not in (None, view.id) for item in elements):
                raise ValueError("Элемент относится к другому виду")
            if any(
                item.source_kind == "manual_override"
                or item.status != "candidate"
                or item.decided_by
                or item.decided_at
                for item in elements
            ):
                raise ValueError("Генератор не принимает решения за инженера")
        return self


# ------------------------------------------------------------------ запросы и ответы API


class FacadesJobCreate(BaseModel):
    """Постановка задания: ревизия с PDF и, если нужно, подмножество страниц (индексы с 0)."""

    model_config = ConfigDict(extra="forbid")

    revision_id: UUID
    page_indexes: list[Annotated[int, Field(ge=0)]] | None = Field(
        default=None, min_length=1, max_length=MAX_REQUEST_PAGES
    )


class FacadesDecide(BaseModel):
    """Решение человека по видам: принять, отклонить или вернуть в кандидаты."""

    model_config = ConfigDict(extra="forbid")

    view_ids: list[UUID] = Field(min_length=1, max_length=MAX_DECIDE_VIEWS)
    decision: Decision


class FacadesJobRead(BaseModel):
    job_id: UUID
    revision_id: UUID
    status: str
    attempt: int
    error_code: str | None
    error_message: str | None
    page_indexes: list[int] | None
    created_at: datetime
    finished_at: datetime | None


class FacadeViewRead(BaseModel):
    id: UUID
    job_id: UUID
    seq: int
    page_index: int
    view_key: str
    title: str
    axis_from: str | None
    axis_to: str | None
    corps: str | None
    section: str | None
    body: ViewBody
    scale_status: ScaleStatus
    mm_per_pt: float | None
    residual_mm: float | None
    bbox: Box
    axes: list[FacadeAxis]
    marks: list[FacadeMark]
    floors: list[FacadeFloor]
    windows: list[FacadeWindow]
    window_count: int
    status: ViewStatus
    decided_by: UUID | None
    decided_at: datetime | None
    elements_v2: list[FacadeElementV2] = Field(default_factory=list)
    issues_v2: list[FacadeIssue] = Field(default_factory=list)
    ground_line_points: list[tuple[float, float]] = Field(default_factory=list)


class FacadeIssueRead(BaseModel):
    code: str
    message: str
    page_index: int | None
    bbox: Box | None


class FacadesRead(BaseModel):
    """Последнее задание ревизии, кандидаты видов и замечания артефакта выполненного задания."""

    revision_id: UUID
    job: FacadesJobRead | None
    # Задание, чей результат лежит в `views` и `issues` (последнее выполненное).
    result_job_id: UUID | None
    views: list[FacadeViewRead]
    issues: list[FacadeIssueRead]
    legend_items: list[FacadeLegendItemRead] = Field(default_factory=list)
    bindings: list[FacadeBindingRead] = Field(default_factory=list)


class FacadesDecided(BaseModel):
    views: list[FacadeViewRead]
