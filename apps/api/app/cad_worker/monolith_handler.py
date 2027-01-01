"""Тело задания `cad_monolith`: исходный PDF ревизии -> run_monolith.py -> маски (ADR-0002).

CLI не импортируется: он работает подпроцессом интерпретатора движка (`-I`, пустое окружение,
новая группа процессов, пределы времени и памяти):

    <python> -I run_monolith.py --pdf <source.pdf> [--pages N1 N2 ...] \
        --params <v1.json> --out <out_dir>

Номера страниц `--pages` — 1-based (`>= 1`). Выходной файл: `<out_dir>/monolith_pages.json`
(схема `cad_monolith.pages.v1`). Код выхода 2 — ошибка входа, причина JSON `{"code", "message"}`
в stderr. Параметры и версия — пин генератора `cad_monolith` из `pins.json`.

Результат публикуется после сверки контракта и под блокировкой строки задания: артефакт
`monolith_pages.json`, полистовые маски в ObjectStorage и upsert строк `cad_monolith_sheets`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import shutil
import tempfile
import uuid
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from time import perf_counter
from typing import Any, Final

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import monolith_ai_calibrate, monolith_ai_review
from app.cad_worker.handler import (
    CadError,
    _discard,
    _download,
    _fail,
    _run_while_owned,
    _sha256,
    _still_owned,
    _upload,
)
from app.cad_worker.mep_handler import _generator_failure, _read_json_file
from app.contracts.cad_monolith import (
    MONOLITH_PAGES_SCHEMA,
    CadMonolithSheetHints,
    MonolithPageFile,
    MonolithPagesFile,
    MonolithPlanViews,
    MonolithStageMode,
)
from app.core.config import Settings
from app.core.logging import get_logger
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import DocumentRevision, Job
from app.services import cad as cad_service
from app.services import (
    cad_building_prebuild,
    cad_mask_site,
    cad_monolith,
    cad_monolith_neighbours,
    cad_pins,
    cad_progress,
    pipeline_auto,
    tender_base_auto,
)
from app.services import jobs as jobs_service
from app.services.cad_monolith_regions import (
    VIEW_AXES_NOTE,
    SheetRegionContext,
    check_plan_masks,
    filter_page_elements_by_regions,
    load_revision_region_contexts,
    normalize_point_from_mediabox,
    select_monolith_plan_pages,
)
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

log = get_logger(__name__)

_ACCEPTED_SCALE_SOURCES: Final = frozenset({"dimension_chains", "axis_grid"})
_ACCEPTED_SCALE_STATUS: Final = "dimension_checks_passed"
_SCALE_REL_TOLERANCE: Final = 1e-3
_VOLUME_PROFILE_ARTIFACT: Final = "volume_profile.json"
# Генератор пишет маски с отступами: у тома на 259 листов это 48 МБ, а те же данные без них - 24 МБ.
# Предел хранения относится к плотной записи, сырой файл ограничен отдельно.
_RAW_PAGES_MAX_BYTES: Final = 4 * cad_service.MAX_JSON_ARTIFACT_BYTES
_PAGES_TOO_LARGE: Final = "monolith_pages.json больше допустимого размера"
_VIEW_MASKS_SCRIPT: Final = (
    Path(__file__).resolve().parents[4] / "tools/cad_engine/monolith_view_masks.py"
)


def _requested_pages(job: Job) -> list[int] | None:
    """Страницы из задания (1-based): `None` — все; иное — список уникальных int >= 1."""
    raw = job.payload.get("page_indexes")
    if raw is None:
        return None
    if (
        not isinstance(raw, list)
        or not raw
        or not all(type(item) is int and item >= 1 for item in raw)
        or len(set(raw)) != len(raw)
    ):
        raise CadError(ErrorCode.CAD_PARAMS_INVALID, "страницы монолита заданы неверно")
    return [int(item) for item in raw]


def _requested_hints(job: Job) -> CadMonolithSheetHints | None:
    """Подсказки листа из задания (`None`, если не заданы)."""
    raw = job.payload.get("hints")
    if raw is None:
        return None
    try:
        return CadMonolithSheetHints.model_validate(raw)
    except ValidationError as error:
        raise CadError(ErrorCode.CAD_PARAMS_INVALID, "подсказки монолита заданы неверно") from error


def _requested_max_iterations(job: Job) -> int:
    raw = job.payload.get("max_iterations", 3)
    if type(raw) is not int or not 1 <= raw <= 5:
        raise CadError(ErrorCode.CAD_PARAMS_INVALID, "max_iterations должен быть целым от 1 до 5")
    return raw


def _requested_stage_mode(job: Job) -> MonolithStageMode:
    raw = job.payload.get("stage_mode")
    if raw is None:
        return "ai_review" if bool(job.payload.get("run_ai_review", False)) else "full"
    if raw == "full":
        return "full"
    if raw == "auto_masks":
        if (
            job.payload.get("run_ai_review")
            or job.payload.get("page_indexes") is not None
            or job.payload.get("hints") is not None
        ):
            raise CadError(ErrorCode.CAD_PARAMS_INVALID, "Авторазбор требует полный том КР")
        return "auto_masks"
    if raw == "axes_only":
        if job.payload.get("run_ai_review", False):
            raise CadError(ErrorCode.CAD_PARAMS_INVALID, "axes_only несовместим с run_ai_review")
        return "axes_only"
    if raw == "calibrate_profile":
        return "calibrate_profile"
    if raw == "apply_profile":
        return "apply_profile"
    if raw == "ai_review":
        return "ai_review"
    raise CadError(ErrorCode.CAD_PARAMS_INVALID, "stage_mode монолита задан неверно")


def _hints_non_empty(hints: CadMonolithSheetHints | None) -> bool:
    return hints is not None and bool(
        hints.exclude_bboxes_pt
        or hints.missing_wall_bboxes_pt
        or hints.close_gap_px is not None
        or hints.max_cell_m2 is not None
    )


def _write_hints_file(path: Path, hints: CadMonolithSheetHints) -> Path:
    path.write_text(
        json.dumps(hints.model_dump(mode="json", exclude_none=True), ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def _sanitize_note(text: str) -> str:
    """Убрать NUL-байты (`\\x00`), которые не принимает PostgreSQL JSONB."""
    return text.replace("\x00", "").strip()


def _clear_dir(directory: Path) -> None:
    for entry in directory.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _sheet_summary(
    page_item: MonolithPageFile,
    current_hints: CadMonolithSheetHints,
    *,
    region_ctx: SheetRegionContext | None = None,
) -> dict[str, object]:
    summary: dict[str, object] = {
        "page": page_item.page,
        "status": page_item.status,
        "sheet_kind": page_item.sheet.kind,
        "extraction_mode": page_item.sheet.mode,
        "title": page_item.sheet.title,
        "scale_confirmed": (
            bool(page_item.scale.confirmed) if page_item.scale is not None else False
        ),
        "totals": {
            key: {"n": total.n, "area_m2": total.area_m2} for key, total in page_item.totals.items()
        },
        "elements_count": len(page_item.elements),
        "page_size_pt": list(page_item.diagnostics.page_size_pt),
        "rotation": page_item.diagnostics.rotation,
        "current_hints": current_hints.model_dump(mode="json", exclude_none=True),
    }
    if page_item.axes is not None and (page_item.axes.x_pt or page_item.axes.y_pt):
        summary["axes"] = {
            "x": sorted(page_item.axes.x_pt),
            "y": sorted(page_item.axes.y_pt),
        }
    if region_ctx is not None:
        if region_ctx.plan_regions_norm:
            summary["plan_regions_norm"] = [list(box) for box in region_ctx.plan_regions_norm]
        if region_ctx.legend_notes:
            summary["legend_notes"] = list(region_ctx.legend_notes)
    return summary


async def _read_scale_artifact_bytes(
    storage: ObjectStorage,
    *,
    key: str,
    expected_sha256: object,
) -> bytes | None:
    """Прочитать `scale.json` из хранилища в пределах лимита JSON-артефактов и сверить sha256."""
    try:
        stat = await storage.stat(key)
    except ObjectNotFoundError:
        return None
    if stat.size > cad_service.MAX_JSON_ARTIFACT_BYTES:
        return None
    chunks: list[bytes] = []
    size = 0
    try:
        async for chunk in storage.iter_stream(key):
            size += len(chunk)
            if size > cad_service.MAX_JSON_ARTIFACT_BYTES:
                return None
            chunks.append(chunk)
    except ObjectNotFoundError:
        return None
    data = b"".join(chunks)
    if (
        not isinstance(expected_sha256, str)
        or not expected_sha256
        or hashlib.sha256(data).hexdigest() != expected_sha256
    ):
        return None
    return data


def _confirmed_scale_factor(raw: bytes) -> float | None:
    """Вернуть `mm_per_pdf_point_fitted`, если `scale.json` подтверждён по цепочкам/сетке осей."""
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    if parsed.get("status") != _ACCEPTED_SCALE_STATUS:
        return None
    if parsed.get("source") not in _ACCEPTED_SCALE_SOURCES:
        return None
    fitted = parsed.get("mm_per_pdf_point_fitted")
    if isinstance(fitted, bool) or not isinstance(fitted, int | float):
        return None
    value = float(fitted)
    return value if math.isfinite(value) and value > 0.0 else None


def _write_scale_file(target_dir: Path, page_num: int, data: bytes) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    scale_path = target_dir / f"p{page_num:04d}_scale.json"
    scale_path.write_bytes(data)
    return scale_path


async def _download_page_scales(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    pages: list[int] | None,
    target_dir: Path,
) -> dict[int, Path]:
    """Собрать подтверждённые `scale.json` страниц из последних `cad_pdf_convert` ревизии.

    Номера страниц в возвращаемом словаре — 1-based (как `--scale PAGE=ПУТЬ` в `run_monolith.py`).
    Для каждой страницы берётся только последнее успешное преобразование, покрывающее эту страницу:
    старые преобразования не перебираются. Если у нескольких видов одного листа подтверждённые
    масштабы расходятся больше 0.1 %, страница остаётся без `--scale`.
    """
    convert_jobs = (
        (
            await session.execute(
                select(Job)
                .where(
                    Job.workspace_id == workspace_id,
                    Job.project_id == project_id,
                    Job.job_type == JobType.CAD_PDF_CONVERT,
                    Job.status == JobStatus.SUCCEEDED,
                    Job.payload["revision_id"].astext == str(revision_id),
                )
                .order_by(Job.created_at.desc(), Job.id.desc())
            )
        )
        .scalars()
        .all()
    )
    wanted = set(pages) if pages is not None else None
    seen_pages: set[int] = set()
    scale_files: dict[int, Path] = {}
    for convert_job in convert_jobs:
        if wanted is not None and seen_pages >= wanted:
            break
        result = cad_service.current_result(convert_job)
        attempt = result.get("attempt")
        raw_pages = result.get("pages")
        if type(attempt) is not int or not isinstance(raw_pages, list):
            continue
        for page_entry in raw_pages:
            if not isinstance(page_entry, dict):
                continue
            page_index = page_entry.get("index")
            if type(page_index) is not int or page_index < 0:
                continue
            page_num = page_index + 1
            if wanted is not None and page_num not in wanted:
                continue
            if page_num in seen_pages:
                continue
            seen_pages.add(page_num)

            views = page_entry.get("views")
            if not isinstance(views, list):
                continue
            candidates: list[tuple[float, bytes]] = []
            for view in views:
                if not isinstance(view, dict):
                    continue
                view_no = view.get("view")
                if (
                    type(view_no) is not int
                    or view.get("scale_status") != _ACCEPTED_SCALE_STATUS
                    or view.get("scale_source") not in _ACCEPTED_SCALE_SOURCES
                ):
                    continue
                try:
                    name = f"{cad_service.view_folder(page_index, view_no)}/scale.json"
                except ValueError:
                    continue
                artifact = cad_service.find_artifact(convert_job, name, attempt)
                if artifact is None:
                    continue
                key = cad_service.artifact_storage_key(revision_id, convert_job.id, attempt, name)
                if artifact.get("key") != key:
                    continue
                raw = await _read_scale_artifact_bytes(
                    storage, key=key, expected_sha256=artifact.get("sha256")
                )
                if raw is None:
                    continue
                factor = _confirmed_scale_factor(raw)
                if factor is not None:
                    candidates.append((factor, raw))
            if not candidates:
                continue
            factors = [item[0] for item in candidates]
            if max(factors) / min(factors) - 1.0 > _SCALE_REL_TOLERANCE:
                continue
            scale_files[page_num] = await asyncio.to_thread(
                _write_scale_file, target_dir, page_num, candidates[0][1]
            )
    return scale_files


def _axis_scale_script_path() -> Path | None:
    """Путь к легковесному экстрактору масштаба по сетке осей (`monolith_axis_scale.py`)."""
    candidate = (
        Path(__file__).resolve().parents[4] / "tools" / "cad_engine" / "monolith_axis_scale.py"
    )
    return candidate if candidate.is_file() else None


_SCALE_FILE_NAME_RE: Final = re.compile(r"^p(\d+)_scale$")


def _prepare_axis_scale_argv(
    settings: Settings,
    *,
    pdf: Path,
    params_file: Path,
    missing_pages: list[int] | None,
    target_dir: Path,
) -> list[str] | None:
    python = settings.cad_engine_python.strip()
    script = _axis_scale_script_path()
    gen_root = cad_pins.generators_root(settings)
    if gen_root is None:
        runner = cad_monolith.runner_path(settings)
        if runner is not None and runner.parent.name == "cad_monolith":
            gen_root = runner.parent.parent
    if (
        not python
        or not Path(python).is_file()
        or script is None
        or gen_root is None
        or not (gen_root / "cad_monolith").is_dir()
    ):
        return None
    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    return [
        python,
        "-I",
        str(script),
        "--pdf",
        str(pdf),
        "--generators-root",
        str(gen_root),
        *(["--pages", *(str(p) for p in missing_pages)] if missing_pages else []),
        "--params",
        str(params_file),
        "--out-dir",
        str(target_dir),
    ]


def _selected_plans(path: Path, pdf: str, params: str, version: str) -> list[int]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Нет списка планов КР")
    data = _read_json_file(path)
    pages = data.get("pages")
    if (
        data.get("schema") != "cad_monolith.selection.v1"
        or data.get("pdf_sha256") != pdf
        or data.get("params_sha256") != params
        or data.get("generator_version") != version
        or not isinstance(pages, list)
        or any(type(n) is not int or n < 1 for n in pages)
        or sorted(set(pages)) != pages
    ):
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Неверный список планов КР")
    return pages


def _collect_axis_scale_files(target_dir: Path, existing_pages: set[int]) -> dict[int, Path]:
    found: dict[int, Path] = {}
    for path in sorted(target_dir.glob("p*_scale.json")):
        match = _SCALE_FILE_NAME_RE.fullmatch(path.stem)
        if not match:
            continue
        page_num = int(match.group(1))
        if page_num in existing_pages:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if _confirmed_scale_factor(raw) is not None:
            found[page_num] = path
    return found


async def _compute_missing_axis_scales(
    session: AsyncSession,
    job: Job,
    *,
    owner: str | None,
    attempt: int,
    settings: Settings,
    pdf: Path,
    params_file: Path,
    pages: list[int] | None,
    scale_files: dict[int, Path],
    target_dir: Path,
) -> list[int] | None:
    """Добрать `scale.json` по сетке осей для страниц без масштаба от `cad_pdf_convert`.

    Работает в изолированном подпроцессе `CAD_ENGINE_PYTHON`; при отсутствии окружения или сбое
    безопасно возвращает пустой список (без падения задания). При потере аренды возвращает `None`.
    """
    missing_pages: list[int] | None = None
    if pages is not None:
        missing_pages = [p for p in pages if p not in scale_files]
        if not missing_pages:
            return []

    argv = await asyncio.to_thread(
        _prepare_axis_scale_argv,
        settings,
        pdf=pdf,
        params_file=params_file,
        missing_pages=missing_pages,
        target_dir=target_dir,
    )
    if argv is None:
        return []

    outcome = await _run_while_owned(
        session,
        job,
        owner,
        attempt,
        argv,
        limit_seconds=min(300.0, float(settings.cad_total_timeout_seconds)),
        poll_interval=settings.worker_heartbeat_interval_seconds,
        memory_limit_mb=settings.cad_max_memory_mb,
    )
    if outcome is None:
        return None
    code, output = outcome
    if code != 0:
        detail = output.decode("utf-8", errors="replace")
        log.warning(
            "cad_monolith_axis_scale_failed",
            job_id=str(job.id),
            exit_code=code,
            detail=_sanitize_note(detail[:300]),
        )
        return []

    found = await asyncio.to_thread(_collect_axis_scale_files, target_dir, set(scale_files))
    scale_files.update(found)
    return sorted(found)


def _write_bytes_file(target_path: Path, data: bytes) -> Path:
    target_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target_path.write_bytes(data)
    return target_path


async def _download_latest_profile(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    target_path: Path,
) -> tuple[Path, dict[str, Any]] | None:
    """Найти последний успешный `cad_monolith` с профилем тома и скачать `volume_profile.json`."""
    monolith_jobs = (
        (
            await session.execute(
                select(Job)
                .where(
                    Job.workspace_id == workspace_id,
                    Job.project_id == project_id,
                    Job.job_type == JobType.CAD_MONOLITH,
                    Job.status == JobStatus.SUCCEEDED,
                    Job.payload["revision_id"].astext == str(revision_id),
                )
                .order_by(Job.created_at.desc(), Job.id.desc())
            )
        )
        .scalars()
        .all()
    )
    for mjob in monolith_jobs:
        result = cad_service.current_result(mjob)
        attempt = result.get("attempt")
        raw_profile = result.get("profile")
        if type(attempt) is not int or not isinstance(raw_profile, dict):
            continue
        artifact_name = raw_profile.get("artifact_name")
        if not isinstance(artifact_name, str) or not artifact_name:
            artifact_name = _VOLUME_PROFILE_ARTIFACT
        artifact = cad_service.find_artifact(mjob, artifact_name, attempt)
        if artifact is None:
            continue
        key = cad_service.artifact_storage_key(revision_id, mjob.id, attempt, artifact_name)
        if artifact.get("key") != key:
            continue
        raw_bytes = await _read_scale_artifact_bytes(
            storage, key=key, expected_sha256=artifact.get("sha256")
        )
        if raw_bytes is None:
            continue
        try:
            parsed = json.loads(raw_bytes)
        except ValueError:
            continue
        if (
            not isinstance(parsed, dict)
            or parsed.get("schema") != monolith_ai_calibrate.VOLUME_PROFILE_SCHEMA
        ):
            continue
        saved = await asyncio.to_thread(_write_bytes_file, target_path, raw_bytes)
        return saved, dict(raw_profile)
    return None


def _apply_region_filters(
    document: MonolithPagesFile,
    region_contexts: Mapping[int, SheetRegionContext],
    extra_qa_notes: dict[int, list[str]] | None,
) -> tuple[MonolithPagesFile, dict[int, list[str]] | None]:
    """Применить фильтр `Region` (штамп/таблицы/ROI плана) ко всем страницам результата."""
    if not region_contexts or not document.pages:
        return document, extra_qa_notes
    updated_pages: list[MonolithPageFile] = []
    any_changed = False
    notes_map: dict[int, list[str]] = (
        {page: list(items) for page, items in extra_qa_notes.items()}
        if extra_qa_notes is not None
        else {}
    )
    for page_item in document.pages:
        filtered, removed = filter_page_elements_by_regions(
            page_item, region_contexts.get(page_item.page)
        )
        updated_pages.append(filtered)
        if removed > 0:
            any_changed = True
            notes_map.setdefault(page_item.page, []).append(
                f"Фильтр ROI распознавания: отсечено элементов вне плана/в штампе — {removed}"
            )
    if not any_changed:
        return document, extra_qa_notes
    return document.model_copy(update={"pages": updated_pages}), notes_map


def _effective_pages(
    pages: list[int] | None,
    stage_mode: MonolithStageMode,
    region_contexts: Mapping[int, SheetRegionContext],
) -> list[int] | None:
    if stage_mode in ("axes_only", "auto_masks"):
        selected = select_monolith_plan_pages(region_contexts, pages)
        if selected == []:
            # Пустой --pages для CLI означает весь PDF; не запускать и экстрактор масштаба.
            raise CadError(ErrorCode.CAD_PARAMS_INVALID, "Нет страниц с планом для обработки КР")
        return selected
    if pages is not None or stage_mode not in ("calibrate_profile", "apply_profile"):
        return pages
    plan_pages = sorted(p for p, ctx in region_contexts.items() if ctx.plan_regions_norm)
    return plan_pages or None


def _divided_regions(
    document: MonolithPagesFile, regions: Mapping[int, list[list[float]]]
) -> dict[int, list[list[float]]]:
    """Листы, где движок разделил общую рамку нескольких планов на колонки.

    Замена рамки принимается, только если колонки закрывают её целиком и без наложений. Иначе
    рамки остаются прежними, и несовпадение находит сверка осей.
    """
    result: dict[int, list[list[float]]] = {}
    for page in document.pages:
        whole = regions.get(page.page, [])
        views = [view.bounds_norm for view in page.diagnostics.region_candidates]
        if len(views) <= len(whole):
            continue
        rest = iter(views)
        for left, top, right, bottom in whole:
            edge = left
            while edge < right:
                part = next(rest, None)
                if part is None or part[:2] != [edge, top] or part[2] <= edge or part[3] != bottom:
                    break
                edge = part[2]
            if edge != right:
                break
        else:
            if next(rest, None) is None:
                result[page.page] = views
    return result


def _check_region_axes(
    document: MonolithPagesFile, regions: Mapping[int, list[list[float]]]
) -> list[int]:
    """Сверить весь ответ ROI. Не принимать основную сетку за несколько корпусов."""
    invalid = CadError(ErrorCode.CAD_ENGINE_FAILED, "Проверка осей не соответствует видам листа")
    if {p.page for p in document.pages} != regions.keys():
        raise invalid
    complete: list[int] = []
    for page in document.pages:
        expected = regions[page.page]
        views = page.diagnostics.region_candidates
        if (
            len(views) != len(expected)
            or page.elements
            or page.totals
            or page.sheet.mode != "axes_only"
            or (page.scale and page.scale.confirmed)
        ):
            raise invalid
        supported = True
        for i, view in enumerate(views, 1):
            if view.roi != i or view.bounds_norm != expected[i - 1]:
                raise invalid
            if view.axes is None:
                if view.building_axes or not view.reason:
                    raise invalid
                supported = False
                continue
            grids = view.building_axes
            if len(grids) > 1 and grids.get(view.primary_building or "") != view.axes:
                raise invalid
            if grids and view.axes not in grids.values():
                raise invalid
            for grid in list(grids.values()) or [view.axes]:
                if not grid.x_pt or not grid.y_pt or grid.rotation_deg not in (0, 90):
                    raise invalid
                labels = grid.x_pt.keys() | grid.y_pt.keys()
                if view.marker_warnings or not labels.issubset(view.line_confirmed_marks):
                    supported = False
        if supported:
            complete.append(page.page)
    return sorted(complete)


def _argv(
    settings: Settings,
    *,
    source: Path,
    params: Path,
    out_dir: Path | None = None,
    pages: list[int] | None,
    scale_files: dict[int, Path] | None = None,
    hints_file: Path | None = None,
    render_overlay_dir: Path | None = None,
    profile_file: Path | None = None,
    calibrate_dir: Path | None = None,
    stage_mode: MonolithStageMode = "full",
    supports_axes_only: bool = False,
    regions_file: Path | None = None,
) -> list[str]:
    if regions_file is not None and (
        stage_mode != "axes_only"
        or not supports_axes_only
        or not pages
        or scale_files
        or hints_file
        or render_overlay_dir
        or calibrate_dir
        or profile_file
    ):
        raise CadError(ErrorCode.CAD_PARAMS_INVALID, "Несовместимый режим --plan-regions")
    python, runner = settings.cad_engine_python.strip(), cad_monolith.runner_path(settings)
    if not python or runner is None or not (Path(python).is_file() and runner.is_file()):
        raise CadError(
            ErrorCode.CAD_ENGINE_UNAVAILABLE, "расчёт контуров КР на сервере не настроен"
        )
    if calibrate_dir is not None:
        return [
            python,
            "-I",
            str(runner),
            "--pdf",
            str(source),
            *(["--pages", *(str(index) for index in pages)] if pages else []),
            "--params",
            str(params),
            "--calibrate",
            str(calibrate_dir),
        ]
    if out_dir is None:
        raise CadError(ErrorCode.CAD_PARAMS_INVALID, "не указана папка результата расчёта")
    # Для штатного генератора обвязка дополняет только пустые сетки в режиме --plan-regions.
    # Путь стороннего исполнителя и все остальные режимы остаются без изменений.
    command = [str(runner)]
    if (
        regions_file is not None
        and runner.name == cad_monolith.RUNNER_NAME
        and (runner.parent / "cad_monolith" / "cli.py").is_file()
    ):
        script = _VIEW_MASKS_SCRIPT.with_name("monolith_indexed_axes.py")
        command = [str(script), str(runner.parent)]
    scale_args: list[str] = []
    for page_num, scale_path in sorted((scale_files or {}).items()):
        scale_args.extend(("--scale", f"{page_num}={scale_path}"))
    return [
        python,
        "-I",
        *command,
        "--pdf",
        str(source),
        *(["--pages", *(str(index) for index in pages)] if pages else []),
        *scale_args,
        *(["--axes-only"] if stage_mode == "axes_only" and supports_axes_only else []),
        *(["--plan-regions", str(regions_file)] if regions_file is not None else []),
        "--params",
        str(params),
        *(["--profile", str(profile_file)] if profile_file is not None else []),
        "--out",
        str(out_dir),
        *(["--hints", str(hints_file)] if hints_file is not None else []),
        *(["--render-overlay", str(render_overlay_dir)] if render_overlay_dir is not None else []),
    ]


def _has_nul(value: object) -> bool:
    """Символ `\\u0000` в любой строке (в том числе в ключах) — PostgreSQL его не принимает."""
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, list):
        return any(_has_nul(item) for item in value)
    if isinstance(value, dict):
        return any(_has_nul(key) or _has_nul(item) for key, item in value.items())
    return False


def _compact_pages(path: Path, raw: dict[str, Any]) -> None:
    """Переписать файл масок без отступов; данные те же. Не уместился и так - отказ."""
    try:
        data = json.dumps(raw, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except ValueError as error:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "monolith_pages.json вне контракта") from error
    if len(data) > cad_service.MAX_JSON_ARTIFACT_BYTES:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, _PAGES_TOO_LARGE)
    path.write_bytes(data)


def _verified_output(
    out_dir: Path,
    pages: list[int] | None,
    generator_version: object,
    *,
    expected_input: tuple[str, str] | None = None,
) -> tuple[list[dict[str, Any]], MonolithPagesFile]:
    """Проверка `<out_dir>/monolith_pages.json`: путь, размер, схема, версия, страницы."""
    path = out_dir / cad_monolith.MONOLITH_PAGES_JSON
    if path.is_symlink() or not path.is_file():
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "CLI не создал monolith_pages.json")
    if not path.resolve().is_relative_to(out_dir.resolve()):
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "расчёт вернул лишний файл")
    if path.stat().st_size > _RAW_PAGES_MAX_BYTES:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, _PAGES_TOO_LARGE)
    raw = _read_json_file(path)
    if path.stat().st_size > cad_service.MAX_JSON_ARTIFACT_BYTES:
        _compact_pages(path, raw)
    if raw.get("schema") != MONOLITH_PAGES_SCHEMA or _has_nul(raw):
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "monolith_pages.json вне контракта")
    if expected_input is not None:
        source, params = raw.get("source"), raw.get("params")
        if (
            not isinstance(source, dict)
            or not isinstance(params, dict)
            or (source.get("pdf_sha256"), params.get("sha256")) != expected_input
        ):
            raise CadError(
                ErrorCode.CAD_ENGINE_FAILED, "Другой PDF или параметры локальных контуров"
            )
    try:
        document = MonolithPagesFile.model_validate(raw)
    except ValidationError as error:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "monolith_pages.json вне контракта") from error
    if document.generator_version != generator_version:
        raise CadError(
            ErrorCode.CAD_ENGINE_FAILED, "monolith_pages.json получен другой версией расчёта"
        )
    seen_pages: set[int] = set()
    for item in document.pages:
        if item.page in seen_pages:
            raise CadError(
                ErrorCode.CAD_ENGINE_FAILED,
                "monolith_pages.json содержит повторяющиеся страницы",
            )
        seen_pages.add(item.page)
    if pages is not None and any(item.page not in pages for item in document.pages):
        raise CadError(
            ErrorCode.CAD_ENGINE_FAILED, "monolith_pages.json содержит страницы вне задания"
        )
    return [{"name": path.name, "sha256": _sha256(path), "size": path.stat().st_size}], document


def _check_view_scales(page: MonolithPageFile, local: MonolithPageFile | None) -> None:
    scales = page.diagnostics.view_scales
    views = page.diagnostics.region_candidates
    directed = page.diagnostics.directed_roi
    checks = page.diagnostics.axis_checks
    if checks:
        if (
            not local
            or views
            or scales
            or directed is not None
            or page.diagnostics.view_fallback not in {"unassigned_grid", "missing_axis_line"}
            or len(checks) != len(local.diagnostics.region_candidates)
        ):
            raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Отдельная проверка не совпадает с видами")
        for before, after in zip(local.diagnostics.region_candidates, checks, strict=True):
            if before == after:
                continue
            axes = before.axes
            if (
                not axes
                or before.marker_warnings
                or before.building_axes
                or before.line_confirmed_marks
                or not set(after.line_confirmed_marks) <= axes.x_pt.keys() | axes.y_pt.keys()
                or after.model_copy(update={"line_confirmed_marks": []}) != before
            ):
                raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Изменились оси исходного вида")
    if not scales and not views and directed is None:
        return
    keys = {f"{v.roi}.{key}" for v in views for key in v.building_axes}
    keys.update(str(v.roi) for v in views if v.axes and not v.building_axes)
    if directed is not None:
        # Наклонные цепочки дают только локальный масштаб. Не разрешать
        # подмену штатной сетки или перенос коэффициента на соседний план.
        if (
            keys
            or page.axes is not None
            or directed not in {v.roi for v in views}
            or any(s.source != "dimension_chains" for s in scales.values())
            or not page.elements
            or any(e.details.get("roi") != directed for e in page.elements)
        ):
            raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Неверная привязка размерных цепочек")
        keys.add(str(directed))
    # Вид с отказом остаётся без масштаба и без масок, кроме пометки на проверку.
    # Ключ сетки корпуса — «вид.корпус».
    skipped = {k for k in keys - scales.keys() if k.split(".")[0] in page.diagnostics.view_skipped}
    if any(
        e.element_class != "review" and str(e.details.get("roi")) in page.diagnostics.view_skipped
        for e in page.elements
    ):
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "У пропущенного вида есть контуры")
    single = len(views) == len(keys) == 1
    keys -= skipped
    if (
        not local
        or local.diagnostics.region_candidates != views
        or not keys
        or scales.keys() != keys
        or page.diagnostics.view_fallback
        or any(
            not s.confirmed
            or s.source not in _ACCEPTED_SCALE_SOURCES
            or s.engine_status != _ACCEPTED_SCALE_STATUS
            or s.mm_per_pt is None
            or s.mm_per_pt <= 0
            for s in scales.values()
        )
    ):
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Масштабы не соответствуют сеткам видов")
    if page.scale != (next(iter(scales.values())) if single else None):
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Неверный общий масштаб листа КР")


def _line_pages(
    document: MonolithPagesFile, contexts: Mapping[int, SheetRegionContext]
) -> dict[int, MonolithPageFile]:
    """Резерв только без контекста ROI. Маски и масштаб уже выданы общим проходом."""
    return {
        p.page: p
        for p in document.pages
        if p.status == "ok"
        and p.sheet.kind == "combined"
        and p.sheet.mode == "vector_hatch"
        and p.elements
        and p.axes
        and p.scale
        and p.scale.confirmed
        and p.scale.source == "axis_grid"
        and p.scale.engine_status == _ACCEPTED_SCALE_STATUS
        and not p.diagnostics.line_warning
        and not p.diagnostics.view_fallback
        and not p.diagnostics.region_candidates
        and not p.diagnostics.view_scales
        and not p.diagnostics.plan_evidence
        and p.diagnostics.directed_roi is None
        and not (
            (ctx := contexts.get(p.page)) and (ctx.plan_regions_norm or ctx.exclude_regions_norm)
        )
    }


def _check_line_view(page: MonolithPageFile, original: MonolithPageFile) -> None:
    """Новый вид может уточнить заголовок и Z, но не контуры, оси и масштаб."""
    diag = page.diagnostics
    axes = original.axes
    if (
        not axes
        or page.page != original.page
        or page.status != original.status
        or page.sheet.mode != original.sheet.mode
        or page.sheet.kind != original.sheet.kind
        or page.sheet.title_elevations != original.sheet.title_elevations
        or diag.vertical_classes != original.diagnostics.vertical_classes
        or page.axes != axes
        or page.scale != original.scale
        or page.totals != original.totals
        or diag.window_pt != original.diagnostics.window_pt
        or diag.axis_checks
        or diag.directed_roi is not None
        or diag.rotation != original.diagnostics.rotation
        or diag.page_size_pt != original.diagnostics.page_size_pt
        or len(page.elements) != len(original.elements)
        or any(
            a.model_copy(update={"details": b.details}) != b
            or a.details != (b.details | {"roi": 1} if diag.region_candidates else b.details)
            for a, b in zip(page.elements, original.elements, strict=True)
        )
    ):
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Изменился исходный линейный план")
    if not (
        diag.region_candidates
        or diag.view_scales
        or diag.plan_evidence
        or diag.opening_reviews
        or diag.stair_pairs
    ):
        return
    if len(diag.region_candidates) != 1:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Неоднозначный линейный вид")
    region = diag.region_candidates[0]
    grid = next(iter(region.building_axes), "")
    x, y, right, bottom = region.bounds_norm
    if (
        region.roi != 1
        or not (0 <= x < right <= 1 and 0 <= y < bottom <= 1)
        or not re.fullmatch(r"\d{1,3}", grid)
        or not all(re.fullmatch(rf"{grid}[/.]\d+", name) for name in axes.x_pt)
        or not all(re.fullmatch(rf"{grid}[/.][А-ЯA-Z]", name) for name in axes.y_pt)
        or region.axes != axes
        or list(region.building_axes.values()) != [axes]
        or region.marker_warnings
        or set(region.line_confirmed_marks) != axes.x_pt.keys() | axes.y_pt.keys()
        or any(e.details.get("roi") != 1 for e in page.elements)
    ):
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Сетка не совпадает с линейным планом")
    if diag.view_scales != {f"1.{grid}": original.scale} or diag.view_fallback:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Масштаб не совпадает с линейным планом")
    if diag.stair_pairs:
        zones = [m for m in diag.opening_reviews if m.kind == "stairs"]
        if len(diag.stair_pairs) > len(zones):
            raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Нет парных маршей на плане")
        for pair in diag.stair_pairs:
            for across in (*pair.lower_span_pt, *pair.upper_span_pt):
                for along in (pair.lower_pt[0], pair.upper_pt[-1], pair.back_pt):
                    u, v = normalize_point_from_mediabox(
                        *pair.point(along, across), diag.page_size_pt, diag.rotation
                    )
                    if not (x <= u <= right and y <= v <= bottom):
                        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Лестница за рамкой плана")
            matches = [
                zone
                for zone in zones
                if min(p[1 - pair.axis] for p in zone.ring_pt)
                == min(pair.lower_span_pt[0], pair.upper_span_pt[0])
                and max(p[1 - pair.axis] for p in zone.ring_pt)
                == max(pair.lower_span_pt[1], pair.upper_span_pt[1])
                and min(p[pair.axis] for p in zone.ring_pt)
                < pair.upper_pt[len(pair.upper_pt) // 2]
                < max(p[pair.axis] for p in zone.ring_pt)
            ]
            if len(matches) != 1 or matches[0].stair_hold:
                raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Неоднозначная зона лестницы")
            zones.remove(matches[0])
    if diag.opening_reviews:
        slabs = [e for e in page.elements if e.element_class == "slab"]
        if (
            len(slabs) != 1
            or len(slabs[0].polygons_pt) != 1
            or diag.opening_review_failed
            or len({tuple(m.ring_pt) for m in diag.opening_reviews}) != len(diag.opening_reviews)
        ):
            raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Неоднозначный источник проёмов")
        holes = slabs[0].polygons_pt[0][1:]
        for mark in diag.opening_reviews:
            if mark.kind == "stairs":
                if not any(e.element_class == "stairs" for e in page.elements):
                    raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Нет лестничного марша")
            elif mark.witnesses > len(holes):
                raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Нет опорных знаков проёмов")
            for a, b in mark.ring_pt:
                u, v = normalize_point_from_mediabox(a, b, diag.page_size_pt, diag.rotation)
                if not (x <= u <= right and y <= v <= bottom):
                    raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Знак проёма за рамкой плана")


async def _protected_masks_input(
    session: AsyncSession,
    storage: ObjectStorage,
    job: Job,
    revision: DocumentRevision,
    pages: set[int],
    path: Path,
) -> None:
    """Лишь подтверждённая предыдущая публикация этой ревизии, не файл из запроса."""
    previous = await cad_monolith.published_masks(session, job)
    if not previous or str(previous.id) != job.payload.get("previous_job_id"):
        raise CadError(ErrorCode.CAD_RESULT_NOT_READY, "Нет защищённой публикации")
    result = cad_service.current_result(previous)
    digest = result.get("monolith_pages_sha256")
    try:
        if (
            not isinstance(digest, str)
            or result.get("input_sha256") != revision.source_sha256
            or not pages.issubset(result.get("model_pages", []))
        ):
            raise ValueError("Нет прежних масок")
        raw = await cad_mask_site.auto_artifact(storage, previous, revision.id, digest)
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Изменились прежние маски")
    except (ValueError, ObjectNotFoundError, DomainError) as error:
        raise CadError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте исходные контуры КР") from error
    await asyncio.to_thread(path.write_bytes, raw)


def _page_list(pages: list[int]) -> str:
    named = ", ".join(map(str, pages[:10]))
    return named if len(pages) <= 10 else f"{named} и ещё {len(pages) - 10}"


async def _pages_with_volume(
    session: AsyncSession, storage: ObjectStorage, job: Job, revision: DocumentRevision
) -> set[int]:
    """Листы прежнего авторазбора с контурами и сведениями для счёта; у снимка их нет."""
    previous = await cad_monolith.published_masks(session, job)
    if previous is None or previous.payload.get("stage_mode") != "auto_masks":
        return set()
    digest = cad_service.current_result(previous).get("monolith_pages_sha256")
    try:
        raw = await cad_mask_site.auto_artifact(storage, previous, revision.id, str(digest))
    except ObjectNotFoundError:
        return set()
    except (ValueError, DomainError) as error:
        raise CadError(ErrorCode.CAD_RESULT_NOT_READY, "Прежние контуры КР не прочитаны") from error

    def read() -> set[int]:
        return {
            page["page"]
            for page in json.loads(raw)["pages"]
            if any(el.get("polygons_pt") for el in page.get("elements", []))
            and (page.get("diagnostics", {}).get("plan_views") or {}).get("views")
        }

    return await asyncio.to_thread(read)


def _mask_part(document: MonolithPagesFile) -> list[dict[str, object]]:
    """Маски листов без пометки о крае плиты: шаг отметок не вправе их менять."""
    rows: list[dict[str, object]] = []
    for page in document.pages:
        row = page.model_dump(include={"page", "status", "axes", "scale", "totals"})
        row["elements"] = [
            {
                **el.model_dump(exclude={"details"}),
                "details": {k: v for k, v in el.details.items() if k != "edge_support"},
            }
            for el in page.elements
        ]
        rows.append(row)
    return rows


def _same_masks(before: MonolithPagesFile, after: MonolithPagesFile) -> bool:
    return _mask_part(before) == _mask_part(after)


def _sync_auto_masks(out_dir: Path, document: MonolithPagesFile) -> dict[str, object]:
    """Записать отфильтрованные маски и привязки, сохранив исходные доказательства CLI."""
    path = out_dir / cad_monolith.MONOLITH_PAGES_JSON
    raw = _read_json_file(path)
    for row, page in zip(raw["pages"], document.pages, strict=True):
        elements = {el["id"]: el for el in row.get("elements", [])}
        if len(elements) != len(row.get("elements", [])):
            raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Контур КР записан дважды")
        if len(page.elements) != len(elements):
            row["totals"] = {key: t.model_dump() for key, t in page.totals.items()}
        row["elements"] = [{**elements[e.id], "details": e.details} for e in page.elements]
        if page.diagnostics.page_size_pt:
            row.setdefault("diagnostics", {}).update(
                page_size_pt=page.diagnostics.page_size_pt, rotation=page.diagnostics.rotation
            )
        if (plan := page.diagnostics.plan_views) and plan.failed:
            # Та же запись, что у самого шага: отказ виден в объёмах листа.
            row.setdefault("diagnostics", {})["plan_views"] = {"views": [], "failed": plan.failed}
    try:
        data = json.dumps(raw, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except ValueError as exc:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Неверные данные проверки контуров КР") from exc
    if len(data) > cad_service.MAX_JSON_ARTIFACT_BYTES:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Файл контуров КР слишком большой")
    path.write_bytes(data)
    return {"name": path.name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _automatic_calibration(job: Job, settings: Settings) -> bool:
    """Не отправляем принятые, повторные или вручную выбранные тома."""
    from app.services.ai_loop import automatic_profile

    return (
        job.payload.get("stage_mode") == "auto_masks"
        and jobs_service.is_auto_start(job)
        and not job.payload.get("previous_job_id")
        and job.attempt == 1
        and settings.pipeline_auto_kr_all
        and settings.pipeline_auto_scope == "all"
        and settings.pipeline_auto_since is not None
        and bool(settings.cad_review_ssh_config.strip())
        and automatic_profile(job.project_id, settings) is not None
    )


async def execute_cad_monolith(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    revision_id = job.payload.get("revision_id")
    revision = (
        await session.get(DocumentRevision, uuid.UUID(revision_id))
        if isinstance(revision_id, str)
        else None
    )
    if revision is None or job.workspace_id is None or job.project_id is None:
        return await _fail(
            session, job, CadError(ErrorCode.CAD_PARAMS_INVALID, "файл задания не найден")
        )
    workspace_id, project_id = job.workspace_id, job.project_id
    if jobs_service.is_auto_start(job) and (
        job.payload.get("stage_mode") != "auto_masks"
        or await pipeline_auto.volume_project(session, job, revision, settings) is None
    ):
        return await jobs_service.cancel(session, job=job)

    owner, attempt = job.worker_id, job.attempt
    started = checkpoint = perf_counter()
    timings: dict[str, float] = {}

    def finish_phase(name: str) -> None:
        nonlocal checkpoint
        current = perf_counter()
        timings[name] = round((current - checkpoint) * 1000, 2)
        checkpoint = current

    await jobs_service.start(session, job=job, stage=JobType.CAD_MONOLITH.value)
    if job.started_at and attempt == 1 and job.started_at >= job.created_at:
        queued = job.started_at - job.created_at
        timings["queue_estimate"] = round(queued.total_seconds() * 1000, 2)
    job.payload = cad_progress.begin_attempt(job.payload, attempt, cad_progress.now())
    await session.commit()

    attempt_dir: Path | None = None
    artifacts: list[dict[str, Any]] = []
    try:
        pages = _requested_pages(job)
        hints = _requested_hints(job)
        stage_mode = _requested_stage_mode(job)
        run_ai_review = bool(job.payload.get("run_ai_review", False)) or stage_mode == "ai_review"
        max_iterations = _requested_max_iterations(job)
        if run_ai_review and (pages is None or len(pages) != 1):
            raise CadError(
                ErrorCode.CAD_PARAMS_INVALID, "ИИ-доработка запускается строго по одному листу"
            )

        region_contexts = await load_revision_region_contexts(
            session, revision_id=revision.id, pages=pages
        )
        effective_pages = _effective_pages(pages, stage_mode, region_contexts)

        work_root = Path(settings.cad_work_root or Path(tempfile.gettempdir()) / "quantor-cad")
        await asyncio.to_thread(work_root.mkdir, parents=True, exist_ok=True, mode=0o700)
        attempt_dir = Path(tempfile.mkdtemp(prefix=f"{job.id}-attempt-{attempt}-", dir=work_root))
        for sub in ("in", "out"):
            (attempt_dir / sub).mkdir(parents=True, mode=0o700)
        job.payload = cad_progress.phase_event(
            job.payload,
            attempt,
            "download",
            "Исходный PDF: чтение из хранилища и проверка",
            cad_progress.now(),
        )
        await session.commit()
        pdf = attempt_dir / "in" / "source.pdf"
        finish_phase("prepare")
        await _download(storage, revision, pdf)
        finish_phase("download")

        try:
            params = cad_monolith.load_params(settings)
            pin = (
                cad_pins.load_generator_pin(settings, "cad_monolith")
                if stage_mode in ("axes_only", "auto_masks")
                else None
            )
            supports_axes_only = pin is not None and pin.supports_axes_only
        except DomainError as error:
            raise CadError(ErrorCode.CAD_ENGINE_UNAVAILABLE, error.detail) from error
        try:
            raw_params = params.path.read_bytes()
            params_valid = cad_service.params_sha256(json.loads(raw_params)) == params.sha256
        except OSError as error:
            raise CadError(
                ErrorCode.CAD_ENGINE_UNAVAILABLE, "параметры расчёта контуров КР не читаются"
            ) from error
        except ValueError as error:
            raise CadError(
                ErrorCode.CAD_PARAMS_INVALID, "параметры расчёта контуров КР не разобраны"
            ) from error
        if (
            not params_valid
            or params.sha256 != job.payload.get("params_sha256")
            or params.generator_version != job.payload.get("generator_version")
        ):
            raise CadError(
                ErrorCode.CAD_PARAMS_INVALID, "правила расчёта обновились: запустите расчёт заново"
            )
        params_file = attempt_dir / "in" / "params.json"
        params_file.write_bytes(raw_params)
        finish_phase("verify_params")

        if stage_mode == "auto_masks" and effective_pages is None:
            # Без Region сначала получить номера планов из PDF. Иначе масштаб разреза
            # может попасть в --scale, хотя сам разрез генератор не отберёт.
            if not supports_axes_only:
                raise CadError(ErrorCode.CAD_ENGINE_UNAVAILABLE, "Требуется поиск осей КР")
            scan_dir = attempt_dir / "scan"
            scan_dir.mkdir(mode=0o700)
            selector = _axis_scale_script_path()
            root = cad_pins.generators_root(settings)
            selection = scan_dir / "selection.json"
            fast_scan = bool(
                selector and root and (root / "cad_monolith/cad_monolith/pipeline.py").is_file()
            )
            if fast_scan:
                scan_argv = [
                    settings.cad_engine_python.strip(),
                    "-I",
                    str(selector),
                    "--pdf",
                    str(pdf),
                    "--params",
                    str(params_file),
                    "--generators-root",
                    str(root),
                    "--select-plans",
                    str(selection),
                ]
            else:
                scan_argv = _argv(
                    settings,
                    source=pdf,
                    params=params_file,
                    out_dir=scan_dir,
                    pages=None,
                    stage_mode="axes_only",
                    supports_axes_only=True,
                )
            outcome = await _run_while_owned(
                session,
                job,
                owner,
                attempt,
                scan_argv,
                limit_seconds=float(settings.cad_total_timeout_seconds),
                poll_interval=settings.worker_heartbeat_interval_seconds,
                memory_limit_mb=settings.cad_max_memory_mb,
            )
            if outcome is None:
                return job
            code, output = outcome
            if code != 0:
                raise _generator_failure(code, output)
            if fast_scan:
                effective_pages = _selected_plans(
                    selection, revision.source_sha256, params.sha256, params.generator_version
                )
            else:
                _, scan = _verified_output(scan_dir, None, job.payload.get("generator_version"))
                effective_pages = sorted(p.page for p in scan.pages)
            finish_phase("scan_axes")
            if not effective_pages:
                raise CadError(ErrorCode.CAD_ENGINE_FAILED, "В PDF не найдены планы конструкций КР")

        scale_files = await _download_page_scales(
            session,
            storage,
            workspace_id=workspace_id,
            project_id=project_id,
            revision_id=revision.id,
            pages=effective_pages,
            target_dir=attempt_dir / "in" / "scales",
        )
        if scale_files:
            log.info(
                "cad_monolith_scales_attached",
                job_id=str(job.id),
                scale_pages=sorted(scale_files),
            )
        axis_added = await _compute_missing_axis_scales(
            session,
            job,
            owner=owner,
            attempt=attempt,
            settings=settings,
            pdf=pdf,
            params_file=params_file,
            pages=effective_pages,
            scale_files=scale_files,
            target_dir=attempt_dir / "in" / "axis_scales",
        )
        if axis_added is None:
            log.warning("cad_lease_lost", job_id=str(job.id))
            return job
        if axis_added:
            log.info(
                "cad_monolith_axis_scales_computed",
                job_id=str(job.id),
                scale_pages=axis_added,
            )
        finish_phase("scale")

        out_dir = attempt_dir / "out"
        hints_path = attempt_dir / "in" / "hints.json"
        in_profile_path = attempt_dir / "in" / _VOLUME_PROFILE_ARTIFACT
        extra_qa_notes: dict[int, list[str]] | None = None
        force_needs_review: set[int] | None = None
        profile_meta: dict[str, Any] | None = None
        ai_reviewed_pages: list[int] = []
        calibration_status: str | None = None
        files: list[dict[str, Any]] = []
        document: MonolithPagesFile | None = None
        axes_execution: str | None = None
        region_pages: dict[int, list[list[float]]] = {}
        supported_pages: list[int] = []
        multi_grid_pages: list[int] = []
        model_pages: list[int] = []
        roi_document: MonolithPagesFile | None = None

        if stage_mode in ("calibrate_profile", "auto_masks"):
            cal_dir = attempt_dir / "calibrate"
            cal_dir.mkdir(parents=True, mode=0o700)
            sample_pages = effective_pages[:3] if effective_pages else None
            job.payload = cad_progress.phase_event(
                job.payload,
                attempt,
                "calibrate_probe",
                "Векторный зонд опорных листов для калибровки шаблона тома КР",
                cad_progress.now(),
            )
            await session.commit()
            outcome = await _run_while_owned(
                session,
                job,
                owner,
                attempt,
                _argv(
                    settings,
                    source=pdf,
                    params=params_file,
                    pages=sample_pages,
                    calibrate_dir=cal_dir,
                ),
                limit_seconds=float(settings.cad_total_timeout_seconds),
                poll_interval=settings.worker_heartbeat_interval_seconds,
                memory_limit_mb=settings.cad_max_memory_mb,
            )
            if outcome is None:
                log.warning("cad_lease_lost", job_id=str(job.id))
                return job
            code, output = outcome
            if code != 0:
                raise _generator_failure(code, output)
            if not await _still_owned(session, job, owner, attempt):
                log.warning("cad_lease_lost", job_id=str(job.id))
                return job

            probe_path = cal_dir / "volume_probe.json"
            draft_path = cal_dir / "volume_profile.draft.json"
            prompt_path = cal_dir / "ai_calibrate_prompt.txt"
            if (
                probe_path.is_symlink()
                or not probe_path.is_file()
                or draft_path.is_symlink()
                or not draft_path.is_file()
            ):
                raise CadError(
                    ErrorCode.CAD_ENGINE_FAILED,
                    "калибровка не создала volume_probe.json и volume_profile.draft.json",
                )
            probe_data = _read_json_file(probe_path)
            draft_raw = _read_json_file(draft_path)
            fallback_name = Path(revision.source_filename).stem or "volume_profile"
            try:
                draft_profile = monolith_ai_calibrate.validate_volume_profile_candidate(
                    draft_raw, fallback_name=fallback_name
                )
            except ValueError as error:
                raise CadError(
                    ErrorCode.CAD_ENGINE_FAILED,
                    f"черновик профиля тома вне контракта: {error}",
                ) from error

            raw_probe_samples = probe_data.get("sample_pages")
            probe_sample_pages = (
                [int(p) for p in raw_probe_samples if type(p) is int and p >= 1]
                if isinstance(raw_probe_samples, list)
                else list(sample_pages or [])
            )
            preview_paths = sorted(cal_dir.glob("preview_p*.png"))[:3]
            cal_region_context: dict[str, object] = {
                "pages": {
                    str(p): {
                        "plan_regions_norm": ctx.plan_regions_norm,
                        "exclude_regions_norm": ctx.exclude_regions_norm,
                        "legend_notes": ctx.legend_notes,
                    }
                    for p, ctx in sorted(region_contexts.items())
                    if not probe_sample_pages or p in probe_sample_pages
                }
            }

            ai_profile = None
            automatic = _automatic_calibration(job, settings)
            if stage_mode == "calibrate_profile" or automatic:
                job.payload = cad_progress.phase_event(
                    job.payload,
                    attempt,
                    "calibrate_ai",
                    "ИИ-калибровка шаблона тома КР (volume_profile.v1)",
                    cad_progress.now(),
                )
                await session.commit()
                calibration = monolith_ai_calibrate.run_monolith_ai_calibrate(
                    probe_path,
                    draft_path,
                    prompt_path,
                    preview_paths,
                    cal_region_context,
                    project_id=project_id,
                    settings=settings,
                )
                if automatic:
                    # Один вызов на том. Доступны только подсказки оформления:
                    # границы плана, выражения, размеры и масштаб выбирает движок.
                    calibration_status = "fallback"
                    try:
                        candidate = await asyncio.wait_for(
                            calibration,
                            timeout=min(30.0, settings.worker_lease_seconds / 2),
                        )
                        if candidate is not None:
                            ai_profile = monolith_ai_calibrate.automatic_hints(
                                draft_profile, candidate
                            )
                            calibration_status = "applied" if ai_profile else "unchanged"
                    except Exception as exc:
                        log.warning("cad_auto_calibration_skipped", kind=type(exc).__name__)
                else:
                    ai_profile = await calibration
            if not await _still_owned(session, job, owner, attempt):
                log.warning("cad_lease_lost", job_id=str(job.id))
                return job

            final_profile = ai_profile if ai_profile is not None else draft_profile
            profile_bytes = (json.dumps(final_profile, ensure_ascii=False, indent=2) + "\n").encode(
                "utf-8"
            )
            profile_out_path = out_dir / _VOLUME_PROFILE_ARTIFACT
            profile_out_path.write_bytes(profile_bytes)
            in_profile_path.write_bytes(profile_bytes)
            profile_sha256 = _sha256(profile_out_path)
            finish_phase("calibrate")

            job.payload = cad_progress.phase_event(
                job.payload,
                attempt,
                "worker",
                "Распознавание монолита по профилю тома КР",
                cad_progress.now(),
            )
            await session.commit()
            outcome = await _run_while_owned(
                session,
                job,
                owner,
                attempt,
                _argv(
                    settings,
                    source=pdf,
                    params=params_file,
                    out_dir=out_dir,
                    pages=effective_pages,
                    scale_files=scale_files,
                    profile_file=in_profile_path,
                ),
                limit_seconds=float(settings.cad_total_timeout_seconds),
                poll_interval=settings.worker_heartbeat_interval_seconds,
                memory_limit_mb=settings.cad_max_memory_mb,
            )
            if outcome is None:
                log.warning("cad_lease_lost", job_id=str(job.id))
                return job
            code, output = outcome
            if code != 0:
                raise _generator_failure(code, output)
            files, document = _verified_output(
                out_dir, effective_pages, job.payload.get("generator_version")
            )
            if not await _still_owned(session, job, owner, attempt):
                log.warning("cad_lease_lost", job_id=str(job.id))
                return job

            files.append(
                {
                    "name": _VOLUME_PROFILE_ARTIFACT,
                    "sha256": profile_sha256,
                    "size": profile_out_path.stat().st_size,
                }
            )
            if stage_mode != "auto_masks":
                document, extra_qa_notes = _apply_region_filters(
                    document, region_contexts, extra_qa_notes
                )
            overrides_obj = final_profile.get("overrides")
            overridden_keys = (
                sorted(str(k) for k in overrides_obj) if isinstance(overrides_obj, dict) else []
            )
            profile_meta = {
                "name": str(final_profile["name"]),
                "source": str(final_profile["source"]),
                "sha256": profile_sha256,
                "sample_pages": probe_sample_pages,
                "overridden_keys": overridden_keys,
                "artifact_name": _VOLUME_PROFILE_ARTIFACT,
            }
        elif run_ai_review and pages is not None and len(pages) == 1:
            target_page = pages[0]
            profile_entry = await _download_latest_profile(
                session,
                storage,
                workspace_id=workspace_id,
                project_id=project_id,
                revision_id=revision.id,
                target_path=in_profile_path,
            )
            active_profile_file = profile_entry[0] if profile_entry is not None else None
            current_hints = hints if hints is not None else CadMonolithSheetHints()
            overlays_dir = attempt_dir / "overlays"
            overlays_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            page_notes: list[str] = []
            needs_review_pages: set[int] = set()
            ai_review_ran = False

            for iteration in range(1, max_iterations + 1):
                if iteration > 1:
                    _clear_dir(out_dir)
                    _clear_dir(overlays_dir)
                job.payload = cad_progress.phase_event(
                    job.payload,
                    attempt,
                    f"ai_loop_iter_{iteration}",
                    f"ИИ-доработка листа: круг {iteration}/{max_iterations}",
                    cad_progress.now(),
                )
                await session.commit()
                active_hints_file = (
                    _write_hints_file(hints_path, current_hints)
                    if _hints_non_empty(current_hints)
                    else None
                )
                outcome = await _run_while_owned(
                    session,
                    job,
                    owner,
                    attempt,
                    _argv(
                        settings,
                        source=pdf,
                        params=params_file,
                        out_dir=out_dir,
                        pages=pages,
                        scale_files=scale_files,
                        hints_file=active_hints_file,
                        render_overlay_dir=overlays_dir,
                        profile_file=active_profile_file,
                    ),
                    limit_seconds=float(settings.cad_total_timeout_seconds),
                    poll_interval=settings.worker_heartbeat_interval_seconds,
                    memory_limit_mb=settings.cad_max_memory_mb,
                )
                if outcome is None:
                    log.warning("cad_lease_lost", job_id=str(job.id))
                    return job
                code, output = outcome
                if code != 0:
                    raise _generator_failure(code, output)
                files, document = _verified_output(
                    out_dir, pages, job.payload.get("generator_version")
                )
                if not await _still_owned(session, job, owner, attempt):
                    log.warning("cad_lease_lost", job_id=str(job.id))
                    return job

                clean_png = overlays_dir / f"p{target_page:04d}_clean.png"
                overlay_png = overlays_dir / f"p{target_page:04d}_overlay.png"
                page_item = next((p for p in document.pages if p.page == target_page), None)
                if page_item is None or not clean_png.is_file() or not overlay_png.is_file():
                    page_notes.append(
                        "ИИ-проверка пропущена: генератор не создал изображения наложения листа"
                    )
                    break

                report = await monolith_ai_review.run_monolith_ai_review(
                    clean_png,
                    overlay_png,
                    _sheet_summary(
                        page_item,
                        current_hints,
                        region_ctx=region_contexts.get(page_item.page),
                    ),
                    project_id=project_id,
                    iteration=iteration,
                    max_iterations=max_iterations,
                    settings=settings,
                )
                if not await _still_owned(session, job, owner, attempt):
                    log.warning("cad_lease_lost", job_id=str(job.id))
                    return job
                if report is None:
                    page_notes.append("ИИ-проверка не настроена в окружении")
                    break

                ai_review_ran = True
                clean_summary = _sanitize_note(report.summary)
                if report.verdict == "clean":
                    page_notes.append(f"ИИ-петля ({iteration} кр.): clean — {clean_summary}")
                    break

                try:
                    updated_hints, added_count = monolith_ai_review.merge_findings_into_hints(
                        current_hints,
                        report.findings,
                        page_size_pt=page_item.diagnostics.page_size_pt,
                        rotation=page_item.diagnostics.rotation,
                    )
                except ValueError as error:
                    needs_review_pages.add(target_page)
                    page_notes.append(
                        f"ИИ-петля ({iteration} кр.): некорректная геометрия страницы "
                        f"({_sanitize_note(str(error))}) — {clean_summary}"
                    )
                    for finding in report.findings:
                        page_notes.append(f"[{finding.kind}] {_sanitize_note(finding.note)}")
                    break

                if added_count == 0 or iteration == max_iterations:
                    needs_review_pages.add(target_page)
                    reason = (
                        "нет новых рамок"
                        if added_count == 0
                        else f"достигнут лимит {max_iterations} кр."
                    )
                    page_notes.append(
                        f"ИИ-петля ({iteration} кр., {reason}): needs_correction — {clean_summary}"
                    )
                    for finding in report.findings:
                        page_notes.append(f"[{finding.kind}] {_sanitize_note(finding.note)}")
                    break

                current_hints = updated_hints
                _write_hints_file(hints_path, current_hints)

            if document is None:
                raise CadError(
                    ErrorCode.CAD_ENGINE_FAILED, "ИИ-проверка не получила результат расчёта"
                )
            if page_notes:
                extra_qa_notes = {target_page: page_notes}
            if needs_review_pages:
                force_needs_review = needs_review_pages
            document, extra_qa_notes = _apply_region_filters(
                document, region_contexts, extra_qa_notes
            )
            if ai_review_ran:
                ai_reviewed_pages = [target_page]
        else:
            profile_entry = await _download_latest_profile(
                session,
                storage,
                workspace_id=workspace_id,
                project_id=project_id,
                revision_id=revision.id,
                target_path=in_profile_path,
            )
            active_profile_file = profile_entry[0] if profile_entry is not None else None
            phase_label = (
                "Извлечение координатной сетки осей и привязка масштаба листов КР"
                if stage_mode == "axes_only"
                else "Распознавание конструкций и контуров монолита КР по PDF"
            )
            if stage_mode == "axes_only":
                axes_execution = "native" if supports_axes_only else "legacy_full"
                log.info("cad_monolith_axes_mode", job_id=str(job.id), execution=axes_execution)
            job.payload = cad_progress.phase_event(
                job.payload,
                attempt,
                "worker",
                phase_label,
                cad_progress.now(),
            )
            await session.commit()
            active_hints_file = (
                _write_hints_file(hints_path, hints)
                if stage_mode != "axes_only" and hints is not None and _hints_non_empty(hints)
                else None
            )
            outcome = await _run_while_owned(
                session,
                job,
                owner,
                attempt,
                _argv(
                    settings,
                    source=pdf,
                    params=params_file,
                    out_dir=out_dir,
                    pages=effective_pages,
                    scale_files=scale_files,
                    hints_file=active_hints_file,
                    profile_file=active_profile_file,
                    stage_mode=stage_mode,
                    supports_axes_only=supports_axes_only,
                ),
                limit_seconds=float(settings.cad_total_timeout_seconds),
                poll_interval=settings.worker_heartbeat_interval_seconds,
                memory_limit_mb=settings.cad_max_memory_mb,
            )
            if outcome is None:
                log.warning("cad_lease_lost", job_id=str(job.id))
                return job
            code, output = outcome
            if code != 0:
                raise _generator_failure(code, output)
            files, document = _verified_output(
                out_dir, effective_pages, job.payload.get("generator_version")
            )
            if not await _still_owned(session, job, owner, attempt):
                log.warning("cad_lease_lost", job_id=str(job.id))
                return job
            if stage_mode != "axes_only":
                document, extra_qa_notes = _apply_region_filters(
                    document, region_contexts, extra_qa_notes
                )
        finish_phase("generator")
        if (
            (stage_mode == "auto_masks" or (pin is not None and pin.supports_plan_regions))
            and effective_pages is not None
            and {p.page for p in document.pages} != set(effective_pages)
        ):
            raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Расчёт вернул не все листы КР")
        if pin is not None and pin.supports_plan_regions:
            region_pages = {
                p.page: region_contexts[p.page].plan_regions_norm
                for p in document.pages
                if p.page in region_contexts and region_contexts[p.page].plan_regions_norm
            }
            if region_pages:
                # Отдельный проход: в CLI масштаб листа несовместим с локальными сетками.
                roi_in = attempt_dir / "in" / "plan_regions.json"
                roi_out = attempt_dir / "regions"
                roi_out.mkdir(mode=0o700)
                roi_in.write_text(
                    json.dumps({"schema": "cad_monolith.plan_regions.v1", "pages": region_pages}),
                    encoding="utf-8",
                )
                roi_pages = sorted(region_pages)
                outcome = await _run_while_owned(
                    session,
                    job,
                    owner,
                    attempt,
                    _argv(
                        settings,
                        source=pdf,
                        params=params_file,
                        out_dir=roi_out,
                        pages=roi_pages,
                        stage_mode="axes_only",
                        supports_axes_only=True,
                        regions_file=roi_in,
                    ),
                    limit_seconds=float(settings.cad_total_timeout_seconds),
                    poll_interval=settings.worker_heartbeat_interval_seconds,
                    memory_limit_mb=settings.cad_max_memory_mb,
                )
                if outcome is None:
                    return job
                code, output = outcome
                if code != 0:
                    raise _generator_failure(code, output)
                roi_files, roi_document = _verified_output(
                    roi_out, roi_pages, job.payload.get("generator_version")
                )
                divided = _divided_regions(roi_document, region_pages)
                region_pages |= divided
                region_contexts |= {
                    n: replace(region_contexts[n], plan_regions_norm=views)
                    for n, views in divided.items()
                }
                supported_pages = _check_region_axes(roi_document, region_pages)
                multi_grid_pages = [
                    p.page
                    for p in roi_document.pages
                    if len(p.diagnostics.region_candidates) > 1
                    or any(len(v.building_axes) > 1 for v in p.diagnostics.region_candidates)
                ]
                name = "monolith_region_axes.json"
                (roi_out / cad_monolith.MONOLITH_PAGES_JSON).replace(out_dir / name)
                files.append({**roi_files[0], "name": name})
                finish_phase("region_axes")
                if not await _still_owned(session, job, owner, attempt):
                    return job

        neighbours: list[cad_monolith_neighbours.NeighbourMasks] = []
        levels_failed: str | None = None
        levels_error: CadError | None = None
        if stage_mode == "auto_masks":
            if not document.pages:
                raise CadError(ErrorCode.CAD_ENGINE_FAILED, "В PDF не найдены планы конструкций КР")
            generators = cad_pins.generators_root(settings)
            linear = _line_pages(document, region_contexts)
            if generators is not None:
                # Без областей и линейных планов шаг лишь дописывает заголовки, отметки, толщины
                # и высоты: маски остаются от общего прохода, спорные края не принимаются.
                levels_only = not (region_pages or linear)
                # Входом служат только проверенные локальные сетки этой попытки.
                # Новый файл заменяет результат целиком, не суммируется с ним.
                view_dir = attempt_dir / "view_masks"
                view_dir.mkdir(mode=0o700)
                excluded = view_dir / "excluded.json"
                excluded.write_text(
                    json.dumps({n: region_contexts[n].exclude_regions_norm for n in region_pages}),
                    encoding="utf-8",
                )
                target = view_dir / cad_monolith.MONOLITH_PAGES_JSON
                original = out_dir / cad_monolith.MONOLITH_PAGES_JSON
                legacy = set(job.payload.get("legacy_view_pages", [])) & set(region_pages)
                protected_path = view_dir / "protected.json"
                if legacy:
                    await _protected_masks_input(
                        session, storage, job, revision, legacy, protected_path
                    )
                if not levels_only:
                    neighbours = await cad_monolith_neighbours.fetch(
                        session, storage, job, revision, view_dir
                    )
                try:
                    outcome = await _run_while_owned(
                        session,
                        job,
                        owner,
                        attempt,
                        [
                            settings.cad_engine_python.strip(),
                            "-I",
                            str(_VIEW_MASKS_SCRIPT),
                            "--pdf",
                            str(pdf),
                            "--params",
                            str(params_file),
                            "--profile",
                            str(in_profile_path),
                            "--generators",
                            str(generators),
                            "--masks",
                            str(original),
                            *(
                                ["--axes", str(out_dir / "monolith_region_axes.json")]
                                if region_pages
                                else []
                            ),
                            *(
                                [
                                    "--line-pages",
                                    *map(str, sorted(linear)),
                                    "--line-scales",
                                    str(attempt_dir / "in" / "axis_scales"),
                                ]
                                if linear
                                else []
                            ),
                            "--exclusions",
                            str(excluded),
                            "--out",
                            str(target),
                            # Решение владельца: край, подтверждённый соседними листами, принят;
                            # основание и замечание supported_perimeter инженер видит в диагностике.
                            *([] if levels_only else ["--accept-supported-edges"]),
                            *(
                                arg
                                for item in neighbours
                                for arg in ("--neighbour-masks", str(item.path))
                            ),
                            *(
                                [
                                    "--protected-masks",
                                    str(protected_path),
                                    "--legacy-pages",
                                    *map(str, sorted(legacy)),
                                ]
                                if legacy
                                else []
                            ),
                        ],
                        limit_seconds=float(settings.cad_total_timeout_seconds),
                        poll_interval=settings.worker_heartbeat_interval_seconds,
                        memory_limit_mb=settings.cad_max_memory_mb,
                    )
                    if outcome is None:
                        return job
                    code, output = outcome
                    if code != 0:
                        raise _generator_failure(code, output)
                    _, updated = _verified_output(
                        view_dir,
                        effective_pages,
                        job.payload.get("generator_version"),
                        expected_input=(revision.source_sha256, params.sha256),
                    )
                    if {p.page for p in updated.pages} != {p.page for p in document.pages}:
                        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Изменился список листов КР")
                    if levels_only and not await asyncio.to_thread(_same_masks, document, updated):
                        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Шаг отметок изменил маски КР")
                except CadError as error:
                    if not levels_only:
                        raise
                    # Готовые маски не теряем: объёма нет, причина остаётся у каждого листа.
                    levels_error, levels_failed = error, error.code.value
                    log.warning(
                        "cad_monolith_levels_failed",
                        job_id=str(job.id),
                        code=levels_failed,
                        # Причина сбоя подпроцесса — в конце вывода.
                        reason=str(error)[-200:],
                    )
                    for page in document.pages:
                        page.diagnostics.plan_views = MonolithPlanViews(failed=levels_failed)
                else:
                    document = updated
                    target.replace(original)
                finish_phase("view_masks")
                if not await _still_owned(session, job, owner, attempt):
                    return job
            # Код выхода у движка нулевой и тогда, когда отдельные листы или весь том не прочитаны.
            unread = {
                p.page
                for p in document.pages
                if (plan := p.diagnostics.plan_views) is None or plan.failed
            }
            if unread and (
                lost := sorted(unread & await _pages_with_volume(session, storage, job, revision))
            ):
                # Прежняя публикация остаётся вместе с её объёмом.
                raise levels_error or CadError(
                    ErrorCode.CAD_ENGINE_FAILED,
                    "Отметки и толщины не прочитаны на листах, где раньше были: "
                    f"{_page_list(lost)}. Прежние контуры и объём сохранены",
                )
            if roi_document is not None or linear:
                # При неудаче общего поиска сетки CLI может вернуть только причину
                # отказа. Взять размер из прохода по областям того же PDF.
                by_page = {p.page: p for p in roi_document.pages} if roi_document else {}
                for item in document.pages:
                    if item.page in linear:
                        _check_line_view(item, linear[item.page])
                        continue
                    _check_view_scales(item, by_page.get(item.page))
                    if item.page in by_page and not item.diagnostics.page_size_pt:
                        local = by_page[item.page].diagnostics
                        item.diagnostics.page_size_pt = local.page_size_pt
                        item.diagnostics.rotation = local.rotation
            document, extra_qa_notes = _apply_region_filters(
                document, region_contexts, extra_qa_notes
            )
            extra_qa_notes = extra_qa_notes or {}
            force_needs_review = {p.page for p in document.pages}
            for page in document.pages:
                if (
                    page.diagnostics.opening_reviews or page.diagnostics.stair_pairs
                ) and page.page not in linear:
                    raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Нет линейной привязки проёмов")
                has_model, notes = check_plan_masks(page, region_contexts.get(page.page))
                if page.diagnostics.raster_stair_holds:
                    notes.append("Поиск лестниц на растре неполный. Сверьте марши с PDF")
                if has_model:
                    model_pages.append(page.page)
                if page.page in region_pages and page.page not in supported_pages:
                    notes.append(VIEW_AXES_NOTE)
                if notes:
                    extra_qa_notes.setdefault(page.page, []).extend(notes)
            if not model_pages:
                raise CadError(
                    ErrorCode.CAD_ENGINE_FAILED,
                    "Нет контуров для 3D. Проверьте сетки, масштаб и штриховку.",
                )
            files[0] = await asyncio.to_thread(_sync_auto_masks, out_dir, document)

        finish_phase("verify_geometry")
        job.payload = cad_progress.phase_event(
            job.payload,
            attempt,
            "publish",
            "Сохранение осей и масштаба листов"
            if stage_mode == "axes_only"
            else "Результат проверен, сохранение контуров и листов",
            cad_progress.now(),
        )
        await session.commit()
        artifacts = await _upload(storage, job, revision.id, attempt, out_dir, files)
        finish_phase("upload")
        if not await _still_owned(session, job, owner, attempt, lock=True):
            await _discard(storage, artifacts)
            log.warning("cad_lease_lost_before_publish", job_id=str(job.id))
            return job
        try:
            protected_masks = None
            auto_notes: dict[str, list[str]] = {}
            if stage_mode == "auto_masks":
                extra_qa_notes = extra_qa_notes or {}
                # Пометки движка на листах без масок: позже по ним видно, что дописал человек.
                auto_notes = {
                    str(p.page): list(extra_qa_notes.get(p.page, []))
                    for p in document.pages
                    if not any(el.polygons_pt for el in p.elements)
                }
                protected_masks = await cad_monolith.check_auto_publication(
                    session, job, revision, document, model_pages, extra_qa_notes
                )
            published_pages, polygons_sha256 = await cad_monolith.publish_pages(
                session,
                storage,
                workspace_id=workspace_id,
                project_id=project_id,
                revision_id=revision.id,
                job_id=job.id,
                attempt=attempt,
                document=document,
                extra_qa_notes=extra_qa_notes,
                force_needs_review=force_needs_review,
                axes_only=(stage_mode == "axes_only"),
                region_contexts=region_contexts,
                region_document=roi_document,
                protected_masks=protected_masks,
            )
            finish_phase("publish")
        except DomainError as error:
            await _discard(storage, artifacts)
            raise CadError(error.code, error.detail) from error
        except StorageUnavailableError as error:
            await _discard(storage, artifacts)
            raise CadError(ErrorCode.STORAGE_UNAVAILABLE, "хранилище недоступно") from error
    except StorageUnavailableError:
        if artifacts:
            await _discard(storage, artifacts)
        if not await _still_owned(session, job, owner, attempt, lock=True):
            return job
        return await _fail(
            session, job, CadError(ErrorCode.STORAGE_UNAVAILABLE, "хранилище недоступно")
        )
    except CadError as failure:
        if not await _still_owned(session, job, owner, attempt, lock=True):
            return job
        return await _fail(session, job, failure)
    finally:
        if attempt_dir is not None:
            shutil.rmtree(attempt_dir, ignore_errors=True)

    # Полный CLI в режиме совместимости может вернуть элементы, но этап осей масок не создаёт.
    elements_count = (
        0 if stage_mode == "axes_only" else sum(len(p.elements) for p in document.pages)
    )
    with_masks = (
        0
        if stage_mode == "axes_only"
        else sum(any(el.polygons_pt for el in p.elements) for p in document.pages)
    )
    axes_pages = sorted(
        page.page
        for page in document.pages
        if (page.axes is not None and page.axes.x_pt and page.axes.y_pt)
        or (stage_mode == "auto_masks" and page.page in supported_pages)
    )
    scaled_pages = sorted(
        {page.page for page in document.pages if page.scale is not None and page.scale.confirmed}
        | (set(scale_files) if stage_mode != "auto_masks" else set())
    )
    result: dict[str, Any] = {
        "result_status": cad_monolith.RESULT_READY,
        "timings_ms": {**timings, "worker_total": round((perf_counter() - started) * 1000, 2)},
        "attempt": attempt,
        "stage_mode": stage_mode,
        "generator_version": job.payload.get("generator_version"),
        "params_sha256": job.payload.get("params_sha256"),
        "input_sha256": revision.source_sha256,
        "monolith_pages_sha256": files[0]["sha256"],
        "page_indexes": effective_pages,
        "processed_pages": sorted(page.page for page in document.pages),
        "axes_pages": axes_pages,
        "scaled_pages": scaled_pages,
        "counts": {
            "pages": published_pages,
            "with_masks": with_masks,
            "elements": elements_count,
        },
        "polygons_sha256": {str(k): v for k, v in polygons_sha256.items()},
        "artifacts": artifacts,
    }
    if stage_mode == "auto_masks":
        if calibration_status is not None:
            result["ai_calibration"] = calibration_status
        result["model_pages"] = sorted(model_pages)
        result["auto_notes"] = auto_notes
        # Сосед пересчитан — его публикация уже с другим хешем: край стоит проверить заново.
        result["neighbour_masks"] = [item.source() for item in neighbours]
        if levels_failed:
            result["levels_failed"] = levels_failed
        if protected_masks and protected_masks.bindings:
            result["binding_sha256"] = protected_masks.bindings
        if protected_masks and protected_masks.openings:
            result["opening_reviews_sha256"] = protected_masks.openings
        if protected_masks and protected_masks.plan_reviews:
            result["plan_reviews_sha256"] = protected_masks.plan_reviews
        # У линейных планов нет Region и отдельного файла monolith_region_axes.
        result["line_view_pages"] = sorted(
            p.page
            for p in document.pages
            if p.page in model_pages
            and p.sheet.mode == "vector_hatch"
            and p.diagnostics.view_scales
            and not p.diagnostics.line_warning
            and (ev := p.diagnostics.plan_evidence)
            and not ev.conflict
            and (ev.line_rows or ev.depth_groups)
        )
        result["legacy_view_pages"] = job.payload.get("legacy_view_pages", [])
    if axes_execution is not None:
        result["axes_execution"] = axes_execution
    if region_pages:
        result["region_axis_pages"] = sorted(region_pages)
        result["region_supported_pages"] = supported_pages
        result["region_multi_grid_pages"] = sorted(multi_grid_pages)
        result["region_axes_sha256"] = files[-1]["sha256"]
        result["region_views"] = sum(len(v) for v in region_pages.values())
    if profile_meta is not None:
        result["profile"] = profile_meta
    if ai_reviewed_pages:
        result["ai_reviewed_pages"] = ai_reviewed_pages
    log.info(
        "cad_monolith_finished",
        job_id=str(job.id),
        pages=published_pages,
        with_masks=with_masks,
        elements=elements_count,
    )
    job.payload = cad_progress.finish_attempt(
        job.payload,
        attempt,
        cad_progress.now(),
        outcome="succeeded",
        result_status=cad_monolith.RESULT_READY,
    )
    done = await jobs_service.succeed(session, job=job, payload={"cad_result": result})
    if set(axes_pages).intersection(scaled_pages):
        await tender_base_auto.enqueue_after_grid(session, done, settings)
    await cad_building_prebuild.notify_publication(session, done)
    return done
