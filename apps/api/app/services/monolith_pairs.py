"""Какой вид КР лежит на плане АР: посадки, доля общего бетона, секции-близнецы (ADR-0074).

Решения об этаже здесь нет: его выносит отчёт. Хранятся только числа - маски плана весят мегабайты.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final
from uuid import UUID

from app.services import axes_proof, monolith_compare, plan_raster
from app.services.cad_building3d import SITE_MIN_AXES, SITE_SAME_LEVEL_MM
from app.services.cad_monolith_flags import Flagged
from app.services.cad_sheet_axes import AmbiguousError, SheetView, SkipError
from app.services.monolith_compare import PARTIAL_SHARE, ArSheet, Comparison, Concrete, Fit, Seated
from app.services.plan_raster import Mask

# Марки осей без номера секции у типовых секций одинаковые: своя секция - та, где совпало не меньше
# половины бетона.
PROOF_SHARE: Final = 0.5

# Год и месяц выпуска листа по штампу.
Dated = tuple[int, int]


class HoldReason(StrEnum):
    """Причины, по которым нельзя автоматически сопоставить элементы АР и КР."""

    AXES_TOO_FEW = "AXES_TOO_FEW"
    AXES_ONE_DIRECTION = "AXES_ONE_DIRECTION"
    AXES_UNCONFIRMED_AR = "AXES_UNCONFIRMED_AR"
    AXES_UNCONFIRMED_KR = "AXES_UNCONFIRMED_KR"
    AXES_RESIDUAL_EXCEEDED = "AXES_RESIDUAL_EXCEEDED"
    AXES_AMBIGUOUS_SEAT = "AXES_AMBIGUOUS_SEAT"
    AXES_SHARED_WITH_OTHER_BUILDING = "AXES_SHARED_WITH_OTHER_BUILDING"
    SCALE_UNCONFIRMED = "SCALE_UNCONFIRMED"
    MULTIPLE_CORPS_ON_VIEW = "MULTIPLE_CORPS_ON_VIEW"
    UNSUPPORTED_ROTATION = "UNSUPPORTED_ROTATION"
    SHEET_TEAR_AMBIGUOUS = "SHEET_TEAR_AMBIGUOUS"
    LEVEL_MISSING_AR = "LEVEL_MISSING_AR"
    LEVEL_MISSING_KR = "LEVEL_MISSING_KR"
    FLOOR_IDENTITY_CONFLICT = "FLOOR_IDENTITY_CONFLICT"
    UNREAD_KR_SHEET_OR_VOLUME = "UNREAD_KR_SHEET_OR_VOLUME"
    PARTIAL_SHEET_COVERAGE = "PARTIAL_SHEET_COVERAGE"
    TWIN_SECTION_AMBIGUOUS = "TWIN_SECTION_AMBIGUOUS"
    INVALID_PLAN_EXTENT = "INVALID_PLAN_EXTENT"
    TRACK_C_ELEMENT_MISSING = "TRACK_C_ELEMENT_MISSING"


def hold_reason_for_fit_error(error: SkipError | plan_raster.PlanSizeError | str) -> HoldReason:
    """Отказы посадки и чтения вида. В Pairs.fits и KrView.problem остался только текст."""
    if isinstance(error, AmbiguousError):
        return HoldReason.AXES_AMBIGUOUS_SEAT
    if isinstance(error, plan_raster.PlanSizeError):
        return HoldReason.INVALID_PLAN_EXTENT
    text = str(error)
    if text.startswith("Место неоднозначно"):
        return HoldReason.AXES_AMBIGUOUS_SEAT
    if text.startswith(("Общих марок осей", "На виде нет сетки осей")):
        return HoldReason.AXES_TOO_FEW
    if text.startswith(("Общие марки осей только по одной", "На виде нет марок осей по обеим")):
        return HoldReason.AXES_ONE_DIRECTION
    if text.startswith(("Общие марки осей не сходятся", "Сошлось марок осей")):
        return HoldReason.AXES_RESIDUAL_EXCEEDED
    if text.startswith("На виде сетки нескольких корпусов"):
        return HoldReason.MULTIPLE_CORPS_ON_VIEW
    if text.startswith("Масштаб вида"):
        return HoldReason.SCALE_UNCONFIRMED
    if text.startswith(("Неподдерживаемый поворот", "Поворот вида", "Поворот листа")):
        return HoldReason.UNSUPPORTED_ROTATION
    if text.startswith("Лист с разрывом"):
        return HoldReason.SHEET_TEAR_AMBIGUOUS
    if text.startswith("Габарит контуров"):
        return HoldReason.INVALID_PLAN_EXTENT
    return HoldReason.UNREAD_KR_SHEET_OR_VOLUME


@dataclass(frozen=True, slots=True)
class ArFloor:
    key: str
    group_key: str
    group_label: str
    label: str
    number: int | None
    # Верх плиты; не определён - `None`.
    level_mm: int | None
    revision_id: UUID
    page: int
    typical: bool
    # Признак доказанной посадки листа в «Здании» (`alignment_axes_confirmed`).
    axes_confirmed: bool | None
    dated: Dated | None
    sheet: ArSheet
    # Секции здания и уровень без номера (техэтаж, кровля); не известны - пусто.
    sections: frozenset[int] = frozenset()
    special: str | None = None
    # Доказано ли место здания на объекте: только тогда его оси сравнимы с осями соседа.
    placed: bool = False


@dataclass(frozen=True, slots=True)
class KrView:
    key: str
    document_id: UUID
    revision_id: UUID
    filename: str
    page: int
    title: str | None
    floors: tuple[int, ...]
    levels_mm: tuple[int, ...]
    status: str
    dated: Dated | None
    # Оси, масштаб и маски вида; не прочитаны - `None` и причина.
    view: SheetView | None
    problem: str | None = None
    # Стены, колонны и плиты вида; в самом `view` элементов нет.
    concrete: tuple[Concrete, ...] = ()
    # Марки вида с признаком «подтверждена линией»; признака нет - `None`.
    flagged: Flagged | None = None
    warnings: tuple[str, ...] = ()
    # Все номера, к которым подпись позволяет отнести лист (`floors` - названные прямо).
    hints: tuple[int, ...] = ()
    sections: frozenset[int] = frozenset()
    special: str | None = None

    @property
    def name(self) -> str:
        return f"{self.filename}, стр. {self.page}"

    @property
    def numbers(self) -> tuple[int, ...]:
        return self.floors or self.hints

    @property
    def unread(self) -> str | None:
        """Почему лист не может встать в пару ни с одним этажом."""
        if self.view is None:
            return self.problem or "Лист не прочитан"
        return None if self.levels_mm else "Не прочитана отметка плиты"

    @property
    def unread_reason(self) -> HoldReason | None:
        """У непрочитанного листа нельзя судить об отсутствии отметки."""
        if self.view is None:
            return HoldReason.UNREAD_KR_SHEET_OR_VOLUME
        return None if self.levels_mm else HoldReason.LEVEL_MISSING_KR


def near_level(level_mm: int, view: KrView) -> int | None:
    """Отметка плиты вида, которая совпала с отметкой этажа."""
    best = min(view.levels_mm, key=lambda top: abs(top - level_mm), default=None)
    return best if best is not None and abs(best - level_mm) <= SITE_SAME_LEVEL_MM else None


def at_level(floor: ArFloor, view: KrView) -> bool:
    return floor.level_mm is not None and near_level(floor.level_mm, view) is not None


@dataclass(slots=True)
class Pairs:
    """Посадки и сравнения: этажи одного типового листа считаются один раз. Хранятся только числа:
    маски сотен пар - это сотни мегабайт, поэтому они живут внутри одного сравнения."""

    floors: Sequence[ArFloor]
    # Тома КР, из которых не прочитан ни один лист.
    unread_volumes: tuple[str, ...] = ()
    fits: dict[tuple[str, str], Fit | str] = field(default_factory=dict)
    shares: dict[tuple[str, str], float] = field(default_factory=dict)
    results: dict[tuple[str, ...], Comparison | str] = field(default_factory=dict)
    # Марка -> здания, на планах которых она есть: ключ, доказано ли место, ось.
    marks: dict[str, list[tuple[str, bool, axes_proof.Line]]] = field(init=False)
    # Монолит последнего плана АР: соседние виды сверяются с одним и тем же планом.
    _solid: tuple[str, Mask] | None = None

    def __post_init__(self) -> None:
        self.marks = defaultdict(list)
        for floor in {floor.sheet.key: floor for floor in self.floors}.values():
            for line in floor.sheet.lines:
                self.marks[line.label].append((floor.group_key, floor.placed, line))

    def fit(self, sheet: ArSheet, view: KrView) -> Fit | str:
        """Место вида на осях листа АР или причина, почему не встал."""
        key = (sheet.key, view.key)
        if key not in self.fits:
            if view.view is None:
                self.fits[key] = view.problem or "Лист не прочитан"
            else:
                try:
                    self.fits[key] = monolith_compare.fit(sheet, view.view)
                except SkipError as exc:
                    self.fits[key] = str(exc)
        return self.fits[key]

    def _seated(self, sheet: ArSheet, view: KrView) -> Seated | None:
        found = self.fit(sheet, view)
        if isinstance(found, str) or view.view is None:
            return None
        return monolith_compare.seated(found.seat, view.view, view.concrete, view.flagged)

    def share(self, sheet: ArSheet, view: KrView) -> float:
        """Доля общего бетона вида и плана АР."""
        key = (sheet.key, view.key)
        if key not in self.shares:
            if self._solid is None or self._solid[0] != sheet.key:
                self._solid = sheet.key, plan_raster.fill(sheet.monolith)
            seated = self._seated(sheet, view)
            self.shares[key] = (
                0.0 if seated is None else monolith_compare.on_place(self._solid[1], sheet, seated)
            )
        return self.shares[key]

    def here(self, sheet: ArSheet, view: KrView) -> bool:
        """На месте ли вид этого плана: по маркам с номером секции или по совпавшему бетону."""
        found = self.fit(sheet, view)
        if isinstance(found, str):
            return False
        return found.numbered >= SITE_MIN_AXES or self.share(sheet, view) >= PROOF_SHARE

    def twin(self, floor: ArFloor, view: KrView) -> str | None:
        """Другое здание, которому вид на его отметке подходит так же: и по осям, и по бетону."""
        mine = self.fit(floor.sheet, view)
        if isinstance(mine, str):
            return None
        for other in self.floors:
            if other.group_key == floor.group_key or not (
                other.level_mm is None or near_level(other.level_mm, view) is not None
            ):
                continue
            theirs = self.fit(other.sheet, view)
            if isinstance(theirs, str) or self.share(other.sheet, view) < PROOF_SHARE:
                continue
            if not (floor.placed and other.placed and monolith_compare.same_seat(mine, theirs)):
                return other.group_label
        return None

    def single(self, floor: ArFloor, label: str) -> bool:
        """Доказывает ли марка место: у других зданий её нет или это та же самая ось. Место другого
        здания неизвестно - марка с номером секции своё значение сохраняет, без номера - нет."""
        mine = [line for line in floor.sheet.lines if line.label == label]
        for key, placed, line in self.marks.get(label, ()):
            if key == floor.group_key:
                continue
            if not (placed and floor.placed):
                if not axes_proof.numbered(label):
                    return False
            elif not any(
                axes_proof.turn(own.angle, line.angle) <= axes_proof.PARALLEL_DEG
                and own.gap(line) <= monolith_compare.PLACE_MM
                for own in mine
            ):
                return False
        return True

    def numbers(self, floor: ArFloor) -> set[int]:
        """Прочитанные номера этажей этого здания."""
        return {
            own.number
            for own in self.floors
            if own.group_key == floor.group_key and own.number is not None
        }

    def related(self, floor: ArFloor, view: KrView, *, surely: bool = False) -> bool:
        """Относится ли лист к этому зданию: по секции в подписи и по номерным маркам. Ни того, ни
        другого не прочитано - может относиться, но не наверняка (`surely`)."""
        if floor.sections and view.sections:
            return bool(floor.sections & view.sections)
        marks = () if view.view is None else view.view.marks
        ours = {line.label for line in floor.sheet.lines if axes_proof.numbered(line.label)}
        theirs = {label for label in marks if axes_proof.numbered(label)}
        return bool(ours & theirs) if ours and theirs else not surely

    def compare(self, floor: ArFloor, views: Sequence[KrView]) -> Comparison | str:
        """Итог сравнения или причина, почему сравнивать нельзя."""
        key = (floor.sheet.key, *(view.key for view in views))
        if key not in self.results:
            self.results[key] = self._compare(floor, views)
        return self.results[key]

    def _compare(self, floor: ArFloor, views: Sequence[KrView]) -> Comparison | str:
        self._solid = None
        seats = [seat for view in views if (seat := self._seated(floor.sheet, view)) is not None]
        if any(
            monolith_compare.same_place(a, b) for i, a in enumerate(seats) for b in seats[i + 1 :]
        ):
            return f"На одном месте несколько листов КР: {'; '.join(v.name for v in views)}"
        return monolith_compare.compare(floor.sheet, seats, lambda label: self.single(floor, label))


def hold_reasons_for_pair(
    floor: ArFloor, view: KrView, pairs: Pairs, comparison: Comparison | None = None
) -> tuple[HoldReason, ...]:
    """Проверки одной пары. Покрытие проверяется по готовому сравнению всех видов этажа.

    Сомнения в выборе листов среди остальных проверяет monolith_doubts.hold_reason_for_doubt.
    """
    reasons: set[HoldReason] = set()
    if floor.level_mm is None:
        reasons.add(HoldReason.LEVEL_MISSING_AR)
    ar_axes = ((line.angle, line.label) for line in floor.sheet.lines if line.confirmed)
    if (
        not floor.axes_confirmed
        or not floor.sheet.flagged
        or not axes_proof.two_directions(ar_axes, axes_proof.MIN_LINES)
    ):
        reasons.add(HoldReason.AXES_UNCONFIRMED_AR)
    if view.unread_reason is not None:
        reasons.add(view.unread_reason)
    elif floor.level_mm is not None and not at_level(floor, view):
        reasons.add(HoldReason.FLOOR_IDENTITY_CONFLICT)
    if view.view is None:
        if view.problem:
            reasons.add(hold_reason_for_fit_error(view.problem))
    else:
        kr_axes = (
            (monolith_compare.as_line(label, line, confirmed).angle, label)
            for label, (line, confirmed) in (view.flagged or {}).items()
            if confirmed
        )
        if not axes_proof.two_directions(kr_axes, axes_proof.MIN_LINES):
            reasons.add(HoldReason.AXES_UNCONFIRMED_KR)
        fit = pairs.fit(floor.sheet, view)
        if isinstance(fit, str):
            reasons.add(hold_reason_for_fit_error(fit))
        elif fit.seat.tear is not None:
            reasons.add(HoldReason.SHEET_TEAR_AMBIGUOUS)

    if comparison is not None:
        if comparison.lost:
            reasons.add(HoldReason.SHEET_TEAR_AMBIGUOUS)
        if (
            comparison.kr_slab_m2 is None
            or comparison.uncovered_m2 > PARTIAL_SHARE * comparison.ar_monolith_m2
            or comparison.kr_only.outside_m2 > PARTIAL_SHARE * comparison.kr_monolith_m2
        ):
            reasons.add(HoldReason.PARTIAL_SHEET_COVERAGE)
        if comparison.axes_shared:
            reasons.add(HoldReason.AXES_SHARED_WITH_OTHER_BUILDING)
        elif (
            not comparison.axes_confirmed
            and comparison.stray is None
            and HoldReason.AXES_UNCONFIRMED_AR not in reasons
        ):
            reasons.add(HoldReason.AXES_UNCONFIRMED_KR)
    return tuple(reason for reason in HoldReason if reason in reasons)
