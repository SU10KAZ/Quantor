"""Запуск аудита через python -I. Отчёт пишется только в --output-file."""

import argparse
import hashlib
import importlib
import json
import os
import signal
import sys
from collections.abc import Sequence
from contextlib import redirect_stdout, suppress
from pathlib import Path
from types import FrameType
from typing import Final

# При -I каталог скрипта и корень репозитория отсутствуют в sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_REPORT_READY = 10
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


def _timeout(signum: int, frame: FrameType | None) -> None:
    raise TimeoutError("Превышено время расчёта")


def _limits(memory_mb: int, timeout_s: int) -> None:
    if sys.platform == "win32":
        return
    import resource

    if hasattr(resource, "RLIMIT_AS"):
        limit = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    if hasattr(resource, "RLIMIT_CPU"):
        signal.signal(signal.SIGXCPU, _timeout)
        resource.setrlimit(resource.RLIMIT_CPU, (timeout_s, timeout_s + 1))
    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(timeout_s)


def _calculate(case: dict[str, object], output: Path, max_nodes: int) -> int:
    from tools.ifc_structural.structural_worker import run_audit

    report, code = run_audit(case, max_nodes=max_nodes)
    with output.open("w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False)
    return code


def _run(source: Path, digest: str, output: Path, max_nodes: int) -> int:
    if source.resolve() == output.resolve() or (
        output.exists() and source.samefile(output)
    ):
        raise ValueError("--output-file совпадает с --input")
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest.lower():
        raise ValueError("SHA-256 входного файла не совпадает")
    case = json.loads(raw.decode("utf-8"))
    if not isinstance(case, dict):
        raise TypeError("Ожидается объект задания")

    if case.get("mode") != "mode_a_mitc4" or sys.platform == "win32":
        return _calculate(case, output, max_nodes)

    # При нехватке памяти OpenBLAS может вызвать exit(1) в обход Python.
    # Отдельный код дочернего процесса подтверждает, что файл уже закрыт.
    pid = os.fork()
    if pid == 0:
        os._exit(_REPORT_READY + _calculate(case, output, max_nodes))
    try:
        _, status = os.waitpid(pid, 0)
    except BaseException:
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        raise
    code = os.waitstatus_to_exitcode(status) - _REPORT_READY
    if code not in (0, 1):
        raise RuntimeError("Решатель завершился без отчёта")
    return code


def run_structural_worker_cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--output-file", type=Path)
    parser.add_argument("--memory-mb", type=int, default=1024)
    parser.add_argument("--timeout-s", type=int, default=30)
    parser.add_argument("--max-nodes", type=int, default=20000)
    args = parser.parse_args(argv)
    if min(args.memory_mb, args.timeout_s, args.max_nodes) < 1:
        parser.error("Лимиты должны быть положительными")
    try:
        with redirect_stdout(sys.stderr):
            _limits(args.memory_mb, args.timeout_s)
            if args.self_check:
                # Базовая установка обслуживает импорт без зависимостей режима А.
                importlib.import_module("tools.ifc_structural.structural_worker")
                return 0
            if not (args.input and args.sha256 and args.output_file):
                parser.error("Нужны --input, --sha256 и --output-file")
            return _run(args.input, args.sha256, args.output_file, args.max_nodes)
    except _RUN_ERRORS as exc:
        # Код 1 зарезервирован за доменным отказом с полным отчётом.
        print(f"structural_worker: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    # Перехватываем также вывод нативных библиотек и ограничиваем потоки BLAS.
    os.dup2(2, 1)
    os.environ["OMP_NUM_THREADS"] = os.environ["OPENBLAS_NUM_THREADS"] = "1"
    sys.dont_write_bytecode = True
    raise SystemExit(run_structural_worker_cli())
