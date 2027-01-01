"""Vision-правщик полистовой ИИ-петли монолита КР (`cad_monolith`).

Модуль не импортирует PyMuPDF/Pillow/Shapely: чистый чертёж и наложение масок рендерит
генератор `run_monolith.py` в изолированном подпроцессе. Vision-модель выдаёт только
замечания и нормализованные рамки; геометрию и физические величины строит движок.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import math
import re
import shlex
import tarfile
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from app.cad_worker.handler import CadError
from app.contracts.ai_loop_models import AI_LOOP_MODELS
from app.contracts.cad_ai_review import AiLoopPilot
from app.contracts.cad_monolith import (
    MAX_HINT_BBOXES,
    CadMonolithSheetHints,
    MonolithAiFinding,
    MonolithAiReviewReport,
)
from app.core.config import Settings
from app.core.logging import get_logger
from app.errors import ErrorCode

log = get_logger(__name__)

_MAX_TAR_MEMBER_BYTES: Final = 32 * 1024 * 1024
_MAX_REPORT_BYTES: Final = 512 * 1024
_DEDUP_IOU_THRESHOLD: Final = 0.5
_MODEL_NAME_RE: Final = re.compile(r"^[a-z0-9][a-z0-9.-]{0,63}$")
_SSH_HOST: Final = "kg_claude"

# Получатель на kg_claude читает только 5 фиксированных файлов из tar-потока в stdin
# внутри одноразовой TemporaryDirectory и запускает Claude CLI в режиме read-only.
_REMOTE_SCRIPT: Final = """
import json, os, re, shutil, subprocess, sys, tarfile, tempfile
from pathlib import Path

timeout = int(sys.argv[1])
model = sys.argv[2]
if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,63}", model):
    sys.exit("Invalid model name")
with tempfile.TemporaryDirectory(prefix="quantor-monolith-ai-") as directory:
    root = Path(directory)
    names = {"clean.png", "overlay.png", "summary.json", "prompt.txt", "schema.json"}
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
        for member in archive:
            if (
                member.name not in names
                or not member.isfile()
                or member.size > 32 * 1024 * 1024
            ):
                sys.exit("Invalid review package")
            names.discard(member.name)
            extracted = archive.extractfile(member)
            if extracted is None:
                sys.exit("Invalid review package")
            with (root / member.name).open("xb") as target:
                shutil.copyfileobj(extracted, target)
    if names:
        sys.exit("Incomplete review package")
    env = os.environ.copy()
    env["CLAUDE_CODE_DISABLE_ADVISOR_TOOL"] = "1"
    home = Path.home()
    env["PATH"] = os.pathsep.join([str(home / ".local/bin"), env["PATH"]])
    schema = (root / "schema.json").read_text(encoding="utf-8")
    try:
        with (root / "prompt.txt").open("rb") as prompt, (root / "answer.json").open("wb") as out:
            completed = subprocess.run(
                [
                    shutil.which("claude", path=env["PATH"]) or "claude",
                    "-p",
                    "--model",
                    model,
                    "--setting-sources",
                    "",
                    "--strict-mcp-config",
                    "--disable-slash-commands",
                    "--no-session-persistence",
                    "--output-format",
                    "json",
                    "--json-schema",
                    schema,
                    "--allowed-tools",
                    "Read",
                    "--permission-mode",
                    "dontAsk",
                ],
                cwd=root,
                env=env,
                stdin=prompt,
                stdout=out,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=timeout,
            )
    except subprocess.TimeoutExpired:
        sys.exit(124)
    try:
        with (root / "answer.json").open("rb") as answer:
            data = json.loads(answer.read(4 * 1024 * 1024) or b"{}")
    except ValueError:
        data = {}
    if isinstance(data, list):
        data = next((item for item in reversed(data) if item.get("type") == "result"), {})
    if not isinstance(data, dict):
        data = {}
    if (
        completed.returncode
        or data.get("is_error")
        or not isinstance(data.get("structured_output"), dict)
    ):
        sys.stderr.write(
            json.dumps(
                {
                    "subtype": data.get("subtype"),
                    "is_error": data.get("is_error"),
                    "num_turns": data.get("num_turns"),
                    "duration_ms": data.get("duration_ms"),
                    "result": str(
                        data.get("result") or f"claude exit code {completed.returncode}"
                    )[:500],
                },
                ensure_ascii=False,
            )
            + "\\n"
        )
        sys.exit(3)
    print(json.dumps(data["structured_output"], ensure_ascii=False))
""".strip()


def _denormalize_point(
    u: float, v: float, width: float, height: float, rot: int
) -> tuple[float, float]:
    """Обратное преобразование к `normalizeMonolithPoint` для одного угла (u, v)."""
    if rot == 0:
        return u * width, v * height
    if rot == 90:
        return v * height, width * (1.0 - u)
    if rot == 180:
        return width * (1.0 - u), height * (1.0 - v)
    if rot == 270:
        return height * (1.0 - v), u * width
    raise ValueError(f"Неподдерживаемый поворот страницы: {rot}")


def denormalize_bbox_to_mediabox(
    bbox_norm: Sequence[float],
    page_size_pt: Sequence[float],
    rotation: int,
) -> list[float]:
    """Перевести нормализованную рамку `[u0, v0, u1, v1]` в MediaBox `[min_x, min_y, max_x, max_y]`.

    Строго обратное преобразование к `normalizeMonolithPoint`:
    - `rot=0`: `u = x/W, v = y/H` => `x = u*W, y = v*H`
    - `rot=90`: `u = (W - y)/W, v = x/H` => `x = v*H, y = W*(1 - u)`
    - `rot=180`: `x = W*(1 - u), y = H*(1 - v)`
    - `rot=270`: `x = H*(1 - v), y = u*W`
    """
    if len(bbox_norm) != 4:
        raise ValueError("bbox_norm должен содержать 4 числа")
    if len(page_size_pt) != 2:
        raise ValueError("page_size_pt должен содержать 2 числа [W, H]")
    u0, v0, u1, v1 = (float(item) for item in bbox_norm)
    width, height = float(page_size_pt[0]), float(page_size_pt[1])
    if not all(math.isfinite(item) for item in (u0, v0, u1, v1, width, height)):
        raise ValueError("Координаты и размеры страницы должны быть конечными числами")
    if width <= 0.0 or height <= 0.0:
        raise ValueError("Размеры страницы должны быть положительными")
    rot = int(rotation) % 360
    x_a, y_a = _denormalize_point(u0, v0, width, height, rot)
    x_b, y_b = _denormalize_point(u1, v1, width, height, rot)
    return [min(x_a, x_b), min(y_a, y_b), max(x_a, x_b), max(y_a, y_b)]


def bbox_iou(a: Sequence[float], b: Sequence[float]) -> float:
    """Intersection-over-Union двух рамок `[x0, y0, x1, y1]`."""
    if len(a) != 4 or len(b) != 4:
        raise ValueError("Каждая рамка должна содержать 4 числа")
    ax0, ay0, ax1, ay1 = (float(v) for v in a)
    bx0, by0, bx1, by1 = (float(v) for v in b)
    inter_w = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    inter_h = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = inter_w * inter_h
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0)
    area_b = max(0.0, bx1 - bx0) * max(0.0, by1 - by0)
    union = area_a + area_b - inter
    return inter / union if union > 0.0 else 0.0


def merge_findings_into_hints(
    current: CadMonolithSheetHints,
    findings: Sequence[MonolithAiFinding],
    *,
    page_size_pt: Sequence[float],
    rotation: int,
) -> tuple[CadMonolithSheetHints, int]:
    """Преобразовать находки Vision-правщика в `CadMonolithSheetHints` с дедупликацией по IoU.

    - `missing_wall` / `missing_column` / `missing_core` / `slab_gap` -> `missing_wall_bboxes_pt`
    - `false_element` -> `exclude_bboxes_pt`
    Возвращает `(обновлённые подсказки, число добавленных рамок)`.
    """
    missing = [list(box) for box in current.missing_wall_bboxes_pt]
    exclude = [list(box) for box in current.exclude_bboxes_pt]
    added = 0

    for finding in findings:
        box_pt = denormalize_bbox_to_mediabox(finding.bbox_norm, page_size_pt, rotation)
        if box_pt[2] <= box_pt[0] or box_pt[3] <= box_pt[1]:
            continue
        target = exclude if finding.kind == "false_element" else missing
        if len(target) >= MAX_HINT_BBOXES:
            continue
        if any(bbox_iou(box_pt, existing) >= _DEDUP_IOU_THRESHOLD for existing in target):
            continue
        target.append(box_pt)
        added += 1

    updated = CadMonolithSheetHints(
        exclude_bboxes_pt=exclude,
        missing_wall_bboxes_pt=missing,
        close_gap_px=current.close_gap_px,
        max_cell_m2=current.max_cell_m2,
    )
    return updated, added


def _build_prompt(*, iteration: int, max_iterations: int) -> str:
    return (
        f"Ты инженер-проверщик масок монолитного конструктива КР "
        f"(круг {iteration} из {max_iterations}).\n"
        "В текущей папке лежат файлы; читай их инструментом Read:\n"
        "1. clean.png — чистый лист чертежа КР из PDF.\n"
        "2. overlay.png — тот же лист с наложением распознанных масок монолита.\n"
        "3. summary.json — сводка листа (тип листа, режим, счётчики и площади движка, "
        "текущие подсказки).\n\n"
        "Задача: сравнить clean.png и overlay.png, найти пропущенные монолитные элементы "
        "(дырки/разрывы в стенах, пропущенные колонны/пилоны, ядра жёсткости, пропуски "
        "плиты) и ложно распознанные элементы (штамп, легенда, текст, оси, выноски, мусор).\n\n"
        "Правила ответа:\n"
        "- Не вычисляй физические величины (метры, м², объёмы): их считает только движок.\n"
        "- В summary.json могут быть переданы axes (координатная сетка осей X/Y), "
        "plan_regions_norm (рамки планов из распознавания) и legend_notes (легенда/примечания).\n"
        "- Игнорируй штамп, таблицы и выноски вне plan_regions_norm; ориентируйся по осям "
        "и легенде.\n"
        "- Для каждой находки укажи bbox_norm = [u0, v0, u1, v1] в долях изображения [0.0, 1.0] "
        "от левого верхнего угла (u слева направо, v сверху вниз, u1 > u0, v1 > v0).\n"
        "- Типы kind: missing_wall, missing_column, missing_core, slab_gap, false_element.\n"
        "- Если маска чистая и существенных пропусков или ложных элементов нет, верни "
        'verdict="clean" и пустой список findings.\n'
        '- Если нужны правки, верни verdict="needs_correction" и конкретные рамки findings.\n'
    )


def _add_bytes_to_tar(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    if len(data) > _MAX_TAR_MEMBER_BYTES:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, f"Файл пакета превышает 32 МиБ: {name}")
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    archive.addfile(info, io.BytesIO(data))


def _read_checked_file(path: Path, name: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, f"Файл пакета недоступен: {name}")
    if path.stat().st_size > _MAX_TAR_MEMBER_BYTES:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, f"Файл пакета превышает 32 МиБ: {name}")
    return path.read_bytes()


def build_review_tar(
    clean_png: Path,
    overlay_png: Path,
    sheet_summary: Mapping[str, object],
    *,
    iteration: int,
    max_iterations: int,
) -> bytes:
    """Собрать in-memory tar-архив для Vision-правщика монолита."""
    buf = io.BytesIO()
    clean_bytes = _read_checked_file(clean_png, "clean.png")
    overlay_bytes = _read_checked_file(overlay_png, "overlay.png")
    summary_bytes = json.dumps(sheet_summary, ensure_ascii=False, indent=2).encode("utf-8")
    prompt_bytes = _build_prompt(iteration=iteration, max_iterations=max_iterations).encode("utf-8")
    schema_bytes = json.dumps(
        MonolithAiReviewReport.model_json_schema(), ensure_ascii=False
    ).encode("utf-8")
    with tarfile.open(fileobj=buf, mode="w") as archive:
        _add_bytes_to_tar(archive, "clean.png", clean_bytes)
        _add_bytes_to_tar(archive, "overlay.png", overlay_bytes)
        _add_bytes_to_tar(archive, "summary.json", summary_bytes)
        _add_bytes_to_tar(archive, "prompt.txt", prompt_bytes)
        _add_bytes_to_tar(archive, "schema.json", schema_bytes)
    return buf.getvalue()


def _pilot_from_settings(settings: Settings) -> AiLoopPilot | None:
    raw = settings.cad_ai_loop.strip()
    if not raw:
        return None
    try:
        return AiLoopPilot.model_validate_json(raw)
    except ValidationError:
        log.error("cad_monolith_ai_loop_pilot_invalid")
        return None


def is_project_allowed_for_ai_review(project_id: uuid.UUID, settings: Settings) -> bool:
    """Доступ к Vision-правщику монолита: достаточно настроенного `CAD_REVIEW_SSH_CONFIG`.

    Пространство и права уже проверены флагом `cad.export` и `Permission.DOCUMENT_UPLOAD`
    при явном ручном запуске с кнопки «Доработать (ИИ)» — правки `.env` под каждый проект не нужны.
    """
    _ = project_id
    return bool(settings.cad_review_ssh_config.strip())


def _review_model(settings: Settings) -> str:
    """Имя модели из `settings.cad_ai_loop` (если задано и валидно), иначе модель по умолчанию."""
    pilot = _pilot_from_settings(settings)
    if pilot is not None and _MODEL_NAME_RE.fullmatch(pilot.model):
        return pilot.model
    return AI_LOOP_MODELS[0]


def resolve_monolith_ai_pilot(project_id: uuid.UUID, settings: Settings) -> tuple[str, str] | None:
    """Вернуть `(ssh_config, model)` для ИИ-вызовов монолита или `None`, если не настроено."""
    if not is_project_allowed_for_ai_review(project_id, settings):
        return None
    ssh_config = settings.cad_review_ssh_config.strip()
    if not ssh_config:
        return None
    from app.services.ai_loop import automatic_profile

    enabled = automatic_profile(project_id, settings)
    return ssh_config, enabled.model if enabled else _review_model(settings)


async def run_monolith_ai_review(
    clean_png: Path,
    overlay_png: Path,
    sheet_summary: Mapping[str, object],
    *,
    project_id: uuid.UUID,
    iteration: int,
    max_iterations: int,
    settings: Settings,
) -> MonolithAiReviewReport | None:
    """Вызвать Vision-правщика на `kg_claude` через SSH и tar-поток в stdin.

    Возвращает `None` (мягкий пропуск), если `settings.cad_review_ssh_config` не задан.
    """
    pilot = resolve_monolith_ai_pilot(project_id, settings)
    if pilot is None:
        return None
    ssh_config, model = pilot

    timeout = int(settings.cad_ai_timeout_seconds)
    tar_bytes = build_review_tar(
        clean_png,
        overlay_png,
        {**sheet_summary, "project_id": str(project_id)},
        iteration=iteration,
        max_iterations=max_iterations,
    )
    remote_cmd = f"python3 -c {shlex.quote(_REMOTE_SCRIPT)} {timeout} {shlex.quote(model)}"
    argv = [
        "ssh",
        "-F",
        ssh_config,
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=10",
        _SSH_HOST,
        remote_cmd,
    ]

    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as error:
        raise CadError(
            ErrorCode.CAD_ENGINE_UNAVAILABLE, "Не удалось запустить клиент SSH для Vision-правщика"
        ) from error

    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(tar_bytes),
            timeout=float(timeout + 60),
        )
    except asyncio.CancelledError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        with contextlib.suppress(Exception):
            await process.wait()
        raise
    except TimeoutError as error:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        with contextlib.suppress(Exception):
            await process.wait()
        raise CadError(
            ErrorCode.JOB_TIMEOUT, "Vision-правщик монолита не уложился в таймаут"
        ) from error

    code = process.returncode if process.returncode is not None else 1
    if code == 124:
        raise CadError(ErrorCode.JOB_TIMEOUT, "Vision-правщик монолита не уложился в таймаут")
    if code == 255:
        raise CadError(ErrorCode.CAD_ENGINE_UNAVAILABLE, "Нет подключения по SSH к kg_claude")
    if code != 0:
        log.warning(
            "cad_monolith_ai_review_failed",
            exit_code=code,
            stderr_tail=stderr.decode("utf-8", errors="replace")[-300:],
        )
        raise CadError(
            ErrorCode.CAD_ENGINE_FAILED,
            f"Vision-правщик монолита завершился с кодом {code}",
        )

    if len(stdout) > _MAX_REPORT_BYTES:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Ответ Vision-правщика превышает лимит размера")
    try:
        payload = json.loads(stdout)
        return MonolithAiReviewReport.model_validate(payload)
    except (ValueError, ValidationError) as error:
        raise CadError(
            ErrorCode.CAD_ENGINE_FAILED, "Ответ Vision-правщика не соответствует контракту"
        ) from error
