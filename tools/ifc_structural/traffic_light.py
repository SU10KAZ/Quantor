"""Светофор армирования: предварительный аудит, а не расчёт несущей способности."""

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from math import fsum, isfinite
from typing import Final, Literal, get_args

from .contracts import CORE_VERSION, _require_non_negative, _require_positive
from .sp63_rules import (
    RULE_REGISTRY_VERSION,
    CrackingResult,
    FlexureResult,
    PunchingResult,
)

STEEL_DENSITY_KG_M3: Final = 7850.0
LEGAL_DISCLAIMER: Final = (
    "Предварительная проверка армирования. Не является расчётом несущей способности "
    "и не заменяет расчёт и подпись ответственного конструктора. Зелёный цвет "
    "означает, что дефицит не выявлен, а не что прочность обеспечена."
)
NOT_CHECKED_SCOPE_NOTE: Final = (
    "Поперечная сила, acrc2, acrc3, длительная ползучесть и нелинейные прогибы "
    "не проверяются."
)
YELLOW_UPPER_KA: Final = 1.10

TrafficStatus = Literal["red", "yellow", "green", "grey"]
AuditMode = Literal["mode_a_mitc4", "mode_b_import"]

_NO_DATA: Final = "NO_DATA"
_PUNCHING_YELLOW_UTIL: Final = 0.9


@dataclass(frozen=True, slots=True)
class CellAuditResult:
    """Итог одной ячейки для одной грани и одного направления.

    При `status == "red"` и `as_governing_mm2_per_m is None` дефицит не определён:
    нулевые `deficit_*` не означают, что его нет.
    """

    cell_id: str
    area_m2: float
    status: TrafficStatus
    reasons: tuple[str, ...]
    as_prov_mm2_per_m: float | None = None
    as_req_mm2_per_m: float | None = None
    as_min_mm2_per_m: float | None = None
    as_governing_mm2_per_m: float | None = None
    k_a: float | None = None
    punching_util: float | None = None
    acrc1_mm: float | None = None
    deficit_kg_m2: float = 0.0
    constructive_excess_kg_m2: float = 0.0
    economic_excess_kg_m2: float = 0.0
    deficit_tonnes: float = 0.0
    constructive_excess_tonnes: float = 0.0
    economic_excess_tonnes: float = 0.0

    def __post_init__(self) -> None:
        if not self.cell_id.strip():
            raise ValueError("cell_id: пустая строка")
        _require_positive("area_m2", self.area_m2)
        if self.status not in get_args(TrafficStatus):
            raise ValueError("status: недопустимый цвет")
        masses = (
            self.deficit_kg_m2,
            self.constructive_excess_kg_m2,
            self.economic_excess_kg_m2,
            self.deficit_tonnes,
            self.constructive_excess_tonnes,
            self.economic_excess_tonnes,
        )
        for mass in masses:
            _require_non_negative("масса", mass)
        if self.status == "grey" and any(masses):
            raise ValueError("Серая ячейка не может иметь массу")
        if self.status == "red" and (
            self.economic_excess_kg_m2 or self.economic_excess_tonnes
        ):
            raise ValueError("Красная ячейка не может иметь экономический избыток")


def _missing_input(
    flexure: FlexureResult | None,
    as_prov_mm2_per_m: float | None,
    punching: PunchingResult | None,
    cracking: CrackingResult | None,
) -> str | None:
    """Причина, по которой ячейку нельзя оценить, или `None`."""
    if flexure is None:
        return "Нет проверки изгиба"
    if as_prov_mm2_per_m is None:
        return "Нет заложенной арматуры"
    if not isfinite(as_prov_mm2_per_m) or as_prov_mm2_per_m < 0.0:
        return "Недопустимое значение заложенной арматуры"
    if not (flexure.over_reinforced_section or flexure.brittle_failure_risk):
        values = (flexure.k_a, flexure.as_governing_mm2_per_m)
        if any(value is None or not isfinite(value) for value in values):
            return "Требуемая арматура не определена"
    # Сравнение с NaN всегда ложно и дало бы зелёный цвет.
    if punching is not None and not isfinite(punching.util):
        return "Недопустимый результат продавливания"
    if cracking is not None and not isfinite(cracking.acrc1_mm):
        return "Недопустимый результат трещиностойкости"
    return None


def _kg_per_m2(as_mm2_per_m: float) -> float:
    return max(0.0, as_mm2_per_m * 1e-6 * STEEL_DENSITY_KG_M3)


def classify_cell(
    cell_id: str,
    area_m2: float,
    flexure: FlexureResult | None,
    as_prov_mm2_per_m: float | None,
    punching: PunchingResult | None = None,
    cracking: CrackingResult | None = None,
    governed_by_anchorage: bool = False,
    missing_reason: str | None = None,
    yellow_upper_ka: float = YELLOW_UPPER_KA,
) -> CellAuditResult:
    """Назначить цвет по приоритету: серый, красный, жёлтый, зелёный."""
    _require_positive("yellow_upper_ka", yellow_upper_ka)
    if yellow_upper_ka < 1.0:
        raise ValueError("yellow_upper_ka: граница жёлтого не меньше 1")
    if missing_reason is not None:
        reason: str | None = missing_reason.strip() or "Причина не указана"
    else:
        reason = _missing_input(flexure, as_prov_mm2_per_m, punching, cracking)
    if reason is not None or flexure is None or as_prov_mm2_per_m is None:
        return CellAuditResult(
            cell_id=cell_id,
            area_m2=area_m2,
            status="grey",
            reasons=(_NO_DATA, reason or "Причина не указана"),
        )

    as_prov = as_prov_mm2_per_m
    governing = flexure.as_governing_mm2_per_m
    k_a = flexure.k_a
    if k_a is not None and governing:
        # Если изгиб посчитан для другой арматуры, решает худший запас.
        k_a = min(k_a, as_prov / governing)

    red: list[str] = []
    if flexure.over_reinforced_section:
        red.append("Изгиб: alpha_m больше alpha_r, требуемая арматура не определена")
    elif flexure.brittle_failure_risk:
        red.append("Изгиб: риск хрупкого разрушения по сжатой зоне")
    if k_a is not None and k_a < 1.0:
        red.append(f"Изгиб: дефицит арматуры, k_a = {k_a:.3f}")
    if punching is not None and punching.util > 1.0:
        red.append(f"Продавливание: использование {punching.util:.3f} больше 1")
    if cracking is not None and cracking.exceeds_limit:
        red.append(
            f"Трещины: acrc1 = {cracking.acrc1_mm:.3f} мм "
            f"больше {cracking.limit_mm:.3f} мм"
        )

    yellow: list[str] = []
    if k_a is not None and 1.0 <= k_a < yellow_upper_ka:
        yellow.append(f"Изгиб: малый запас, k_a = {k_a:.3f}")
    if punching is not None and _PUNCHING_YELLOW_UTIL <= punching.util <= 1.0:
        yellow.append(f"Продавливание: малый запас, использование {punching.util:.3f}")

    status: TrafficStatus = "red" if red else "yellow" if yellow else "green"
    reasons = red + yellow or ["Дефицит не выявлен"]

    deficit = constructive = economic = 0.0
    if governing is not None:
        deficit = _kg_per_m2(governing - as_prov)
        excess = _kg_per_m2(as_prov - governing)
        # Превышение по трещинам и продавливанию уже дало красный цвет.
        if status == "red":
            pass
        elif governed_by_anchorage or flexure.governed_by_min_rebar:
            constructive = excess
            if excess > 0.0:
                reasons.append("Избыток конструктивный: анкеровка или As_min")
        else:
            constructive = _kg_per_m2(
                flexure.as_min_mm2_per_m - (flexure.as_req_mm2_per_m or 0.0)
            )
            economic = excess
    return CellAuditResult(
        cell_id=cell_id,
        area_m2=area_m2,
        status=status,
        reasons=tuple(reasons),
        as_prov_mm2_per_m=as_prov,
        as_req_mm2_per_m=flexure.as_req_mm2_per_m,
        as_min_mm2_per_m=flexure.as_min_mm2_per_m,
        as_governing_mm2_per_m=governing,
        k_a=k_a,
        punching_util=punching.util if punching is not None else None,
        acrc1_mm=cracking.acrc1_mm if cracking is not None else None,
        deficit_kg_m2=deficit,
        constructive_excess_kg_m2=constructive,
        economic_excess_kg_m2=economic,
        deficit_tonnes=deficit * area_m2 / 1000.0,
        constructive_excess_tonnes=constructive * area_m2 / 1000.0,
        economic_excess_tonnes=economic * area_m2 / 1000.0,
    )


@dataclass(frozen=True, slots=True)
class RebarAuditReport:
    """Отчёт аудита плиты; документом для сдачи не бывает никогда."""

    mode: AuditMode
    rules_version: str
    core_version: str
    revision_id: str
    masks_job_id: str
    slab_global_id: str
    cells: tuple[CellAuditResult, ...]
    source_sha256: str | None = None
    software: str | None = None
    software_version: str | None = None
    submission_ready: Literal[False] = False
    legal_disclaimer: str = LEGAL_DISCLAIMER
    not_checked_scope_note: str = NOT_CHECKED_SCOPE_NOTE

    def __post_init__(self) -> None:
        if self.submission_ready is not False:
            raise ValueError("submission_ready всегда должен быть False")
        if self.legal_disclaimer != LEGAL_DISCLAIMER:
            raise ValueError("legal_disclaimer: текст нельзя убрать или изменить")
        if self.not_checked_scope_note != NOT_CHECKED_SCOPE_NOTE:
            raise ValueError("not_checked_scope_note: текст нельзя убрать или изменить")
        if self.mode not in get_args(AuditMode):
            raise ValueError("mode: недопустимый режим")
        required: dict[str, str | None] = {
            "rules_version": self.rules_version,
            "core_version": self.core_version,
            "revision_id": self.revision_id,
            "masks_job_id": self.masks_job_id,
            "slab_global_id": self.slab_global_id,
        }
        if self.mode == "mode_b_import":
            required["source_sha256"] = self.source_sha256
            required["software"] = self.software
            required["software_version"] = self.software_version
        missing = [
            name for name, value in required.items() if not value or not value.strip()
        ]
        if missing:
            raise ValueError(f"Не заполнено происхождение: {', '.join(missing)}")

    def summary(self) -> dict[str, object]:
        """Число ячеек и площадь по цветам, массы в тоннах."""
        statuses: tuple[TrafficStatus, ...] = get_args(TrafficStatus)
        return {
            "total_cells": len(self.cells),
            "counts": {
                status: sum(cell.status == status for cell in self.cells)
                for status in statuses
            },
            "area_m2": {
                status: fsum(
                    cell.area_m2 for cell in self.cells if cell.status == status
                )
                for status in statuses
            },
            # Красные ячейки, чей дефицит в тонны не входит: As не определена.
            "undefined_deficit_cells": sum(
                cell.status == "red" and cell.as_governing_mm2_per_m is None
                for cell in self.cells
            ),
            "deficit_tonnes": fsum(cell.deficit_tonnes for cell in self.cells),
            "constructive_excess_tonnes": fsum(
                cell.constructive_excess_tonnes for cell in self.cells
            ),
            "economic_excess_tonnes": fsum(
                cell.economic_excess_tonnes for cell in self.cells
            ),
        }

    def to_dict(self) -> dict[str, object]:
        """Словарь из типов JSON; NaN и бесконечность вызывают `ValueError`."""
        source = {**asdict(self), "summary": self.summary()}
        payload: dict[str, object] = json.loads(json.dumps(source, allow_nan=False))
        return payload


def build_no_data_report(
    *,
    revision_id: str,
    masks_job_id: str,
    slab_global_id: str,
    cells: Sequence[tuple[str, float]],
    reason: str,
    core_version: str = CORE_VERSION,
    rules_version: str = RULE_REGISTRY_VERSION,
) -> RebarAuditReport:
    """Отчёт при отказе режима А: все ячейки серые, массы нулевые.

    `cells` - пары «идентификатор, площадь в м²», `reason` - причина отказа ядра,
    например `OUT_OF_LINEAR_RANGE` или `HOLD`.
    """
    if not reason.strip():
        raise ValueError("reason: нужна причина отказа")
    if not cells:
        raise ValueError("cells: нужна хотя бы одна ячейка")
    return RebarAuditReport(
        mode="mode_a_mitc4",
        rules_version=rules_version,
        core_version=core_version,
        revision_id=revision_id,
        masks_job_id=masks_job_id,
        slab_global_id=slab_global_id,
        cells=tuple(
            classify_cell(cell_id, area_m2, None, None, missing_reason=reason)
            for cell_id, area_m2 in cells
        ),
    )
