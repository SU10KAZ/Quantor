"""Изолированная проверка IFC отдельным процессом (ADR-0035).

Запуск: `python -m tools.ifc_bridge.verify_worker --ifc model.ifc --sha256 <hex>`.
В stdout - один JSON `WorkerReport`. Коды: 0 - проверено, 1 - дефекты файла,
2 - проверка не выполнена (отчёта нет, причина в stderr).
"""

import argparse
import json
import os
import re
import sys
from collections.abc import Iterable, Sequence
from contextlib import redirect_stdout
from dataclasses import asdict
from itertools import chain
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Final

from tools.ifc_bridge.contracts import WorkerReport
from tools.ifc_bridge.worker_report import _is_clean
from tools.ifc_core.ifc_io import ASSUMPTION_SET, Ring, SlabSpec, verify_ifc
from tools.ifc_core.moscow_profile import (
    DIAGNOSTICS_TRUNCATED,
    INVENTORY_TYPES,
    MAX_ENTITY_NAME_LENGTH,
    MAX_ISSUE_LENGTH,
    MAX_MOSCOW_IFC_BYTES,
    MoscowProfileReport,
    check_moscow_ifc,
)

SCHEMA_VERSION: Final = 1
EXIT_OK: Final = 0
EXIT_DEFECTS: Final = 1
EXIT_ERROR: Final = 2

_SHA256_RE: Final = re.compile(r"[0-9a-f]{64}")
_MIN_RING_POINTS: Final = 3
_SLAB_FIELDS: Final = frozenset(
    {
        "element_key",
        "global_id",
        "mark",
        "outer_mm",
        "holes_mm",
        "bottom_mm",
        "top_mm",
    }
)
_OPTIONAL_SLAB_FIELDS: Final = frozenset({"storey", "extra_profiles_mm"})
_PROFILE_FIELDS: Final = frozenset({"outer_mm", "holes_mm"})
_MAX_DIAGNOSTIC_BYTES: Final = 64 * 1024


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("expected_json: ожидалась строка")
    return value


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError("expected_json: ожидалось число")
    number = float(value)
    if not isfinite(number):
        raise ValueError("expected_json: число должно быть конечным")
    return number


def _ring(value: object) -> Ring:
    if not isinstance(value, list) or len(value) < _MIN_RING_POINTS:
        raise ValueError("expected_json: контур - список не менее чем из 3 точек")
    points: list[tuple[float, float]] = []
    for point in value:
        if not isinstance(point, list) or len(point) != 2:
            raise ValueError("expected_json: точка - пара чисел")
        points.append((_number(point[0]), _number(point[1])))
    return tuple(points)


def _holes(value: object) -> tuple[Ring, ...]:
    if not isinstance(value, list):
        raise TypeError("expected_json: holes_mm - список контуров")
    return tuple(_ring(hole) for hole in value)


def _extra_profile(value: object) -> tuple[Ring, tuple[Ring, ...]]:
    if not isinstance(value, dict):
        raise TypeError("expected_json: профиль в extra_profiles_mm - объект")
    if "outer_mm" not in value or value.keys() - _PROFILE_FIELDS:
        raise ValueError("expected_json: неверный набор полей extra_profiles_mm")
    return _ring(value["outer_mm"]), _holes(value.get("holes_mm", []))


def _slab(value: object) -> SlabSpec:
    if (
        not isinstance(value, dict)
        or value.keys() - _OPTIONAL_SLAB_FIELDS != _SLAB_FIELDS
    ):
        raise ValueError("expected_json: неверный набор полей плиты")
    extra_profiles = value.get("extra_profiles_mm", [])
    if not isinstance(extra_profiles, list):
        raise TypeError("expected_json: extra_profiles_mm - список профилей")
    storey = value.get("storey")
    slab = SlabSpec(
        element_key=_text(value["element_key"]),
        global_id=_text(value["global_id"]),
        mark=_text(value["mark"]),
        outer_mm=_ring(value["outer_mm"]),
        holes_mm=_holes(value["holes_mm"]),
        bottom_mm=_number(value["bottom_mm"]),
        top_mm=_number(value["top_mm"]),
        storey=None if storey is None else _text(storey),
        extra_profiles_mm=tuple(_extra_profile(item) for item in extra_profiles),
    )
    if slab.top_mm <= slab.bottom_mm:
        raise ValueError("expected_json: top_mm должен быть больше bottom_mm")
    return slab


def _read_expected(path: Path) -> tuple[SlabSpec, ...]:
    data: object = json.loads(path.read_bytes())
    # Пустой список подтвердил бы файл, в котором ничего не сверялось.
    if not isinstance(data, list) or not data:
        raise ValueError("expected_json: ожидался непустой список плит")
    slabs = tuple(_slab(item) for item in data)
    if len({slab.global_id for slab in slabs}) != len(slabs):
        raise ValueError("expected_json: повтор global_id")
    return slabs


def _profile_issues(profile: MoscowProfileReport) -> list[str]:
    """Нарушения профиля, для которых в `WorkerReport` нет отдельного поля."""
    checks = {
        "moscow:size": profile.size_ok,
        "moscow:spf": profile.spf_ok,
        "moscow:ifc4": profile.ifc4_ok,
    }
    return [name for name, passed in checks.items() if not passed]


def _model_inventory(profile: MoscowProfileReport) -> tuple[tuple[str, int], ...]:
    """Состав модели по счётчикам сканера; файл повторно не читается."""
    if not profile.spf_ok:
        # Сканер остановился на повреждении: неполный счёт нельзя выдавать за состав.
        return ()
    counts = dict(profile.entity_counts)
    totals = (
        (name, sum(counts.get(step_type, 0) for step_type in step_types))
        for name, step_types in INVENTORY_TYPES
    )
    return tuple((name, total) for name, total in totals if total)


def _assumption_count(ifc_path: Path, profile: MoscowProfileReport) -> int:
    """Считать элементы, даже если на одно тело ссылаются несколько наборов."""
    if not profile.spf_ok or not dict(profile.entity_counts).get("IFCPROPERTYSET"):
        return 0

    import ifcopenshell

    try:
        model = ifcopenshell.open(ifc_path, format=".ifc")
        marked = {
            pset.id()
            for pset in model.by_type("IfcPropertySet")
            if pset.Name == ASSUMPTION_SET
        }
        if not marked:
            return 0
        elements: set[int] = set()
        for kind in ("IfcRelDefinesByProperties", "IfcRelDefinesByType"):
            for link in model.by_type(kind):
                if kind == "IfcRelDefinesByType":
                    definitions = link.RelatingType.HasPropertySets or ()
                else:
                    ref = link.RelatingPropertyDefinition
                    definitions = ref if isinstance(ref, tuple) else (ref,)
                if any(pset.id() in marked for pset in definitions):
                    elements.update(
                        obj.id()
                        for obj in link.RelatedObjects
                        if obj.is_a("IfcElement")
                    )
        return len(elements)
    except (ifcopenshell.Error, RuntimeError, AttributeError, TypeError) as exc:
        raise ValueError("Не удалось проверить допущения IFC") from exc


class _Diagnostics:
    """Один бюджет на три списка с резервом под ключи, флаги и маркеры."""

    def __init__(self) -> None:
        self.remaining = _MAX_DIAGNOSTIC_BYTES - 1024
        self.truncated = False

    def limit(
        self, messages: Iterable[str], max_length: int = MAX_ISSUE_LENGTH
    ) -> tuple[str, ...]:
        result: list[str] = []
        truncated = False
        for message in messages:
            if len(message) > max_length:
                message = message[: max_length - 3] + "..."
                truncated = True
            size = len(json.dumps(message)) + 2
            if size > self.remaining:
                truncated = True
                break
            self.remaining -= size
            result.append(message)
        if truncated:
            result.append(DIAGNOSTICS_TRUNCATED)
            self.truncated = True
        return tuple(result)


def _verify(ifc_path: Path, sha256: str, expected_path: Path | None) -> WorkerReport:
    if _SHA256_RE.fullmatch(sha256) is None:
        raise ValueError("sha256: ожидались 64 шестнадцатеричных знака")
    if not ifc_path.is_file():
        raise ValueError("ifc: файл не найден")
    if ifc_path.stat().st_size > MAX_MOSCOW_IFC_BYTES:
        raise ValueError(f"ifc: файл больше {MAX_MOSCOW_IFC_BYTES} байт")
    expected = None if expected_path is None else _read_expected(expected_path)

    profile = check_moscow_ifc(ifc_path, expected_sha256=sha256)
    if "ifcopenshell_unavailable" in profile.schema_issues:
        raise ValueError("ifcopenshell_unavailable")
    issues: Iterable[str] = _profile_issues(profile)
    verification_ok: bool | None = None
    checked_elements = 0
    volumes: dict[str, float] = {}
    assumption_count = _assumption_count(ifc_path, profile)
    if assumption_count:
        issues = chain(issues, ("Quantor_Assumption: черновик исключён из объёмов",))
    elif expected is not None:
        verification = verify_ifc(ifc_path, expected, expected_sha256=sha256)
        if verification.ifc_sha256 != sha256:
            raise ValueError("ifc: файл изменился во время проверки")
        verification_ok = verification.ok
        checked_elements = verification.checked_elements
        volumes = verification.measured_volumes_m3
        issues = chain(issues, verification.issues)

    diagnostics = _Diagnostics()
    schema_issues = diagnostics.limit(profile.schema_issues)
    disallowed = diagnostics.limit(profile.disallowed_entities, MAX_ENTITY_NAME_LENGTH)
    limited_issues = diagnostics.limit(issues)
    return WorkerReport(
        schema_version=SCHEMA_VERSION,
        ifc_sha256=profile.ifc_sha256,
        size_bytes=profile.size_bytes,
        verification_ok=verification_ok,
        checked_elements=checked_elements,
        issues=limited_issues,
        measured_volumes_m3=volumes,
        moscow_content_verified=profile.content_verified and not diagnostics.truncated,
        moscow_reference_view_ok=profile.reference_view_ok,
        moscow_entities_ok=profile.entities_ok,
        moscow_disallowed_entities=disallowed,
        moscow_schema_issues=schema_issues,
        model_inventory=_model_inventory(profile),
        assumption_count=assumption_count,
    )


def _exit_code(report: WorkerReport) -> int:
    # Согласовано с итогом в HTML, в том числе при противоречивых флагах.
    if not report.moscow_reference_view_ok or not report.moscow_entities_ok:
        return EXIT_DEFECTS
    return EXIT_OK if _is_clean(report) else EXIT_DEFECTS


def _write_report(path: Path, text: str) -> None:
    """Заменить отчёт только после успешной записи и закрытия временного файла."""
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete_on_close=False
    ) as temporary:
        if temporary.write(data) != len(data):
            raise OSError("Неполная запись отчёта IFC")
        temporary.close()
        os.replace(temporary.name, path)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Изолированная проверка файла IFC")
    parser.add_argument("--ifc", type=Path, required=True)
    parser.add_argument("--sha256", required=True, help="ожидаемый SHA-256 файла")
    parser.add_argument("--expected-json", type=Path, help="список плит SlabSpec, мм")
    parser.add_argument("--out-json", type=Path, help="копия отчёта в файл")
    return parser


def verify_worker_cli(argv: Sequence[str] | None = None) -> int:
    """Проверить файл и вернуть код выхода процесса."""
    args = _parser().parse_args(argv)
    ifc_path: Path = args.ifc
    sha256: str = args.sha256
    expected_path: Path | None = args.expected_json
    out_path: Path | None = args.out_json
    try:
        if out_path is not None:
            inputs = [path for path in (ifc_path, expected_path) if path is not None]
            if out_path.resolve() in [path.resolve() for path in inputs]:
                raise ValueError("out_json: отчёт затёр бы входной файл")
        # Посторонний вывод библиотек не должен испортить JSON в stdout.
        with redirect_stdout(sys.stderr):
            report = _verify(ifc_path, sha256.lower(), expected_path)
        text = json.dumps(asdict(report), allow_nan=False)
        if out_path is not None:
            _write_report(out_path, text + "\n")
    except (OSError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        print(f"verify_worker: {exc}", file=sys.stderr)
        return EXIT_ERROR

    print(text)
    return _exit_code(report)


if __name__ == "__main__":
    raise SystemExit(verify_worker_cli())
