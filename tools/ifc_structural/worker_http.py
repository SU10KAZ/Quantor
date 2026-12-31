"""Внутренний HTTP-исполнитель аудита плит (ADR-0079). Только стандартная библиотека."""

import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_REQUEST_BYTES = 4 * 1024 * 1024
MAX_REPORT_BYTES = 20 * 1024 * 1024
_RUNNER = Path(__file__).resolve().with_name("run_structural_worker.py")
_REPO_ROOT = _RUNNER.parents[2]
_ENV = {"PATH": "/usr/bin:/bin", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}


@dataclass(frozen=True)
class _Limits:
    memory_mb: int
    timeout_s: int
    max_nodes: int


def _run_worker(data: bytes, limits: _Limits) -> bytes:
    with tempfile.TemporaryDirectory(prefix="rebar-audit-") as directory:
        source = Path(directory) / "in.json"
        output = Path(directory) / "out.json"
        source.write_bytes(data)
        command = [
            sys.executable,
            "-I",
            str(_RUNNER),
            "--input",
            str(source),
            "--sha256",
            hashlib.sha256(data).hexdigest(),
            "--output-file",
            str(output),
            "--memory-mb",
            str(limits.memory_mb),
            "--timeout-s",
            str(limits.timeout_s),
            "--max-nodes",
            str(limits.max_nodes),
        ]
        with subprocess.Popen(
            command,
            env=_ENV,
            cwd=_REPO_ROOT,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as proc:
            try:
                code = proc.wait(timeout=limits.timeout_s)
            finally:
                # После выхода родителя в его группе могут оставаться потомки.
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
        if code not in (0, 1):
            raise RuntimeError("Исполнитель завершился без отчёта")
        with output.open("rb") as stream:
            raw = stream.read(MAX_REPORT_BYTES + 1)
        if len(raw) > MAX_REPORT_BYTES:
            raise ValueError("Превышен размер отчёта")
        report = json.loads(raw)
        if not isinstance(report, dict):
            raise TypeError("Ожидается объект отчёта")
        if report.get("worker_exit_code") != code:
            raise ValueError("Неверный отчёт исполнителя")
        return raw


class _WorkerServer(ThreadingHTTPServer):
    def __init__(self, host: str, port: int, wait_s: float, limits: _Limits) -> None:
        self.slot = threading.Semaphore(1)
        self.wait_s = wait_s
        self.limits = limits
        super().__init__((host, port), _Handler)


class _Handler(BaseHTTPRequestHandler):
    server: _WorkerServer
    timeout = 10

    def log_message(self, format: str, *args: object) -> None:
        # В журнал не попадают адреса и параметры запросов.
        pass

    def _reply(self, status: int, payload: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _error(self, status: int, detail: str) -> None:
        self._reply(status, json.dumps({"detail": detail}, ensure_ascii=False).encode())

    def _reject_upload(self, status: int, detail: str) -> None:
        self._error(status, detail)
        # Сразу отдаём отказ. Если клиент ещё пишет тело, резкое закрытие
        # сокета перебьёт ответ ошибкой BrokenPipe. Остаток не накапливаем.
        with suppress(OSError):
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(0.1)
            deadline = time.monotonic() + 0.2
            while time.monotonic() < deadline and self.connection.recv(65536):
                pass

    def do_GET(self) -> None:
        if self.path == "/health":
            self._reply(200, b'{"ok": true}')
        else:
            self._error(404, "Не найдено")

    def _limit(self, name: str, ceiling: int) -> int:
        # Запрос может только уменьшить лимиты исполнителя.
        value = int(self.headers.get(name, str(ceiling)))
        if not 1 <= value <= ceiling:
            raise ValueError("Недопустимый лимит")
        return value

    def do_POST(self) -> None:
        if self.path != "/audit":
            self._error(404, "Не найдено")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (
            "Transfer-Encoding" in self.headers
            or len(lengths) != 1
            or not lengths[0].isdecimal()
        ):
            self._error(400, "Нужен однозначный размер запроса")
            return
        try:
            length = int(lengths[0])
            if length <= 0:
                raise ValueError("Недопустимый размер")
            caps = self.server.limits
            limits = _Limits(
                self._limit("X-Structural-Memory-Mb", caps.memory_mb),
                self._limit("X-Structural-Timeout-S", caps.timeout_s),
                self._limit("X-Structural-Max-Nodes", caps.max_nodes),
            )
        except ValueError:
            self._error(400, "Неверный размер запроса или лимиты расчёта")
            return
        if length > MAX_REQUEST_BYTES:
            self._reject_upload(413, "Размер запроса превышает 4 МБ")
            return
        if not self.server.slot.acquire(timeout=self.server.wait_s):
            self._reject_upload(503, "Исполнитель занят")
            return
        try:
            data = self.rfile.read(length)
            if len(data) != length:
                self._error(400, "Получен неполный запрос")
                return
            report = _run_worker(data, limits)
        except (subprocess.TimeoutExpired, TimeoutError):
            self._error(503, "Превышено время проверки армирования")
            return
        except (OSError, RuntimeError, TypeError, ValueError):
            self._error(503, "Проверка армирования не выполнена")
            return
        finally:
            self.server.slot.release()
        self._reply(200, report)


def create_worker_server(
    host: str = "127.0.0.1",
    port: int = 0,
    *,
    wait_s: float = 0.1,
    memory_mb: int = 1024,
    timeout_s: int = 30,
    max_nodes: int = 20000,
) -> ThreadingHTTPServer:
    return _WorkerServer(host, port, wait_s, _Limits(memory_mb, timeout_s, max_nodes))


if __name__ == "__main__":
    with create_worker_server(
        host=os.environ.get("STRUCTURAL_WORKER_HOST", "0.0.0.0"),
        port=int(os.environ.get("STRUCTURAL_WORKER_PORT", "8091")),
        memory_mb=int(os.environ.get("CAD_REBAR_AUDIT_MEMORY_MB", "1024")),
        timeout_s=int(os.environ.get("CAD_REBAR_AUDIT_TIMEOUT_S", "30")),
        max_nodes=int(os.environ.get("CAD_REBAR_AUDIT_MAX_NODES", "20000")),
    ) as server:
        server.serve_forever()
