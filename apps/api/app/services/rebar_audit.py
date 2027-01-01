"""Разовый запуск изолированного аудита без записи в БД и объектное хранилище."""

from __future__ import annotations

import asyncio
import hashlib
from collections import Counter

import httpx

from app.contracts.rebar_audit import (
    RebarAuditModeARequest,
    RebarAuditModeBRequest,
    RebarAuditResponse,
)
from app.core.config import Settings
from app.errors import DomainError, ErrorCode

_MAX_REQUEST_BYTES = 4 * 1024 * 1024
_MAX_REPORT_BYTES = 20 * 1024 * 1024
_Request = RebarAuditModeARequest | RebarAuditModeBRequest


async def _run_worker(url: str, data: bytes, settings: Settings) -> bytearray:
    headers = {
        "Content-Type": "application/json",
        "Accept-Encoding": "identity",
        "X-Structural-Memory-Mb": str(settings.cad_rebar_audit_memory_mb),
        "X-Structural-Timeout-S": str(settings.cad_rebar_audit_timeout_s),
        "X-Structural-Max-Nodes": str(settings.cad_rebar_audit_max_nodes),
    }
    timeout = settings.cad_rebar_audit_timeout_s + 5
    endpoint = f"{url.rstrip('/')}/audit"
    async with (
        asyncio.timeout(timeout),
        httpx.AsyncClient(timeout=timeout, trust_env=False) as client,
        client.stream("POST", endpoint, content=data, headers=headers) as response,
    ):
        if response.status_code != 200:
            raise DomainError(ErrorCode.WORKER_UNAVAILABLE, "Исполнитель расчёта плит недоступен")
        if response.headers.get("content-encoding", "identity") != "identity":
            raise ValueError("Недопустимая кодировка отчёта")
        if int(response.headers.get("content-length", "0")) > _MAX_REPORT_BYTES:
            raise ValueError("Превышен размер отчёта")
        raw = bytearray()
        async for chunk in response.aiter_bytes():
            if len(raw) + len(chunk) > _MAX_REPORT_BYTES:
                raise ValueError("Превышен размер отчёта")
            raw.extend(chunk)
        return raw


def _read_report(raw: bytearray, body: _Request) -> RebarAuditResponse:
    report = RebarAuditResponse.model_validate_json(raw)
    code = report.worker_exit_code
    origin = body.provenance
    expected_gamma_f = (
        body.apply_gamma_f
        if isinstance(body, RebarAuditModeBRequest) and not body.metadata.includes_gamma_f
        else 1.0
    )
    valid = (
        report.submission_ready is False
        and report.applied_gamma_f == expected_gamma_f
        and report.applied_gamma_b == body.slab.gamma_b
        and report.applied_a_mm == body.slab.a_mm
        and report.mode == body.mode
        and report.revision_id == origin.revision_id
        and report.masks_job_id == origin.masks_job_id
        and report.slab_global_id == origin.slab_global_id
    )
    if not valid:
        raise ValueError("Отчёт не соответствует заданию")

    if isinstance(body, RebarAuditModeBRequest):
        if (
            report.source_sha256 != hashlib.sha256(body.table_text.encode("utf-8")).hexdigest()
            or report.software != body.metadata.software
            or report.software_version != body.metadata.software_version
            or report.status == "OUT_OF_LINEAR_RANGE"
        ):
            raise ValueError("Неверное происхождение усилий")
    elif (
        report.source_sha256 is not None
        or report.software is not None
        or report.software_version is not None
        or report.status == "IMPORT_REJECTED"
    ):
        raise ValueError("Смешаны режимы расчёта")

    counts = Counter[str](c.status for c in report.cells)
    colors = {"red", "yellow", "green", "grey"}
    if (
        report.summary.total_cells != len(report.cells)
        or set(report.summary.area_m2) != colors
        or report.summary.counts != {color: counts[color] for color in colors}
        or (code == 0) != (report.status == "OK")
        or (code == 1 and (not report.issues or counts["grey"] != len(report.cells)))
        or (code == 0 and counts["grey"] == len(report.cells))
    ):
        raise ValueError("Несогласованный результат проверки")
    return report


async def run_audit(body: _Request, settings: Settings) -> RebarAuditResponse:
    url = settings.cad_rebar_audit_worker_url.strip()
    if not url:
        raise DomainError(ErrorCode.WORKER_UNAVAILABLE, "Исполнитель расчёта плит не подключён")
    data = body.model_dump_json(exclude_none=True).encode("utf-8")
    if len(data) > _MAX_REQUEST_BYTES:
        raise DomainError(ErrorCode.UPLOAD_TOO_LARGE, "Размер запроса превышает 4 МБ")
    try:
        raw = await _run_worker(url, data, settings)
        return await asyncio.to_thread(_read_report, raw, body)
    except (TimeoutError, httpx.TimeoutException):
        raise DomainError(
            ErrorCode.WORKER_UNAVAILABLE, "Превышено время проверки армирования"
        ) from None
    except (httpx.HTTPError, httpx.InvalidURL, OSError):
        raise DomainError(ErrorCode.WORKER_UNAVAILABLE) from None
    except ValueError:
        raise DomainError(ErrorCode.WORKER_UNAVAILABLE, "Получен некорректный отчёт") from None
