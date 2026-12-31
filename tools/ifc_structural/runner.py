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
"""

import argparse
import hashlib
import json
from collections.abc import Sequence
from math import isfinite
from pathlib import Path

from .contracts import (
    CORE_VERSION,
    DEFAULT_SUPPORT_GAP_TOLERANCE_M,
    LEGAL_DISCLAIMER,
    PlateProvenance,
    SupportSpec,
    check_linear_range,
)
from .mesher import build_polygon_plate_mesh, build_rect_mesh
from .mitc4_solver import InsufficientSupportsError, Mitc4Input, solve_mitc4
from .support_gate import audit_supports

_TOLERANCE_M = DEFAULT_SUPPORT_GAP_TOLERANCE_M
_DISCLAIMER = LEGAL_DISCLAIMER


def run_plate_analysis(
    data: Mitc4Input,
    *,
    span_l_m: float,
    support_gaps_m: Sequence[float] = (),
    supports: Sequence[SupportSpec] | None = None,
    provenance: PlateProvenance | None = None,
) -> dict[str, object]:
    """Зазоры задаются в метрах. Явный список опор проверяется, даже если пуст."""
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
    if provenance is not None:
        result["provenance"] = provenance.to_dict()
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
            return result
    if exceeded:
        return result
    try:
        solution = solve_mitc4(data)
    except InsufficientSupportsError:
        audit["insufficient_restraints"] = True
        return result

    w = solution.max_deflection_m
    in_range, lin_reason = check_linear_range(w, data.thickness_m, span_l_m)
    result["status"] = "ok" if in_range else "out_of_linear_range"
    if lin_reason is not None:
        result["issues"] = [lin_reason]
    metrics: dict[str, object] = {
        "max_deflection_m": w,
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


def _run_json(source: str) -> dict[str, object]:
    case = json.loads(source)
    if not isinstance(case, dict) or not isinstance(case.get("mesh"), dict):
        raise TypeError("Нужен объект с параметрами сетки mesh")
    grid = case.pop("mesh")
    if "outer_xy_m" in grid:
        mesh = build_polygon_plate_mesh(**grid)
    else:
        mesh = build_rect_mesh(**grid)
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
    supports = _parse_supports(case.pop("supports")) if "supports" in case else None
    provenance = (
        PlateProvenance(**case.pop("provenance")) if "provenance" in case else None
    )
    return run_plate_analysis(
        Mitc4Input(mesh=mesh, **case),
        span_l_m=span,
        support_gaps_m=gaps,
        supports=supports,
        provenance=provenance,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Линейный расчёт плиты MITC4")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = _run_json(args.input.read_text(encoding="utf-8"))
        text = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
        args.out.write_text(text + "\n", encoding="utf-8")
    except (ValueError, TypeError, KeyError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
