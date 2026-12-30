"""Запуск проверки IFC в изолированном интерпретаторе, без `PYTHONPATH`.

Запуск: `python -I tools/ifc_bridge/run_verify_worker.py --ifc model.ifc --sha256 <hex>`
или `--self-check` - проверка окружения. Проверку выполняет `verify_worker`.
В stdout - один JSON `WorkerReport`. Коды: 0 - проверено, 1 - дефекты файла,
2 - проверка не выполнена (отчётов нет, причина в stderr).
"""

import argparse
import importlib
import json
import os
import sys
from collections.abc import Sequence
from contextlib import redirect_stdout
from dataclasses import asdict
from pathlib import Path
from typing import Final

# С ключом -I корня репозитория в sys.path нет.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

EXIT_ERROR: Final = 2
_DEFAULT_TITLE: Final = "Отчёт проверки IFC Quantor"
# `validate` и `geom` нужны самой проверке: без них она дала бы ложный дефект файла.
_REQUIRED_MODULES: Final = (
    "tools.ifc_bridge.verify_worker",
    "tools.ifc_bridge.worker_report",
    "tools.ifc_core.moscow_profile",
    "ifcopenshell",
    "ifcopenshell.validate",
    "ifcopenshell.geom",
)
# Необработанное исключение дало бы код 1, то есть «дефекты файла».
_RUN_ERRORS: Final = (
    ArithmeticError,
    AssertionError,
    AttributeError,
    ImportError,
    LookupError,
    MemoryError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)


def _load_modules() -> None:
    for name in _REQUIRED_MODULES:
        importlib.import_module(name)


def _write_html(path: Path, html: str) -> None:
    """Записать отчёт так, чтобы неполный файл не появился под итоговым именем."""
    data = html.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _run(
    ifc_path: Path,
    sha256: str,
    expected_path: Path | None,
    html_path: Path | None,
    title: str,
) -> tuple[str, int]:
    """Проверить файл, записать HTML и вернуть JSON отчёта с кодом выхода."""
    _load_modules()
    from tools.ifc_bridge.verify_worker import EXIT_DEFECTS, EXIT_OK, _verify
    from tools.ifc_bridge.worker_report import render_verification_report

    if html_path is not None:
        inputs = [path for path in (ifc_path, expected_path) if path is not None]
        if html_path.resolve() in [path.resolve() for path in inputs]:
            raise ValueError("html_out: отчёт затёр бы входной файл")

    report = _verify(ifc_path, sha256.lower(), expected_path)
    text = json.dumps(asdict(report), allow_nan=False)
    if html_path is not None:
        _write_html(html_path, render_verification_report(report, title=title))
    # Условие то же, что в `verify_worker_cli`: любое замечание снимает один из флагов.
    verified = report.moscow_content_verified and report.verification_ok is not False
    return text, EXIT_OK if verified else EXIT_DEFECTS


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Проверка файла IFC в изолированном интерпретаторе",
        allow_abbrev=False,
    )
    parser.add_argument("--self-check", action="store_true", help="проверить окружение")
    parser.add_argument("--ifc", type=Path)
    parser.add_argument("--sha256", help="ожидаемый SHA-256 файла")
    parser.add_argument("--expected-json", type=Path, help="список плит SlabSpec, мм")
    parser.add_argument("--html-out", type=Path, help="отчёт HTML")
    parser.add_argument("--title", default=_DEFAULT_TITLE, help="заголовок отчёта HTML")
    return parser


def run_verify_worker_cli(argv: Sequence[str] | None = None) -> int:
    """Проверить файл или окружение и вернуть код выхода процесса."""
    parser = _parser()
    args = parser.parse_args(argv)
    self_check: bool = args.self_check
    ifc_path: Path | None = args.ifc
    sha256: str | None = args.sha256
    expected_path: Path | None = args.expected_json
    html_path: Path | None = args.html_out
    title: str = args.title
    try:
        # Посторонний вывод библиотек не должен испортить JSON в stdout.
        with redirect_stdout(sys.stderr):
            if self_check:
                _load_modules()
                return 0
            if ifc_path is None or sha256 is None:
                parser.error("нужны --ifc и --sha256 либо --self-check")
            text, code = _run(ifc_path, sha256, expected_path, html_path, title)
    except _RUN_ERRORS as exc:
        print(f"run_verify_worker: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR

    print(text)
    return code


if __name__ == "__main__":
    raise SystemExit(run_verify_worker_cli())
