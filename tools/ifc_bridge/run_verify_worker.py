"""Запуск проверки IFC в изолированном интерпретаторе, без `PYTHONPATH`.

Запуск: `python -I tools/ifc_bridge/run_verify_worker.py --ifc model.ifc --sha256 <hex>`
или `--self-check` - проверка окружения. Проверку выполняет `verify_worker`.
В stdout - один JSON `WorkerReport`. Коды: 0 - проверено, 1 - дефекты файла,
2 - проверка не выполнена (отчётов нет, причина в stderr).
"""

import argparse
import importlib
import json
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


def _run(
    ifc_path: Path,
    sha256: str,
    expected_path: Path | None,
    html_path: Path | None,
    title: str,
    out_path: Path | None = None,
) -> tuple[str, int]:
    """Проверить файл, записать отчёты и вернуть JSON с кодом выхода."""
    _load_modules()
    from tools.ifc_bridge.verify_worker import _exit_code, _verify, _write_report
    from tools.ifc_bridge.worker_report import render_verification_report

    inputs = {path.resolve() for path in (ifc_path, expected_path) if path is not None}
    for option, path in (("html_out", html_path), ("out_json", out_path)):
        if path is not None and path.resolve() in inputs:
            raise ValueError(f"{option}: отчёт затёр бы входной файл")
    if (
        out_path is not None
        and html_path is not None
        and out_path.resolve() == html_path.resolve()
    ):
        raise ValueError("out_json: пути JSON и HTML совпадают")

    report = _verify(ifc_path, sha256.lower(), expected_path)
    text = json.dumps(asdict(report), allow_nan=False)
    if html_path is not None:
        _write_report(html_path, render_verification_report(report, title=title))
    if out_path is not None:
        _write_report(out_path, text + "\n")
    return text, _exit_code(report)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Проверка файла IFC в изолированном интерпретаторе",
        allow_abbrev=False,
    )
    parser.add_argument("--self-check", action="store_true", help="проверить окружение")
    parser.add_argument("--ifc", type=Path)
    parser.add_argument("--sha256", help="ожидаемый SHA-256 файла")
    parser.add_argument("--expected-json", type=Path, help="список плит SlabSpec, мм")
    parser.add_argument("--out-json", type=Path, help="копия отчёта в файл")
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
    out_path: Path | None = args.out_json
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
            text, code = _run(
                ifc_path, sha256, expected_path, html_path, title, out_path
            )
    except _RUN_ERRORS as exc:
        print(f"run_verify_worker: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR

    print(text)
    return code


if __name__ == "__main__":
    raise SystemExit(run_verify_worker_cli())
