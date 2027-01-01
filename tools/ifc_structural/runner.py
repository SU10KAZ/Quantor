"""Автономная проверка плиты. Пример входного JSON для --input

{
  "mesh": {"lx_m": 6, "ly_m": 6, "nx": 24, "ny": 24},
  "boundary": "simple", "support_gaps_m": [0.01], "span_l_m": 6,
  "supports": [
    {"support_id": "w1", "kind": "wall", "segment_or_polygon_m": [[0, 0], [6, 0]]}
  ],
  "provenance": {"revision_id": "r1"},
  "thickness_m": 0.2, "e_modulus_kpa": 30000000, "nu": 0.2, "load_q_kpa": 10
}

mesh принимает аргументы build_rect_mesh или build_polygon_plate_mesh.
Для ручных закреплений вместо boundary передают индексы из Mitc4Input.

Для --audit-input общие поля двух режимов (арматура в мм²/м):
  "provenance": {"revision_id":"r1", "masks_job_id":"j1", "slab_global_id":"s1"},
  "slab": {"h_mm":200, "a_mm":35, "concrete_grade":"B30", "steel_grade":"A500C"},
  "provided_rebar": {"x_top":500, "y_top":500, "x_bot":700, "y_bot":700}

mode_a_mitc4: поле plate содержит объект --input с явными supports.
mode_b_import: metadata по ForceImportMetadata, file_format (csv/json),
один из table_text, table_base64, table_path и необязательный apply_gamma_f.
Моменты в осях армирования, положительные Mx и My растягивают низ.
Для неоднородного армирования в provided_rebar задают такие же четвёрки
по идентификаторам элементов (в режиме А индексы с нуля).
"""

import argparse
import base64
import hashlib
import json
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from math import isclose, isfinite
from pathlib import Path, PureWindowsPath
from typing import TypedDict

from .contracts import (
    CORE_VERSION,
    DEFAULT_SUPPORT_GAP_TOLERANCE_M,
    LEGAL_DISCLAIMER,
    PlateProvenance,
    SupportSpec,
    check_linear_range,
)
from .lira_scad_import import (
    MAX_FILE_BYTES,
    ForceImportMetadata,
    ForceImportResult,
    ImportedElementForce,
    parse_force_table_bytes,
)
from .mesher import QuadMesh, build_polygon_plate_mesh, build_rect_mesh
from .mitc4_solver import (
    InsufficientSupportsError,
    Mitc4Input,
    Mitc4Output,
    solve_mitc4,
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
from .support_gate import audit_supports
from .traffic_light import (
    CellAuditResult,
    RebarAuditReport,
    build_no_data_report,
    classify_cell,
)

_TOLERANCE_M = DEFAULT_SUPPORT_GAP_TOLERANCE_M
_DISCLAIMER = LEGAL_DISCLAIMER


@dataclass(frozen=True)
class _PlateCase:
    data: Mitc4Input
    span_l_m: float
    support_gaps_m: Sequence[float]
    supports: Sequence[SupportSpec] | None
    provenance: PlateProvenance | None


def run_plate(case: _PlateCase) -> tuple[dict[str, object], Mitc4Output | None]:
    """Зазоры задаются в метрах. Явный список опор проверяется, даже если пуст."""
    data, span_l_m = case.data, case.span_l_m
    support_gaps_m, supports = case.support_gaps_m, case.supports
    if not isfinite(span_l_m) or span_l_m <= 0:
        raise ValueError("Пролёт должен быть положительным и конечным")
    if not all(map(isfinite, support_gaps_m)):
        raise ValueError("Зазоры опор должны быть конечными")
    exceeded = [gap for gap in support_gaps_m if abs(gap) > _TOLERANCE_M]
    audit: dict[str, object] = {
        "tolerance_m": _TOLERANCE_M,
        "hold_gap_exceeded": exceeded,
        "gap_count": len(support_gaps_m),
        "fixed_w_count": len(set(data.fixed_w_nodes)),
    }
    result: dict[str, object] = {
        "core_version": CORE_VERSION,
        "status": "hold_supports_incomplete",
        "disclaimer": _DISCLAIMER,
        "submission_ready": False,
        "support_audit": audit,
        "metrics": {},
    }
    if case.provenance is not None:
        result["provenance"] = case.provenance.to_dict()
    if supports is not None:
        fixed_xy = [data.mesh.nodes_xy_m[i] for i in set(data.fixed_w_nodes)]
        gate = audit_supports(supports, fixed_xy, tolerance_m=_TOLERANCE_M)
        audit["support_gate_ok"] = gate.ok
        audit["support_gate_hold_count"] = gate.hold_count
        audit["support_gate_supported_count"] = gate.supported_count
        if not gate.ok:
            result["issues"] = [
                f"{e.support_id}: {e.reason}"
                for e in gate.entries
                if e.status == "hold_gap_exceeded"
            ] or ["Нет ни одной подтверждённой опоры"]
            return result, None
    if exceeded:
        return result, None
    try:
        solution = solve_mitc4(data)
    except InsufficientSupportsError:
        audit["insufficient_restraints"] = True
        return result, None

    w = solution.max_deflection_m
    in_range, lin_reason = check_linear_range(w, data.thickness_m, span_l_m)
    result["status"] = "ok" if in_range else "out_of_linear_range"
    if lin_reason is not None:
        result["issues"] = [lin_reason]
    return result, solution


def run_plate_analysis(
    data: Mitc4Input,
    *,
    span_l_m: float,
    support_gaps_m: Sequence[float] = (),
    supports: Sequence[SupportSpec] | None = None,
    provenance: PlateProvenance | None = None,
) -> dict[str, object]:
    """Отчёт исходного CLI с метриками и хешем полного решения."""
    return _plate_report(
        _PlateCase(data, span_l_m, support_gaps_m, supports, provenance)
    )


def _plate_report(case: _PlateCase) -> dict[str, object]:
    result, solution = run_plate(case)
    if solution is None:
        return result
    data = case.data
    metrics: dict[str, object] = {
        "max_deflection_m": solution.max_deflection_m,
        "max_abs_mx": solution.max_abs_mx,
        "max_abs_my": solution.max_abs_my,
        "max_abs_mxy": solution.max_abs_mxy,
        "equilibrium_imbalance": solution.equilibrium_imbalance,
        "moment_imbalance": solution.moment_imbalance,
        "node_count": len(data.mesh.nodes_xy_m),
        "element_count": len(data.mesh.quads),
    }
    result["metrics"] = metrics
    # Хеш охватывает поля решения целиком, включая знаки и порядок узлов.
    payload = {
        "status": result["status"],
        "metrics": metrics,
        "deflections_m": solution.deflections_m,
        "element_moments_knm_m": solution.element_moments_knm_m,
    }
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    metrics["result_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
    return result


def _parse_supports(value: object) -> tuple[SupportSpec, ...]:
    if not isinstance(value, list):
        raise TypeError("supports: требуется массив опор")
    supports = []
    for item in value:
        if not isinstance(item, dict):
            raise TypeError("supports: каждая опора должна быть объектом")
        points = item["segment_or_polygon_m"]
        if not isinstance(points, list) or not all(
            isinstance(point, list) and len(point) == 2 for point in points
        ):
            raise ValueError("segment_or_polygon_m: требуется массив пар координат")
        fields = dict(item)
        fields["segment_or_polygon_m"] = tuple((x, y) for x, y in points)
        supports.append(SupportSpec(**fields))
    return tuple(supports)


def _parse_mesh(grid: object) -> QuadMesh:
    if not isinstance(grid, dict):
        raise TypeError("Нужен объект с параметрами сетки mesh")
    if "outer_xy_m" in grid:
        return build_polygon_plate_mesh(**grid)
    return build_rect_mesh(**grid)


def _parse_plate(value: object, *, require_supports: bool = False) -> _PlateCase:
    if not isinstance(value, dict):
        raise TypeError("Нужен объект с параметрами плиты")
    case = value.copy()
    mesh = _parse_mesh(case.pop("mesh", None))
    boundary = case.pop("boundary", None)
    if boundary is not None:
        if boundary not in ("simple", "clamped"):
            raise ValueError("Допустимы закрепления simple и clamped")
        if any(
            key in case for key in ("fixed_w_nodes", "fixed_rx_nodes", "fixed_ry_nodes")
        ):
            raise ValueError("Задайте либо boundary, либо узлы закрепления")
        case["fixed_w_nodes"] = mesh.support_node_indices
        if boundary == "clamped":
            case["fixed_rx_nodes"] = case["fixed_ry_nodes"] = mesh.support_node_indices
    case.setdefault("fixed_w_nodes", ())
    span = case.pop("span_l_m")
    gaps = case.pop("support_gaps_m", ())
    supports = (
        _parse_supports(case.pop("supports", []))
        if require_supports or "supports" in case
        else None
    )
    provenance = (
        PlateProvenance(**case.pop("provenance")) if "provenance" in case else None
    )
    return _PlateCase(
        Mitc4Input(mesh=mesh, **case),
        span_l_m=span,
        support_gaps_m=gaps,
        supports=supports,
        provenance=provenance,
    )


def _run_json(source: str) -> dict[str, object]:
    return _plate_report(_parse_plate(json.loads(source)))


class _Provenance(TypedDict):
    revision_id: str
    masks_job_id: str
    slab_global_id: str


def _provenance(value: object) -> _Provenance:
    if not isinstance(value, dict):
        raise TypeError("Требуется объект provenance")
    ids: _Provenance = {
        "revision_id": value["revision_id"],
        "masks_job_id": value["masks_job_id"],
        "slab_global_id": value["slab_global_id"]
        if "slab_global_id" in value
        else value["global_id"],
    }
    if not all(isinstance(item, str) and item.strip() for item in ids.values()):
        raise ValueError("Не заполнено происхождение плиты")
    return ids


def _table_bytes(case: dict[str, object], directory: Path) -> bytes:
    keys = {"table_text", "table_base64", "table_path"}.intersection(case)
    if len(keys) != 1:
        raise ValueError("Задайте один из table_text, table_base64, table_path")
    key = keys.pop()
    value = case[key]
    if not isinstance(value, str):
        raise TypeError(f"{key}: требуется строка")
    if key == "table_text":
        return value.encode("utf-8")
    if key == "table_base64":
        if len(value) > (MAX_FILE_BYTES + 2) // 3 * 4:
            raise ValueError("Превышен размер таблицы")
        return base64.b64decode(value, validate=True)

    relative = PureWindowsPath(value)
    if relative.anchor or ".." in relative.parts:
        raise ValueError("table_path должен быть относительным без перехода вверх")
    base = directory.resolve()
    path = (base / value).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise ValueError("table_path должен указывать на файл внутри каталога входа")
    with path.open("rb") as stream:
        return stream.read(MAX_FILE_BYTES + 1)


_Element = tuple[str, float, WoodArmerMoments]
_DIRECTIONS = ("x_top", "y_top", "x_bot", "y_bot")


def _imported_elements(table: ForceImportResult) -> Iterator[_Element]:
    grouped: dict[str, list[ImportedElementForce]] = {}
    for row in table.rows:
        grouped.setdefault(row.element_id.strip(), []).append(row)
    for element_id, rows in grouped.items():
        first = rows[0]
        geometry = (first.x_m, first.y_m, first.area_m2)
        if any((r.x_m, r.y_m, r.area_m2) != geometry for r in rows):
            raise ValueError(f"Разная геометрия элемента {element_id} в сочетаниях")
        moments = wood_armer_envelope(
            [(r.mx_knm_per_m, r.my_knm_per_m, r.mxy_knm_per_m) for r in rows]
        )
        yield element_id, first.area_m2, moments


def _quad_areas(mesh: QuadMesh) -> Iterator[tuple[str, float]]:
    for index, quad in enumerate(mesh.quads):
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = (mesh.nodes_xy_m[i] for i in quad)
        # Половина векторного произведения диагоналей, в том числе на косой сетке.
        area = abs((cx - ax) * (dy - by) - (cy - ay) * (dx - bx)) / 2
        yield str(index), area


@dataclass(frozen=True)
class _Slab:
    h_mm: float | None = None
    a_mm: float | None = None
    concrete_grade: str | None = None
    steel_grade: str | None = None
    gamma_b: float = DEFAULT_GAMMA_B


def _audit_cells(
    elements: Iterable[_Element],
    slab: _Slab,
    provided: object,
) -> tuple[CellAuditResult, ...]:
    rows = tuple(elements)

    def incomplete(reason: str) -> tuple[CellAuditResult, ...]:
        return tuple(
            classify_cell(f"{i}:{key}", area, None, None, missing_reason=reason)
            for i, area, _ in rows
            for key in _DIRECTIONS
        )

    if (
        slab.h_mm is None
        or slab.a_mm is None
        or not slab.concrete_grade
        or not slab.steel_grade
    ):
        return incomplete("Неполные данные сечения")
    if not isinstance(provided, dict):
        return incomplete("Нет заложенной арматуры")
    concrete, steel = get_material_specs(slab.concrete_grade, slab.steel_grade)
    limit = xi_r(steel.rs_mpa, steel.es_mpa)
    uniform = all(key in provided for key in _DIRECTIONS)
    cells = []
    for element_id, area, moments in rows:
        bars = provided if uniform else provided.get(element_id)
        if not isinstance(bars, dict) or any(
            bars.get(key) is None for key in _DIRECTIONS
        ):
            return incomplete(f"Неполные данные армирования элемента {element_id}")
        anchorage = bars.get("governed_by_anchorage", False)
        if not isinstance(anchorage, bool):
            raise TypeError("governed_by_anchorage: требуется логическое значение")
        values = (moments.mx_top, moments.my_top, moments.mx_bot, moments.my_bot)
        for key, moment in zip(_DIRECTIONS, values, strict=True):
            amount = bars[key]
            if isinstance(amount, bool) or not isinstance(amount, (int, float)):
                raise TypeError(f"provided_rebar.{key}: требуется число в мм²/м")
            flexure = check_flexure_sp63(
                moment,
                slab.h_mm,
                slab.a_mm,
                concrete.rb_mpa,
                steel.rs_mpa,
                limit,
                amount,
                gamma_b=slab.gamma_b,
            )
            cells.append(
                classify_cell(
                    f"{element_id}:{key}",
                    area,
                    flexure,
                    amount,
                    governed_by_anchorage=anchorage,
                )
            )
    return tuple(cells)


def _audit_plate(
    value: object,
    provenance: _Provenance,
    slab: _Slab,
    provided: object,
) -> RebarAuditReport:
    def no_data(mesh: QuadMesh, reason: str) -> RebarAuditReport:
        return build_no_data_report(
            **provenance,
            cells=[
                (f"{i}:{key}", area)
                for i, area in _quad_areas(mesh)
                for key in _DIRECTIONS
            ],
            reason=reason,
        )

    if not isinstance(value, dict):
        raise TypeError("Нужен объект с параметрами плиты")
    required = ("span_l_m", "thickness_m", "e_modulus_kpa", "nu", "load_q_kpa")
    missing = [key for key in required if value.get(key) is None]
    if missing:
        return no_data(
            _parse_mesh(value["mesh"]), f"Нет параметров плиты: {', '.join(missing)}"
        )
    plate = _parse_plate(value, require_supports=True)
    result, solution = run_plate(plate)
    if result["status"] != "ok" or solution is None:
        reason = (
            "OUT_OF_LINEAR_RANGE"
            if result["status"] == "out_of_linear_range"
            else "HOLD"
        )
        return no_data(plate.data.mesh, reason)
    if slab.h_mm is not None and not isclose(slab.h_mm, plate.data.thickness_m * 1000):
        raise ValueError("Толщина плиты и проверяемого сечения различается")
    elements = (
        (i, area, wood_armer_combo(*moments))
        for (i, area), moments in zip(
            _quad_areas(plate.data.mesh), solution.element_moments_knm_m, strict=True
        )
    )
    return RebarAuditReport(
        **provenance,
        mode="mode_a_mitc4",
        core_version=CORE_VERSION,
        rules_version=RULE_REGISTRY_VERSION,
        cells=_audit_cells(elements, slab, provided),
    )


def _run_audit(path: Path) -> RebarAuditReport:
    case = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(case, dict):
        raise TypeError("Требуется объект аудита")
    provenance = _provenance(case["provenance"])
    slab = _Slab(**(case.get("slab") or {}))
    provided = case.get("provided_rebar")
    if case["mode"] == "mode_a_mitc4":
        return _audit_plate(case["plate"], provenance, slab, provided)
    if case["mode"] != "mode_b_import":
        raise ValueError("Неизвестный режим аудита")
    metadata = ForceImportMetadata(**case["metadata"])
    table = parse_force_table_bytes(
        _table_bytes(case, path.parent),
        metadata,
        file_format=case["file_format"],
        apply_gamma_f=case.get("apply_gamma_f", 1.0),
    )
    return RebarAuditReport(
        **provenance,
        mode="mode_b_import",
        core_version=CORE_VERSION,
        rules_version=RULE_REGISTRY_VERSION,
        source_sha256=table.source_sha256,
        software=metadata.software,
        software_version=metadata.software_version,
        cells=_audit_cells(_imported_elements(table), slab, provided),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Линейный расчёт плиты MITC4 и аудит армирования"
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path)
    source.add_argument("--audit-input", type=Path)
    parser.add_argument("--out", "--output", type=Path)
    args = parser.parse_args()
    try:
        if args.audit_input is not None:
            result = _run_audit(args.audit_input).to_dict()
        else:
            result = _run_json(args.input.read_text(encoding="utf-8"))
        text = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
        if args.out is None:
            print(text)
        else:
            args.out.write_text(text + "\n", encoding="utf-8")
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        OverflowError,
    ) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
