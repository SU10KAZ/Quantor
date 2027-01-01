"""Контракты полистового статуса конструктива КР, масок и заданий монолита."""

from __future__ import annotations

import math
import re
from datetime import datetime
from itertools import pairwise
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)

MONOLITH_PAGES_SCHEMA = "cad_monolith.pages.v1"
MAX_REQUEST_PAGES = 1000
MAX_HINT_BBOXES = 64

MonolithStageMode = Literal[
    "full",
    "auto_masks",
    "axes_only",
    "calibrate_profile",
    "apply_profile",
    "ai_review",
]


def _validate_bbox_pt_list(boxes: list[list[float]]) -> list[list[float]]:
    if len(boxes) > MAX_HINT_BBOXES:
        raise ValueError(f"не более {MAX_HINT_BBOXES} рамок")
    cleaned: list[list[float]] = []
    for box in boxes:
        if len(box) != 4 or not all(
            isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
            for value in box
        ):
            raise ValueError("каждая рамка должна содержать 4 конечных числа")
        x0, y0, x1, y1 = (float(value) for value in box)
        if x1 <= x0 or y1 <= y0:
            raise ValueError("координаты рамки должны удовлетворять x1 > x0 и y1 > y0")
        cleaned.append([x0, y0, x1, y1])
    return cleaned


class CadMonolithSheetHints(BaseModel):
    """Подсказки для повторного прогона листа монолита КР (`--hints`)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    exclude_bboxes_pt: list[list[float]] = Field(default_factory=list, max_length=MAX_HINT_BBOXES)
    missing_wall_bboxes_pt: list[list[float]] = Field(
        default_factory=list, max_length=MAX_HINT_BBOXES
    )
    close_gap_px: int | None = Field(default=None, ge=1, le=15)
    max_cell_m2: float | None = Field(default=None, ge=0.3, le=12.0)

    @field_validator("exclude_bboxes_pt", "missing_wall_bboxes_pt")
    @classmethod
    def _check_bboxes_pt(cls, value: list[list[float]]) -> list[list[float]]:
        return _validate_bbox_pt_list(value)


MonolithAiFindingKind = Literal[
    "missing_wall",
    "missing_column",
    "missing_core",
    "false_element",
    "slab_gap",
]


class MonolithAiFinding(BaseModel):
    """Одно замечание Vision-правщика с нормализованной рамкой на изображении листа."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    kind: MonolithAiFindingKind
    bbox_norm: list[float] = Field(min_length=4, max_length=4)
    note: str = Field(max_length=300)

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        if "kind" not in out and "type" in out:
            out["kind"] = out.pop("type")
        if "note" not in out and "comment" in out:
            raw_note = out.pop("comment")
            out["note"] = raw_note[:300] if isinstance(raw_note, str) else raw_note
        return out

    @field_validator("bbox_norm")
    @classmethod
    def _check_bbox_norm(cls, value: list[float]) -> list[float]:
        if len(value) != 4 or not all(
            isinstance(item, int | float) and not isinstance(item, bool) and math.isfinite(item)
            for item in value
        ):
            raise ValueError("bbox_norm должен содержать 4 конечных числа")
        u0, v0, u1, v1 = (float(item) for item in value)
        if not (0.0 <= u0 < u1 <= 1.0 and 0.0 <= v0 < v1 <= 1.0):
            raise ValueError("bbox_norm: 0 <= u0 < u1 <= 1 и 0 <= v0 < v1 <= 1")
        return [u0, v0, u1, v1]


class MonolithAiReviewReport(BaseModel):
    """Структурированный ответ Vision-правщика по одному листу монолита КР."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    verdict: Literal["clean", "needs_correction"]
    summary: str = Field(max_length=600)
    findings: list[MonolithAiFinding] = Field(default_factory=list, max_length=40)

    @model_validator(mode="before")
    @classmethod
    def _normalize_verdict(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        if out.get("verdict") == "defects":
            out["verdict"] = "needs_correction"
        if isinstance(out.get("summary"), str) and len(out["summary"]) > 600:
            out["summary"] = out["summary"][:600]
        return out


class MonolithSheetMeta(BaseModel):
    """Метаданные листа из `monolith_pages.json`."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    kind: str | None = None
    mode: str | None = None
    title: str | None = None
    title_elevations: list[object] = Field(default_factory=list)


class MonolithAxesCoordBase(BaseModel):
    """Координатная база осей с ключами корпусов/секций."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    buildings: dict[str, object] = Field(default_factory=dict)


class MonolithAxesMeta(BaseModel):
    """Раздел `axes` страницы из `monolith_pages.json`."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    x_pt: dict[str, float] = Field(default_factory=dict)
    y_pt: dict[str, float] = Field(default_factory=dict)
    x_mm: dict[str, float] = Field(default_factory=dict)
    y_mm: dict[str, float] = Field(default_factory=dict)
    origin: dict[str, str] | None = None
    rotation_deg: int = 0
    # Наклон сетки: координаты осей заданы в пунктах, повёрнутых на этот угол.
    tilt_deg: float = Field(default=0.0, ge=-45.0, le=45.0, exclude_if=lambda v: not v)
    coord_base: MonolithAxesCoordBase | None = None


class MonolithScaleMeta(BaseModel):
    """Раздел `scale` страницы из `monolith_pages.json`."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    confirmed: bool = False
    mm_per_pt: float | None = None
    source: str | None = None
    engine_status: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _derive_confirmed_from_status(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        if "confirmed" not in data and data.get("status") == "confirmed":
            out = dict(data)
            out["confirmed"] = out.get("mm_per_pt") is not None
            return out
        return data


class MonolithElementFile(BaseModel):
    """Элемент конструктива страницы из `monolith_pages.json`."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False, populate_by_name=True)

    id: str
    element_class: str = Field(alias="class")
    area_m2: float | None = None
    polygons_pt: list[list[list[list[float]]]] = Field(default_factory=list)
    details: dict[str, object] = Field(default_factory=dict)

    @property
    def outside_grid(self) -> bool:
        """Вертикаль вне сетки осей: корпус и этаж вида ей не назначаются."""
        return self.details.get("outside_grid") is True

    @property
    def engine_part(self) -> bool:
        """Балка или участок толщины движка: дополняет плиту и её обводку не оспаривает."""
        return self.element_class == "beam" or "plate_mm" in self.details


class MonolithTotalFile(BaseModel):
    """Агрегированные счётчики по классу элементов на странице."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    n: int = Field(default=0, ge=0)
    area_m2: float | None = None


class MonolithMarkGrid(BaseModel):
    """Сетка по маркам осей: подписи марок, у которых не нашлось своей линии."""

    model_config = ConfigDict(extra="ignore")

    loose_marks: list[str] = Field(default_factory=list)


class MonolithRegionCandidateFile(BaseModel):
    """Сетка одного вида в исходных PDF pt. Не подтверждает масштаб листа."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    roi: int = Field(strict=True, ge=1, le=64)
    bounds_norm: list[float] = Field(min_length=4, max_length=4)
    axes: MonolithAxesMeta | None
    # Остальные сетки того же вида с другим наклоном.
    second_axes: list[MonolithAxesMeta] = Field(
        default_factory=list, max_length=8, exclude_if=lambda v: not v
    )
    building_axes: dict[str, MonolithAxesMeta]
    primary_building: str | None = None
    reason: str | None = None
    line_confirmed_marks: list[str] = Field(default_factory=list)
    marker_warnings: list[str] = Field(default_factory=list)
    # Только чтение для заметок листа: дамп страницы и его SHA у старых листов не меняются.
    multi_building: bool = Field(default=False, exclude=True)
    mark_grid: MonolithMarkGrid | None = Field(default=None, exclude=True)


class MonolithSlabFrame(BaseModel):
    """Локальное свидетельство из PDF, без назначения толщины элементу."""

    model_config = ConfigDict(allow_inf_nan=False)

    top_mm: int = Field(strict=True, ge=-999999, le=999999)
    thickness_mm: int = Field(strict=True, ge=10, le=9999)
    bounds_pt: tuple[float, float, float, float]
    element_id: str | None


class MonolithSlabFrames(BaseModel):
    title_levels_mm: list[int]
    frames: list[MonolithSlabFrame] = Field(max_length=256)
    unmatched: int = Field(ge=0)


_FLOOR_KEY_RE = re.compile(r"^[1-9]\d{0,2}$")


def _validate_confirmed_pages(value: object) -> list[int]:
    """Номера страниц согласных разрезов: порядок смысла не несёт, храним по возрастанию."""
    if not isinstance(value, list):
        raise ValueError("confirmed_pages должен быть списком")
    seen: set[int] = set()
    for item in value:
        if type(item) is not int or item < 1:
            raise ValueError("каждая страница должна быть целым числом от 1")
        if item in seen:
            raise ValueError("повторяющийся номер страницы в confirmed_pages")
        seen.add(item)
    return sorted(seen)


class MonolithSectionProof(BaseModel):
    """Верх/низ на листе плана, две подписи на независимом разрезе того же PDF."""

    model_config = ConfigDict(allow_inf_nan=False)

    page: int = Field(strict=True, ge=1)
    grid: str = Field(min_length=1, max_length=64)
    anchor_floors: tuple[int, int]
    labels_pt: tuple[tuple[float, float, float, float], tuple[float, float, float, float]]
    pairs_pt: list[tuple[tuple[float, float, float, float], tuple[float, float, float, float]]] = (
        Field(min_length=2, max_length=128)
    )
    # Страницы всех совпавших разрезов; у единственного разреза поля нет.
    confirmed_pages: list[int] = Field(
        default_factory=list, max_length=MAX_REQUEST_PAGES, exclude_if=lambda v: not v
    )

    @field_validator("confirmed_pages", mode="before")
    @classmethod
    def _check_confirmed_pages(cls, value: object) -> list[int]:
        return _validate_confirmed_pages(value)


class MonolithLineMark(BaseModel):
    """Подпись отметки в видимых pt."""

    model_config = ConfigDict(allow_inf_nan=False)

    top_mm: int = Field(strict=True, ge=-999999, le=999999)
    bounds_pt: tuple[float, float, float, float]


class MonolithLineRow(MonolithLineMark):
    """Отметка и соседние номера этажей одной строки."""

    labels: list[tuple[int, tuple[float, float, float, float]]]


class MonolithDepthGroup(BaseModel):
    """Локальный столбец над конкретной маркой толщины, даже при конфликте."""

    model_config = ConfigDict(allow_inf_nan=False)

    bounds_pt: tuple[float, float, float, float]
    thickness_mm: int = Field(strict=True, ge=10, le=9999)
    owners: list[str]
    rows: list[MonolithLineRow] = Field(max_length=64)
    nearby: list[MonolithLineMark]


class MonolithLevelTableRow(BaseModel):
    """Строка «Ведомости отметок»: этаж, верх и низ плиты с местом каждого числа на листе."""

    model_config = ConfigDict(allow_inf_nan=False)

    floor: int = Field(strict=True, ge=1, le=199)
    floor_pt: tuple[float, float, float, float]
    top_mm: int = Field(strict=True)
    top_pt: tuple[float, float, float, float]
    bottom_mm: int = Field(strict=True)
    bottom_pt: tuple[float, float, float, float]


class MonolithPlanEvidence(BaseModel):
    """Свидетельства отметок, этажей и толщин для одно-видового сеточного плана КР."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    roi: int = Field(strict=True, ge=1, le=64)
    floors: list[int] = Field(default_factory=list, max_length=64)
    thickness_mm: list[int] = Field(default_factory=list, max_length=32)
    tops_mm: dict[str, int] = Field(default_factory=dict)
    source: Literal["plan", "table", "section"] | None = None
    conflict: bool = False
    section: MonolithSectionProof | None = None
    labels_pt: list[tuple[float, float, float, float]] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    line_rows: list[MonolithLineRow] = Field(
        default_factory=list, max_length=64, exclude_if=lambda v: not v
    )
    depth_groups: list[MonolithDepthGroup] = Field(
        default_factory=list, max_length=32, exclude_if=lambda v: not v
    )
    level_table: list[MonolithLevelTableRow] = Field(
        default_factory=list, max_length=64, exclude_if=lambda v: not v
    )

    @field_validator("floors", mode="before")
    @classmethod
    def _check_floors(cls, value: object) -> list[int]:
        if not isinstance(value, list):
            raise ValueError("floors должен быть списком")
        seen: set[int] = set()
        cleaned: list[int] = []
        for item in value:
            if type(item) is not int or not 1 <= item <= 999:
                raise ValueError("каждый этаж должен быть целым числом от 1 до 999")
            if item in seen:
                raise ValueError("повторяющийся номер этажа в floors")
            seen.add(item)
            cleaned.append(item)
        return cleaned

    @field_validator("thickness_mm", mode="before")
    @classmethod
    def _check_thickness_mm(cls, value: object) -> list[int]:
        if not isinstance(value, list):
            raise ValueError("thickness_mm должен быть списком")
        cleaned: list[int] = []
        for item in value:
            if type(item) is not int or not 10 <= item <= 9999:
                raise ValueError("каждая толщина должна быть целым числом от 10 до 9999 мм")
            cleaned.append(item)
        return cleaned

    @field_validator("tops_mm", mode="before")
    @classmethod
    def _check_tops_mm(cls, value: object) -> dict[str, int]:
        if not isinstance(value, dict):
            raise ValueError("tops_mm должен быть словарём")
        if len(value) > 64:
            raise ValueError("не более 64 отметок в tops_mm")
        cleaned: dict[str, int] = {}
        for key, raw_val in value.items():
            if not isinstance(key, str) or not _FLOOR_KEY_RE.fullmatch(key):
                raise ValueError("ключ tops_mm должен быть положительным номером этажа")
            if type(raw_val) is not int or not -999999 <= raw_val <= 999999:
                raise ValueError("значение tops_mm должно быть целым числом в мм")
            cleaned[key] = raw_val
        return cleaned


class MonolithAxisSeries(BaseModel):
    """Проекции центров на нормаль к штриху. Числа не задают масштаб листа."""

    model_config = ConfigDict(allow_inf_nan=False)
    family: str = Field(min_length=1, max_length=4)
    suffix: str = Field(min_length=1, max_length=3)
    angle: float = Field(ge=0, le=180)
    positions: dict[str, float] = Field(min_length=3, max_length=128)
    controls: list[tuple[float, float, int]] = Field(max_length=4096)


class MonolithAxisStudy(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    roi: int = Field(ge=1, le=64)
    bounds_norm: tuple[float, float, float, float]
    title: str | None = Field(default=None, max_length=500)
    series: list[MonolithAxisSeries] = Field(min_length=1, max_length=512)
    candidate_mm_per_pt: float | None = Field(gt=0, le=500)


class MonolithOpeningReview(BaseModel):
    """Поисковый контур на линейном плане. Не внутреннее кольцо плиты."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    kind: Literal["symbol", "partial", "stairs"]
    ring_pt: list[tuple[float, float]] = Field(min_length=5, max_length=128)
    strong_sides: int = Field(strict=True, ge=0, le=4)
    witnesses: int = Field(strict=True, ge=2)
    stair_hold: (
        Literal["pitch", "break", "count", "alignment", "arrows", "landing", "outside", "overlap"]
        | None
    ) = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def check_ring(self) -> MonolithOpeningReview:
        ring = self.ring_pt
        if (
            ring[0] != ring[-1]
            or len(set(ring)) != len(ring) - 1
            or any((x == u) == (y == v) for (x, y), (u, v) in pairwise(ring))
            or (self.kind == "stairs" and (self.strong_sides or self.witnesses != 2))
            or (self.kind != "stairs" and (self.strong_sides < 2 or self.stair_hold is not None))
        ):
            raise ValueError("Недостоверный знак проёма")
        return self


class MonolithStairPair(BaseModel):
    """Рёбра в направлении подъёма; восстановленные позиции только в нижнем марше."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    axis: Literal[0, 1]
    lower_span_pt: tuple[float, float]
    upper_span_pt: tuple[float, float]
    lower_pt: list[float] = Field(min_length=6, max_length=32)
    upper_pt: list[float] = Field(min_length=6, max_length=32)
    inferred: list[int] = Field(min_length=1, max_length=19)
    back_pt: float

    @model_validator(mode="after")
    def check_pair(self) -> MonolithStairPair:
        low, high = self.lower_pt, self.upper_pt
        left, right = sorted((self.lower_span_pt, self.upper_span_pt))
        sign = 1 if low[-1] > low[0] else -1
        if (
            len(low) != len(high)
            or not left[0] < left[1] <= right[0] < right[1]
            or any((b - a) * sign <= 0 for row in (low, high[::-1]) for a, b in pairwise(row))
            or any((self.back_pt - t) * sign <= 0 for t in (low[-1], high[0]))
            or not 1 <= self.inferred[0] <= self.inferred[-1] < len(low) - 1
            or self.inferred != list(range(self.inferred[0], self.inferred[-1] + 1))
        ):
            raise ValueError("Несогласованные марши лестницы")
        return self

    def point(self, along: float, across: float) -> tuple[float, float]:
        return (along, across) if self.axis == 0 else (across, along)


_FrameCoord = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]


class CadMonolithAxisSpan(BaseModel):
    """Видимая часть оси от марки PDF, в долях повёрнутого листа. Только для сверки."""

    model_config = ConfigDict(extra="forbid")

    roi: int = Field(strict=True, ge=1, le=64)
    label: str = Field(min_length=1, max_length=32, pattern=r"^[^\s/]+(?:/[^\s/]+)?$")
    start: tuple[_FrameCoord, _FrameCoord]
    end: tuple[_FrameCoord, _FrameCoord]
    paired: bool = Field(strict=True)

    @model_validator(mode="after")
    def check_line(self) -> CadMonolithAxisSpan:
        if (self.start[0] == self.end[0]) == (self.start[1] == self.end[1]):
            raise ValueError("Нужен горизонтальный или вертикальный отрезок оси")
        if "/" not in self.label and not self.paired:
            raise ValueError("Для общей оси нужны две марки")
        return self


class MonolithRasterStair(BaseModel):
    """Поисковая зона по штрихам и знаку разрыва. Не пара маршей."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    roi: int = Field(strict=True, ge=1, le=64)
    bounds_pt: tuple[float, float, float, float]

    @model_validator(mode="after")
    def check_bounds(self) -> MonolithRasterStair:
        x, y, u, v = self.bounds_pt
        if not (0 <= x < u and 0 <= y < v):
            raise ValueError("Пустая область проверки лестницы")
        return self


class MonolithViewProfile(BaseModel):
    """Из профиля вида читаются только признаки для заметок листа."""

    model_config = ConfigDict(extra="ignore")

    review_truncated: bool = False
    capital_note: str | None = None
    mixed_hatch_step: bool = False


class MonolithPlanPlate(BaseModel):
    """Толщина и верх плиты вида с основанием движка. Нет толщины — есть причина."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    mm: int | None = Field(default=None, strict=True, gt=0)
    top_mm: int | None = Field(default=None, strict=True)
    # same_fill: своей подписи нет, толщина соседнего места той же заливки за стеной.
    source: Literal["region", "label", "same_fill"] | None = None
    label_pt: list[float] | None = None
    labels_mm: list[int] = Field(default_factory=list)
    zones: list[int] = Field(default_factory=list)
    unresolved: list[int] = Field(default_factory=list)
    reason: str | None = None
    confirmed: bool = True
    candidate_mm: int | None = Field(default=None, strict=True, gt=0)


class MonolithPlanUpright(BaseModel):
    """Высота части вертикали за все плиты вида или причина; `above` — лист основания."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    # Доля площади: над стеной бывают плиты разных уровней.
    share: float = Field(default=1.0, gt=0, le=1)
    height_mm: int | None = Field(default=None, strict=True, gt=0)
    above: str | None = None
    continues: bool = False
    above_unconfirmed: bool = False
    # Толщина плиты над вертикалью принята по соседней заливке того же пути.
    above_same_fill: bool = False
    reason: str | None = None
    candidate_mm: int | None = Field(default=None, strict=True, gt=0)


class MonolithPlanRepeat(BaseModel):
    """Место элемента на одной отметке, посчитанное на более раннем листе."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    top_mm: int = Field(strict=True)
    sheet: str
    area_m2: float = Field(gt=0)


class MonolithPlanView(BaseModel):
    """Вид листа для счёта: заголовок, этажи, отметка каждой плиты вида."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    roi: int | None = Field(default=None, strict=True, ge=1)
    title: str | None = None
    # Заголовок взят из штампа листа; пусто — напечатан у самого плана.
    title_source: Literal["stamp"] | None = None
    floors: list[int] = Field(default_factory=list)
    tops_mm: list[int] = Field(default_factory=list)
    source: Literal["title", "label", "label_column", "table", "section"] | None = None
    # При прочитанных отметках — не доказаны место или отметка вида: он только справка.
    reason: str | None = None
    note: str | None = None
    # Лист без корпуса или общий для корпусов сопоставлен с листами разных корпусов.
    part_note: str | None = None
    plates: dict[str, MonolithPlanPlate] = Field(default_factory=dict)
    # Повтор из высоты и доли вертикали уже вычтен; пустой список — вертикаль повторена вся.
    uprights: dict[str, list[MonolithPlanUpright]] = Field(default_factory=dict)
    # По одной записи на отметку: у пачки этажей повторяется отдельный этаж.
    repeats: dict[str, list[MonolithPlanRepeat]] = Field(default_factory=dict)


class MonolithPlanViews(BaseModel):
    """Сведения движка для счёта объёма. Маски от них не зависят."""

    model_config = ConfigDict(extra="ignore")

    views: list[MonolithPlanView] = Field(default_factory=list)
    without_masks: list[str] = Field(default_factory=list)
    # Номер рамки и заголовок: маски есть, но масштабов у вида несколько.
    unscaled: dict[str, str] = Field(default_factory=dict)
    failed: str | None = None


class MonolithDiagnosticsFile(BaseModel):
    """Диагностика геометрии страницы из `monolith_pages.json`."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    page_size_pt: list[float] = Field(default_factory=list)
    rotation: int = 0
    line_warning: str | None = None
    # Только чтение: на листе две группы шагов штриховки, редкая отдана на проверку.
    mixed_hatch_step: bool = Field(default=False, exclude=True)
    view_fallback: str | None = None
    # Повторная проверка защищённого листа отклонила масштаб: маска оставлена прежней.
    protected_scale_rejection: str | None = Field(
        default=None, max_length=100, exclude_if=lambda v: v is None
    )
    raster_limit_roi: int | None = Field(
        default=None, strict=True, ge=1, le=64, exclude_if=lambda v: v is None
    )
    axis_series: list[MonolithAxisStudy] = Field(default_factory=list, max_length=64)
    axis_spans: list[CadMonolithAxisSpan] = Field(
        default_factory=list, max_length=512, exclude_if=lambda v: not v
    )
    raster_stairs: list[MonolithRasterStair] = Field(
        default_factory=list, max_length=128, exclude_if=lambda v: not v
    )
    raster_stair_holds: list[int] = Field(
        default_factory=list, max_length=64, exclude_if=lambda v: not v
    )
    axis_checks: list[MonolithRegionCandidateFile] = Field(
        default_factory=list, max_length=64, exclude_if=lambda v: not v
    )
    directed_roi: int | None = Field(default=None, strict=True, ge=1, le=64)
    slab_frames: MonolithSlabFrames | None = None
    plan_evidence: MonolithPlanEvidence | None = None
    opening_reviews: list[MonolithOpeningReview] = Field(
        default_factory=list, max_length=256, exclude_if=lambda v: not v
    )
    opening_review_failed: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    stair_pairs: list[MonolithStairPair] = Field(
        default_factory=list, max_length=64, exclude_if=lambda v: not v
    )
    vertical_classes: dict[str, dict[str, object]] = Field(default_factory=dict)
    view_scales: dict[str, MonolithScaleMeta] = Field(default_factory=dict)
    # Виды с отказом: соседние планы листа построены, причина осталась за видом.
    view_skipped: dict[str, str] = Field(
        default_factory=dict, max_length=64, exclude_if=lambda v: not v
    )
    # Только чтение: дамп страницы и его SHA у старых листов не меняются.
    view_profiles: dict[str, MonolithViewProfile] = Field(default_factory=dict, exclude=True)
    plan_views: MonolithPlanViews | None = Field(default=None, exclude=True)
    window_pt: list[float] | None = None
    region_candidates: list[MonolithRegionCandidateFile] = Field(
        default_factory=list, max_length=64
    )

    @field_validator("plan_views", mode="wrap")
    @classmethod
    def _plan_views_apart(
        cls, value: object, handler: ValidatorFunctionWrapHandler
    ) -> MonolithPlanViews | None:
        """Негодное поле счёта отменяет счёт своего листа, а не маски тома."""
        try:
            read: MonolithPlanViews | None = handler(value)
        except ValidationError:
            return MonolithPlanViews(failed="contract")
        return read


class MonolithPageFile(BaseModel):
    """Одна запись `pages[]` файла `monolith_pages.json`."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    page: Annotated[int, Field(ge=1)]
    status: str
    sheet: MonolithSheetMeta
    scale: MonolithScaleMeta | None = None
    axes: MonolithAxesMeta | None = None
    elements: list[MonolithElementFile] = Field(default_factory=list)
    totals: dict[str, MonolithTotalFile] = Field(default_factory=dict)
    diagnostics: MonolithDiagnosticsFile = Field(default_factory=MonolithDiagnosticsFile)


class MonolithSectionFile(BaseModel):
    """Рамки выносок на визуальном листе разреза; высоты в мм."""

    model_config = ConfigDict(allow_inf_nan=False)
    page: int = Field(strict=True, ge=1)
    labels: dict[int, list[tuple[float, float, float, float]]] = Field(max_length=2048)
    # Страницы всех совпавших разрезов; у единственного разреза поля нет.
    confirmed_pages: list[int] = Field(
        default_factory=list, max_length=MAX_REQUEST_PAGES, exclude_if=lambda v: not v
    )

    @field_validator("confirmed_pages", mode="before")
    @classmethod
    def _check_confirmed_pages(cls, value: object) -> list[int]:
        return _validate_confirmed_pages(value)

    @model_validator(mode="after")
    def check_labels(self) -> MonolithSectionFile:
        for boxes in self.labels.values():
            if not 1 <= len(boxes) <= 2 or not all(
                0 <= a < c <= 1 and 0 <= b < d <= 1 for a, b, c, d in boxes
            ):
                raise ValueError("Неверные рамки отметки разреза")
            if len(boxes) == 2 and boxes[0][2] >= boxes[1][0]:
                raise ValueError("Нет двух независимых подписей")
        return self


class MonolithPagesFile(BaseModel):
    """Выходной файл `monolith_pages.json`; поле `schema` проверяется до разбора модели."""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    generator_version: str
    sections: dict[str, MonolithSectionFile] = Field(default_factory=dict, max_length=512)
    pages: list[MonolithPageFile] = Field(default_factory=list)


class CadMonolithJobCreate(BaseModel):
    """Постановка задания `cad_monolith`: подмножество страниц (1-based) и принудительный запуск."""

    model_config = ConfigDict(extra="forbid")

    page_indexes: list[Annotated[int, Field(ge=1)]] | None = Field(
        default=None, min_length=1, max_length=MAX_REQUEST_PAGES
    )
    force: bool = False
    hints: CadMonolithSheetHints | None = None
    run_ai_review: bool = False
    max_iterations: int = Field(default=3, ge=1, le=5)
    stage_mode: MonolithStageMode | None = None
    previous_job_id: UUID | None = None

    @model_validator(mode="after")
    def _validate_ai_review_single_page(self) -> CadMonolithJobCreate:
        if self.previous_job_id is not None and self.stage_mode != "auto_masks":
            raise ValueError("Повтор по опубликованному заданию доступен только для авторазбора")
        if self.stage_mode == "auto_masks" and (
            self.page_indexes is not None or self.hints is not None or self.run_ai_review
        ):
            raise ValueError("Автоматический разбор КР выполняется по всему тому без подсказок")
        if self.stage_mode == "ai_review":
            self.run_ai_review = True
        if self.run_ai_review and (self.page_indexes is None or len(self.page_indexes) != 1):
            raise ValueError("ИИ-доработка запускается строго по одному листу")
        return self


class CadMonolithJobRead(BaseModel):
    """Состояние задания `cad_monolith`."""

    job_id: UUID
    revision_id: UUID
    status: str
    attempt: int
    error_code: str | None
    error_message: str | None
    page_indexes: list[int] | None
    stage_mode: str | None = None
    created_at: datetime
    finished_at: datetime | None


class CadMonolithFrame(BaseModel):
    """Рамка на видимой странице PDF, доли от левого верхнего угла."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    bbox_norm: tuple[_FrameCoord, _FrameCoord, _FrameCoord, _FrameCoord]
    comment: str = Field(min_length=1, max_length=1000, pattern=r"^[^\x00]+$")
    snapshot_id: UUID | None = None
    edge_ids: list[Annotated[str, Field(pattern=r"^\d+:\d+:\d+:\d+$", max_length=80)]] = Field(
        default_factory=list, max_length=64
    )

    @model_validator(mode="after")
    def check_frame(self) -> CadMonolithFrame:
        x0, y0, x1, y1 = self.bbox_norm
        if x0 >= x1 or y0 >= y1:
            raise ValueError("Отметьте прямоугольную область на листе")
        if self.edge_ids and not self.snapshot_id:
            raise ValueError("Линии PDF можно выбрать, когда построены контуры тома")
        return self


class CadMonolithFrameRead(CadMonolithFrame):
    resolved: bool = False


class CadGuideAnswer(BaseModel):
    """Один вопрос в пределах неизменной публикации. Замечание передаётся вместе с рамкой."""

    model_config = ConfigDict(extra="forbid")
    snapshot_id: UUID
    question: str = Field(pattern=r"^(step|frame|mask):[0-9]+$", max_length=32)
    expected_version: int = Field(ge=0)


class CadGuideProgress(BaseModel):
    """Ноль — сверено, положительное число — номер сохранённой рамки."""

    snapshot_id: UUID
    version: int
    answers: dict[str, int]


class CadMonolithSheetRead(BaseModel):
    """Статус конструктива и маскирования монолита по одному листу ревизии."""

    id: UUID
    revision_id: UUID
    page_index: int
    sheet_kind: str
    extraction_mode: str
    mask_status: str
    building_keys: list[str]
    title: str | None
    elevation_m: float | None
    counts: dict[str, int]
    areas_m2: dict[str, float]
    has_masks: bool
    has_mask_3d: bool = False
    has_axes: bool = False
    scale_confirmed: bool = False
    has_plan_region: bool = False
    ai_reviewed: bool = False
    qa_notes: list[str]
    guide_progress: CadGuideProgress | None = None
    review_frames: list[CadMonolithFrameRead] = Field(default_factory=list)
    marks: list[str] = Field(
        default_factory=list,
        description="Неснятые отметки человека на листе без масок: держат лист в томе",
    )
    updated_at: datetime


class CadMonolithProfileSummaryRead(BaseModel):
    """Сводка активного профиля стиля тома КР (`volume_profile.v1`)."""

    name: str
    source: str
    sha256: str
    sample_pages: list[int] = Field(default_factory=list)
    overridden_keys: list[str] = Field(default_factory=list)
    job_id: UUID | None = None


class CadMonolithStageStatusRead(BaseModel):
    """Состояние одного этапа 4-этапного конвейера подготовки монолита КР."""

    stage: int
    key: str
    title: str
    status: Literal["not_started", "running", "ready", "needs_review", "frozen"]
    done: int = 0
    total: int = 0
    detail: str | None = None


class CadMonolithPipelineStagesRead(BaseModel):
    """Сводка прогресса 4 этапов конвейера монолита КР по ревизии."""

    recognition_plan_pages: int = 0
    scaled_pages: int = 0
    axes_pages: int = 0
    masked_pages: int = 0
    ai_reviewed_pages: int = 0
    approved_pages: int = 0
    reconciliation_frozen: bool = True
    reconciliation_unlocked: bool = False
    stages: list[CadMonolithStageStatusRead] = Field(default_factory=list)


class CadMonolithRevisionRead(BaseModel):
    """Сводка и список листов монолита КР по ревизии."""

    revision_id: UUID
    total_sheets: int
    ready_count: int
    review_count: int
    approved_count: int
    failed_count: int
    sheets: list[CadMonolithSheetRead]
    latest_job: CadMonolithJobRead | None = None
    published_job_id: UUID | None = None
    active_profile: CadMonolithProfileSummaryRead | None = None
    pipeline_stages: CadMonolithPipelineStagesRead | None = None
    published_stage_mode: str | None = None
    edited_sheets: int = Field(
        default=0, description="Листы с действующими замечаниями или отметками проверки людей"
    )
    generator_version: str | None = Field(
        default=None, description="Версия движка действующей публикации; null — неизвестна"
    )
    current_generator_version: str | None = Field(
        default=None, description="Закреплённая версия движка для нового запуска"
    )
    masks_built_at: datetime | None = None


class CadMonolithAxesRead(BaseModel):
    """Координатная сетка осей листа для наложения на Canvas2D."""

    x_pt: dict[str, float] = Field(default_factory=dict)
    y_pt: dict[str, float] = Field(default_factory=dict)
    x_mm: dict[str, float] = Field(default_factory=dict)
    y_mm: dict[str, float] = Field(default_factory=dict)
    origin_x_axis: str | None = None
    origin_y_axis: str | None = None
    rotation_deg: int = 0
    # Наклонная сетка: координаты осей заданы в пунктах, повёрнутых на этот угол.
    tilt_deg: float = Field(default=0.0, exclude_if=lambda v: not v)


class CadMonolithRegionGridRead(BaseModel):
    """Локальная сетка вида в PDF pt. Пустая сетка сохраняет причину отказа."""

    roi: int
    building: str | None
    axes: CadMonolithAxesRead | None
    warnings: list[str]
    mm_per_pt: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    scale_source: str | None = None


class CadMonolithMaskElementRead(BaseModel):
    """Один распознанный элемент конструктива с полигонами в координатах страницы (pt)."""

    id: str
    element_class: str
    area_m2: float | None = None
    polygons_pt: list[list[list[list[float]]]]
    details: dict[str, object] = Field(default_factory=dict)


class CadMonolithSheetMasksRead(BaseModel):
    """Полигоны масок монолита КР для одного листа ревизии."""

    revision_id: UUID
    page_index: int
    sheet_kind: str
    mask_status: str
    page_size_pt: list[float]
    rotation: int
    window_pt: list[float] | None
    elements: list[CadMonolithMaskElementRead]
    axes: CadMonolithAxesRead | None = None
    scale_confirmed: bool = False
    scale_source: str | None = None
    mm_per_pt: float | None = None
    plan_regions_norm: list[list[float]] = Field(default_factory=list)
    region_grids: list[CadMonolithRegionGridRead] = Field(default_factory=list)
    axis_spans: list[CadMonolithAxisSpan] = Field(default_factory=list, max_length=512)
    depth_groups: list[MonolithDepthGroup] = Field(default_factory=list)
    depth_conflict: bool | None = None
    generator_version: str | None = Field(
        default=None, description="Версия движка, построившая эти контуры; null — неизвестна"
    )
    current_generator_version: str | None = Field(
        default=None, description="Закреплённая версия движка для нового запуска"
    )
    masks_built_at: datetime | None = None


class CadMonolithSheetUpdate(BaseModel):
    """Обновление статуса проверки и замечаний по листу монолита."""

    mask_status: Literal["ready", "needs_review", "approved"]
    expected_updated_at: datetime | None = None
    qa_notes: list[str] | None = None
    guide_answer: CadGuideAnswer | None = None
    add_frame: CadMonolithFrame | None = None
    clear_marks: bool = Field(
        default=False, description="Снять отметки человека с листа, на котором нет масок"
    )

    @model_validator(mode="after")
    def check_comment(self) -> CadMonolithSheetUpdate:
        if self.guide_answer and (
            self.mask_status == "approved"
            or self.expected_updated_at is None
            or self.qa_notes is not None
            or self.clear_marks
            or (self.add_frame and self.add_frame.snapshot_id != self.guide_answer.snapshot_id)
        ):
            raise ValueError("Укажите версию листа и ответ для той же публикации без приёмки")
        if self.clear_marks and (
            self.mask_status != "needs_review"
            or self.expected_updated_at is None
            or self.qa_notes is not None
            or self.add_frame is not None
        ):
            raise ValueError("Снятие отметок: укажите версию листа и только статус «На проверке»")
        if self.add_frame and (
            self.mask_status != "needs_review"
            or self.expected_updated_at is None
            or self.qa_notes is not None
        ):
            raise ValueError("Укажите версию листа и статус «На проверке» без замены QA")
        return self
