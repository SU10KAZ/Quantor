"""Аудит одной плиты без сохранения результата (ADR-0079)."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import TypedDict

from .contracts import CORE_VERSION
from .lira_scad_import import (
    ForceImportMetadata,
    ImportedElementForce,
    parse_force_table_bytes,
)
from .sp63_rules import (
    DEFAULT_GAMMA_B,
    RULE_REGISTRY_VERSION,
    WoodArmerMoments,
    check_flexure_sp63,
    get_material_specs,
    wood_armer_combo,
    wood_armer_envelope,
    xi_r,
)
from .traffic_light import (
    CellAuditResult,
    RebarAuditReport,
    build_no_data_report,
    classify_cell,
)

_DIRECTIONS = ("x_top", "y_top", "x_bot", "y_bot")
_Element = tuple[str, float, WoodArmerMoments]
MAX_API_MODE_B_ROWS = 50_000


class _Provenance(TypedDict):
    revision_id: str
    masks_job_id: str
    slab_global_id: str


@dataclass(frozen=True)
class _Section:
    h_mm: float
    a_mm: float
    concrete_grade: str
    steel_grade: str
    gamma_b: float = DEFAULT_GAMMA_B

    def __post_init__(self) -> None:
        if isinstance(self.gamma_b, bool) or not isinstance(self.gamma_b, (int, float)):
            raise TypeError("Коэффициент gamma_b должен быть числом")
        if not 0.0 < self.gamma_b <= 1.0:
            raise ValueError("Коэффициент gamma_b должен быть в пределах (0, 1]")


def _cells(
    elements: Iterable[_Element], section: _Section, provided: object
) -> tuple[CellAuditResult, ...]:
    """Единый путь от огибающей до четырёх ячеек для обоих режимов."""
    concrete, steel = get_material_specs(section.concrete_grade, section.steel_grade)
    limit = xi_r(steel.rs_mpa, steel.es_mpa)
    bars = provided if isinstance(provided, dict) else {}
    uniform = all(key in bars for key in _DIRECTIONS)
    rows = list(elements)
    cells = []
    for element_id, area, moments in rows:
        values = bars if uniform else bars.get(element_id)
        if not isinstance(values, dict) or any(
            values.get(key) is None for key in _DIRECTIONS
        ):
            # Неполная ведомость не должна давать частичный зелёный результат.
            return tuple(
                classify_cell(
                    f"{i}:{key}", size, None, None, missing_reason="Нет армирования"
                )
                for i, size, _ in rows
                for key in _DIRECTIONS
            )
        anchored = values.get("governed_by_anchorage", False)
        if not isinstance(anchored, bool):
            raise TypeError("Неверный признак анкеровки")
        forces = (moments.mx_top, moments.my_top, moments.mx_bot, moments.my_bot)
        for key, moment in zip(_DIRECTIONS, forces, strict=True):
            amount = values[key]
            if isinstance(amount, bool) or not isinstance(amount, (float, int)):
                raise TypeError("Армирование задаётся числом в мм²/м")
            flexure = check_flexure_sp63(
                moment,
                section.h_mm,
                section.a_mm,
                concrete.rb_mpa,
                steel.rs_mpa,
                limit,
                amount,
                gamma_b=section.gamma_b,
            )
            cells.append(
                classify_cell(
                    f"{element_id}:{key}",
                    area,
                    flexure,
                    amount,
                    governed_by_anchorage=anchored,
                )
            )
    return tuple(cells)


def _envelopes(rows: tuple[ImportedElementForce, ...]) -> Iterator[_Element]:
    grouped: dict[str, list[ImportedElementForce]] = {}
    for row in rows:
        grouped.setdefault(row.element_id.strip(), []).append(row)
    for element_id, group in grouped.items():
        first = group[0]
        geometry = (first.x_m, first.y_m, first.area_m2)
        if any((r.x_m, r.y_m, r.area_m2) != geometry for r in group):
            raise ValueError("В сочетаниях различается геометрия элемента")
        yield (
            element_id,
            first.area_m2,
            wood_armer_envelope(
                [(r.mx_knm_per_m, r.my_knm_per_m, r.mxy_knm_per_m) for r in group]
            ),
        )


def _gamma_f(included: object, value: object) -> float:
    if value is None:
        if included is True:
            return 1.0
        raise ValueError(
            "При includes_gamma_f=False необходимо явно задать apply_gamma_f >= 1.0"
        )
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("Коэффициент apply_gamma_f должен быть числом")
    if not 1.0 <= value <= 2.0:
        raise ValueError("Коэффициент apply_gamma_f должен быть в пределах [1, 2]")
    if included is True:
        if not math.isclose(value, 1.0):
            raise ValueError(
                "Нельзя повторно умножать на gamma_f: усилия уже расчётные"
            )
        return 1.0
    return float(value)


def _mode_b(
    case: dict[str, object], origin: _Provenance, section: _Section
) -> tuple[RebarAuditReport, str, list[str], float]:
    raw = case["metadata"]
    text = case["table_text"]
    if not isinstance(raw, dict) or not isinstance(text, str):
        raise TypeError("Нужны метаданные и текст таблицы")
    data = text.encode("utf-8")
    issues: list[str] = []
    # При отказе в самом коэффициенте никакого умножения не было.
    gamma = 1.0
    try:
        gamma = _gamma_f(raw.get("includes_gamma_f"), case.get("apply_gamma_f"))
        if "table_path" in case or "table_base64" in case:
            raise ValueError("Допустима только таблица table_text")
        metadata = ForceImportMetadata(**raw)
        fmt = case["file_format"]
        if fmt not in ("csv", "json"):
            raise ValueError("Допустимы только CSV и JSON")
        table = parse_force_table_bytes(
            data,
            metadata,
            file_format="csv" if fmt == "csv" else "json",
            apply_gamma_f=gamma,
            max_rows=MAX_API_MODE_B_ROWS,
        )
        cells = _cells(_envelopes(table.rows), section, case.get("provided_rebar"))
        digest = table.source_sha256
        status = "OK"
    except (ValueError, TypeError) as exc:
        # Не возвращаем даже уже проверенные строки отклонённой таблицы.
        cells = ()
        digest = hashlib.sha256(data).hexdigest()
        status, issues = "IMPORT_REJECTED", [str(exc)]
    report = RebarAuditReport(
        **origin,
        mode="mode_b_import",
        rules_version=RULE_REGISTRY_VERSION,
        core_version=CORE_VERSION,
        software=raw["software"],
        software_version=raw["software_version"],
        source_sha256=digest,
        cells=cells,
    )
    return report, status, issues, gamma


def _check_grid(grid: object, max_nodes: int) -> None:
    """Ограничиваем размер регулярной сетки ещё до выделения памяти под узлы."""
    if not isinstance(grid, dict):
        raise TypeError("Нужны параметры сетки")
    if "outer_xy_m" in grid:
        step = grid["target_h_m"]
        rings = [grid["outer_xy_m"], *grid.get("openings_xy_m", [])]

        def divisions(axis: int) -> int:
            coords = {p[axis] for ring in rings for p in ring}
            return math.ceil(float(max(coords) - min(coords)) / float(step))

        nx, ny = divisions(0), divisions(1)
    else:
        nx, ny = grid["nx"], grid["ny"]
    if (nx + 1) * (ny + 1) > max_nodes:
        raise ValueError("Превышен лимит max_nodes")


def _mode_a(
    case: dict[str, object], origin: _Provenance, section: _Section, max_nodes: int
) -> tuple[RebarAuditReport, str, list[str]]:
    value = case["plate"]
    if not isinstance(value, dict):
        raise TypeError("Нужны параметры плиты")
    _check_grid(value["mesh"], max_nodes)
    # Только этот путь загружает построитель сетки, NumPy и SciPy.
    from .runner import _parse_plate, _quad_areas, run_plate

    plate = _parse_plate(value, require_supports=True)
    mesh = plate.data.mesh
    # Проёмы и дополнительные линии опор могут увеличить число узлов.
    if len(mesh.nodes_xy_m) > max_nodes:
        raise ValueError("Превышен лимит max_nodes")
    if not math.isclose(section.h_mm, plate.data.thickness_m * 1000):
        raise ValueError("Толщина плиты не соответствует сечению")
    result, solution = run_plate(plate)
    if result["status"] != "ok" or solution is None:
        status = (
            "OUT_OF_LINEAR_RANGE"
            if result["status"] == "out_of_linear_range"
            else "HOLD"
        )
        report = build_no_data_report(
            **origin,
            cells=[
                (f"{i}:{key}", area)
                for i, area in _quad_areas(mesh)
                for key in _DIRECTIONS
            ],
            reason=status,
        )
        issues = result.get("issues")
        if isinstance(issues, list) and issues:
            return report, status, issues
        audit = result.get("support_audit")
        if isinstance(audit, dict) and audit.get("hold_gap_exceeded"):
            return report, status, ["Превышен допустимый зазор опоры"]
        return report, status, ["Недостаточно закреплений плиты"]

    elements = (
        (i, area, wood_armer_combo(*moments))
        for (i, area), moments in zip(
            _quad_areas(mesh), solution.element_moments_knm_m, strict=True
        )
    )
    report = RebarAuditReport(
        **origin,
        mode="mode_a_mitc4",
        rules_version=RULE_REGISTRY_VERSION,
        core_version=CORE_VERSION,
        cells=_cells(elements, section, case.get("provided_rebar")),
    )
    return report, "OK", []


def run_audit(
    case: dict[str, object], *, max_nodes: int
) -> tuple[dict[str, object], int]:
    source, slab = case["provenance"], case["slab"]
    if not isinstance(source, dict) or not isinstance(slab, dict):
        raise TypeError("Нужны происхождение и параметры сечения")
    origin: _Provenance = {
        "revision_id": source["revision_id"],
        "masks_job_id": source["masks_job_id"],
        "slab_global_id": source["slab_global_id"],
    }
    section = _Section(**slab)
    if case["mode"] == "mode_a_mitc4":
        gamma = 1.0
        report, status, issues = _mode_a(case, origin, section, max_nodes)
    elif case["mode"] == "mode_b_import":
        report, status, issues, gamma = _mode_b(case, origin, section)
    else:
        raise ValueError("Неизвестный режим аудита")
    if status == "OK" and all(c.status == "grey" for c in report.cells):
        status, issues = "HOLD", ["Нет данных для проверки армирования"]
    code = 0 if status == "OK" else 1
    payload = report.to_dict()
    payload.update(
        status=status,
        issues=issues,
        worker_exit_code=code,
        applied_gamma_f=gamma,
        applied_gamma_b=section.gamma_b,
        applied_a_mm=section.a_mm,
    )
    return payload, code
