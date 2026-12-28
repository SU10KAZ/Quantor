"""PDF -> CAD (пилот, ADR-0036): постановка задания и доступ к артефактам.

Контракт — `docs/building-model/cad-engine-integration-contract.md`, исполнитель —
`app/cad_worker`, движок — отдельный процесс `tools/cad_engine/quantor_cad_runner.py` в своём
окружении. Этот модуль стандартный: ни PyMuPDF, ни Shapely, ни ezdxf сюда не импортируются.

Страницы: в Quantor `page_index` с 0 (как `Sheet.page_index`), legacy worker движка считает
страницы с 1; перевод `index + 1` делает только runner и пишет обе нумерации в отчёт.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.ai_loop_models import AI_MODEL_KEY, check_ai_model
from app.contracts.cad_convert_hints import CadConvertHints
from app.core.config import Settings
from app.domain import AUTO_START_KEY, JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import Document, DocumentRevision, Job, Project, ScaleCalibration, Sheet
from app.services import cad_style_profiles
from app.services import jobs as jobs_service

# Закрепление движка: архив сверяется и здесь (передаётся runner'у), и в tools/cad_engine/pins.json.
ENGINE_VERSION: Final = "2026.12.28+9bda65dc5d0d"
ENGINE_ARCHIVE_SHA256: Final = "a40c0e7554d7469c89d695cb1a77e986ea5147d00852f4fc5b7c0f78e692cef9"
PARAMS_SCHEMA: Final = "quantor.cad_engine.params.v2"
PAGE_SELECTION: Final = "operator"
MAX_PAGES: Final = 50

# Статусы результата. Ни один не означает «принято»: DXF — кандидат для проверки инженером.
RESULT_WITH_CAD: Final = "completed_requires_review"
RESULT_NO_CAD: Final = "no_cad_review_required"
RESULT_STATUSES: Final = frozenset({RESULT_WITH_CAD, RESULT_NO_CAD})

# Имена, которые runner может выдать. Всё прочее — нарушение контракта, а не новый файл.
ARTIFACT_NAME: Final = re.compile(
    r"^(?:report\.json|manifest\.json|"
    r"views/p\d{3}_v\d{2}/"
    r"(?:plan_candidates\.dxf|scale\.json|cad_checks\.json|checks\.json|preview\.json|"
    r"hatch_signatures\.json))$"
)
# Артефакты задания трасс механики (`cad_mep_route`, ADR-0036 п. 8): отчёт и манифест как у
# движка, плюс DXF трасс, кандидат и 3D-трассы (`routes3d.json`, ADR-0041) — в каталоге вида.
ROUTE_ARTIFACT_NAME: Final = re.compile(
    r"^(?:report\.json|manifest\.json|"
    r"views/p\d{3}_v\d{2}/(?:mep_routes\.dxf|candidate\.json|preview\.json|routes3d\.json))$"
)
# Артефакты задания конструкций (`cad_walls`, ADR-0038): `walls.json` и необязательные снимки
# вида (`plan.png`, `overlay.png`, `slab_overlay.png`, `render.json`) для проверки через MCP/ИИ.
WALLS_ARTIFACT_NAME: Final = re.compile(
    r"^views/p\d{3}_v\d{2}/(?:walls\.json|plan\.png|overlay\.png|slab_overlay\.png|render\.json)$"
)
# Артефакт задания 3D DXF этажа (`cad_floor3d_dxf`, ADR-0039): один файл в каталоге вида.
FLOOR3D_ARTIFACT_NAME: Final = re.compile(r"^views/p\d{3}_v\d{2}/floor3d\.dxf$")
# Артефакт задания автоматической разметки зон (`cad_zones`): один файл в каталоге вида.
ZONES_ARTIFACT_NAME: Final = re.compile(r"^views/p\d{3}_v\d{2}/zones\.json$")
# Артефакт задания «Разрезы» (`cad_sections`): один файл в корне артефактов задания.
SECTIONS_ARTIFACT_NAME: Final = re.compile(r"^sections\.json$")
# Артефакт задания «Фасады» (`cad_facades`, ADR-0048): один файл в корне артефактов задания.
FACADES_ARTIFACT_NAME: Final = re.compile(r"^facades\.json$")
# Артефакты задания «Монолит КР» (`cad_monolith`, ADR-0058): полистовой JSON и профиль тома.
MONOLITH_ARTIFACT_NAME: Final = re.compile(
    r"^(?:monolith_pages|monolith_region_axes|volume_profile)\.json$"
)
# Артефакты задания ЭОМ и СС (`cad_eom_route`): отчёт, манифест и файлы в каталоге вида.
EOM_ARTIFACT_NAME: Final = re.compile(
    r"^(?:report\.json|manifest\.json|"
    r"views/p\d{3}_v\d{2}/(?:eom_routes\.dxf|eom_candidate\.json|eom_routes3d\.json|"
    r"eom_preview\.json))$"
)
CONTENT_TYPES: Final = {
    ".dxf": "application/dxf",
    ".json": "application/json",
    ".png": "image/png",
}
MAX_PNG_ARTIFACT_BYTES: Final = 16 * 1024 * 1024
# Типы заданий контура CAD: у обоих один и тот же вид доступа (пространство, проект, ревизия).
CAD_JOB_TYPES: Final = (JobType.CAD_PDF_CONVERT, JobType.CAD_MEP_ROUTE)
# Задания, чьи файлы отдаёт скачивание артефактов: добавлены 3D DXF этажа и `cad_walls`
# (`walls.json`, `plan.png`, `overlay.png`, `render.json`). В список и историю заданий ревизии
# они не входят.
CAD_ARTIFACT_JOB_TYPES: Final = (*CAD_JOB_TYPES, JobType.CAD_FLOOR3D_DXF, JobType.CAD_WALLS)


@dataclass(frozen=True, slots=True)
class PageScale:
    """Масштаб страницы от человека: калибровка листа (ADR-0018).

    `mm_per_pt` — реальные мм на 1 pt пространства страницы PDF (1/72 дюйма). Это ровно
    `ScaleCalibration.mm_per_pt` (мм известного размера / расстояние между точками в pt
    канонической геометрии): пересчёта не требуется. Для масштаба 1:N он равен
    `N * 25.4 / 72` (1:200 -> 70.5556 мм/pt).
    """

    mm_per_pt: float
    calibration_id: str


@dataclass(frozen=True, slots=True)
class AutoScale:
    """Лист без калибровки человека: масштаб определяет движок по размерным цепочкам (ADR-0045).

    Масштаб по надписи «М 1:NN» не принимается никогда (ADR-0018); если цепочки масштаб не
    подтвердили, задание падает с `CAD_AUTO_SCALE_UNCONFIRMED`.
    """


AUTO_SCALE: Final = AutoScale()
# Масштаб страницы в постановке: калибровка человека либо автоопределение движком.
ScaleChoice = PageScale | AutoScale


def page_scale_of(calibration: ScaleCalibration) -> PageScale:
    value = float(calibration.mm_per_pt)
    if not math.isfinite(value) or value <= 0:
        raise DomainError(ErrorCode.CAD_PARAMS_INVALID, "Коэффициент калибровки вне допустимого")
    return PageScale(mm_per_pt=value, calibration_id=str(calibration.id))


def _scale_entry(scale: ScaleChoice) -> dict[str, Any]:
    if isinstance(scale, AutoScale):
        return {"auto": True}
    return {"mm_per_pt": scale.mm_per_pt, "calibration_id": scale.calibration_id}


def build_limits(settings: Settings) -> dict[str, int]:
    return {
        "max_pages": MAX_PAGES,
        "total_timeout_s": settings.cad_total_timeout_seconds,
        "max_memory_mb": settings.cad_max_memory_mb,
    }


def build_params(
    pages: list[int], scales: Mapping[int, ScaleChoice], settings: Settings
) -> dict[str, Any]:
    """Параметры движка v2. Отделка и ведомости объёмов выключены всегда.

    Лист выбирает человек (`page_selection=operator`), масштаб каждой страницы — его
    калибровка либо пометка `{"auto": true}` (движок определяет сам, ADR-0045). Ключ `scales` —
    индекс страницы с 0 строкой; идентификатор калибровки и пометка входят в параметры, поэтому
    новая калибровка или другой способ масштаба дают новый ключ идемпотентности.
    """
    ordered = sorted(pages)
    if set(scales) != set(ordered):
        raise DomainError(ErrorCode.CAD_PARAMS_INVALID, "Масштаб нужен ровно для выбранных страниц")
    return {
        "schema": PARAMS_SCHEMA,
        "mode": "architecture",
        "pages": ordered,
        "page_selection": PAGE_SELECTION,
        "scales": {str(index): _scale_entry(scales[index]) for index in ordered},
        "finishes": False,
        "schedules": False,
        "limits": build_limits(settings),
    }


def params_bytes(params: dict[str, Any]) -> bytes:
    return json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def params_sha256(params: dict[str, Any]) -> str:
    return hashlib.sha256(params_bytes(params)).hexdigest()


def refresh_limits(job: Job, settings: Settings) -> None:
    """Повтор: лимиты задания берутся из текущих настроек, остальные параметры не меняются.

    Контрольная сумма параметров пересчитывается: исполнитель сверяет её с параметрами.
    Ключ идемпотентности не трогаем. Нет `params` или это не словарь — не трогаем (исполнитель
    сам отклонит задание).
    """
    payload = job.payload
    params = payload.get("params") if isinstance(payload, dict) else None
    if not isinstance(params, dict):
        return
    new_params = {**params, "limits": build_limits(settings)}
    job.payload = {**payload, "params": new_params, "params_sha256": params_sha256(new_params)}


def idempotency_key(
    revision_id: uuid.UUID, params: dict[str, Any], ai_model: str | None = None
) -> str:
    """Тот же PDF, движок и параметры — то же задание; новый движок — новое.

    Модель прогона петли ИИ входит в ключ только когда задана: без неё ключ прежний.
    """
    key = f"cad:{revision_id}:{ENGINE_VERSION}:{params_sha256(params)[:16]}"
    return f"{key}:{ai_model}" if ai_model is not None else key


def artifact_storage_key(revision_id: uuid.UUID, job_id: uuid.UUID, attempt: int, name: str) -> str:
    if attempt < 1 or not (
        ARTIFACT_NAME.fullmatch(name)
        or ROUTE_ARTIFACT_NAME.fullmatch(name)
        or WALLS_ARTIFACT_NAME.fullmatch(name)
        or FLOOR3D_ARTIFACT_NAME.fullmatch(name)
        or ZONES_ARTIFACT_NAME.fullmatch(name)
        or SECTIONS_ARTIFACT_NAME.fullmatch(name)
        or FACADES_ARTIFACT_NAME.fullmatch(name)
        or MONOLITH_ARTIFACT_NAME.fullmatch(name)
        or EOM_ARTIFACT_NAME.fullmatch(name)
    ):
        raise ValueError("недопустимое имя артефакта или номер попытки CAD")
    return f"revisions/{revision_id}/cad/{job_id}/attempt-{attempt}/{name}"


def content_type_for(name: str) -> str:
    return CONTENT_TYPES[name[name.rindex(".") :]]


def validate_request(pages: list[int], *, finishes: bool, schedules: bool) -> list[int]:
    """Проверка до постановки: параметры вне контракта задание не создают."""
    if finishes or schedules:
        raise DomainError(
            ErrorCode.CAD_PARAMS_INVALID, "Отделка и ведомости объёмов в этом расчёте выключены"
        )
    if not pages or len(set(pages)) != len(pages) or any(p < 0 for p in pages):
        raise DomainError(
            ErrorCode.CAD_PARAMS_INVALID,
            "pages — непустой список индексов страниц с 0 без повторов",
        )
    if len(pages) > MAX_PAGES:
        raise DomainError(ErrorCode.CAD_INPUT_LIMIT_EXCEEDED, f"Не больше {MAX_PAGES} страниц")
    return pages


def is_pdf(revision: DocumentRevision) -> bool:
    return revision.source_mime == "application/pdf" or revision.source_filename.lower().endswith(
        ".pdf"
    )


async def revision_in_project(
    session: AsyncSession, *, project: Project, revision_id: uuid.UUID
) -> DocumentRevision | None:
    revision = await session.get(DocumentRevision, revision_id)
    if revision is None:
        return None
    document = await session.get(Document, revision.document_id)
    if document is None or document.project_id != project.id:
        return None
    return revision


async def resolve_scales(
    session: AsyncSession,
    *,
    revision: DocumentRevision,
    pages: list[int],
    auto_scale: bool = False,
) -> dict[int, ScaleChoice]:
    """Масштаб каждой выбранной страницы: калибровка листа (ADR-0018) или автомасштаб.

    Страница ревизии — `Sheet` с тем же `page_index` (с 0); действующая калибровка — та, что
    помечена `is_default`; она берётся всегда. Нет листа или калибровки: при `auto_scale` страница
    идёт без масштаба человека (`AUTO_SCALE`, ADR-0045), иначе — 409 `CAD_CALIBRATION_REQUIRED`
    со списком таких страниц. Клиент масштаб не передаёт; `ScaleCalibration` не создаётся.
    """
    rows = await session.execute(
        select(Sheet.page_index, ScaleCalibration)
        .join(
            ScaleCalibration,
            (ScaleCalibration.sheet_id == Sheet.id) & ScaleCalibration.is_default.is_(True),
        )
        .where(Sheet.revision_id == revision.id, Sheet.page_index.in_(pages))
    )
    found: dict[int, ScaleChoice] = {
        index: page_scale_of(calibration) for index, calibration in rows.all()
    }
    missing = sorted(set(pages) - set(found))
    if missing and auto_scale:
        found.update(dict.fromkeys(missing, AUTO_SCALE))
    elif missing:
        raise DomainError(
            ErrorCode.CAD_CALIBRATION_REQUIRED,
            issue={"pages": ",".join(str(index) for index in missing)},
        )
    return found


async def schedule_convert(
    session: AsyncSession,
    *,
    project: Project,
    revision: DocumentRevision,
    pages: list[int],
    settings: Settings,
    auto_scale: bool = False,
    convert_hints: CadConvertHints | None = None,
    ai_model: str | None = None,
    auto_start: bool = False,
) -> Job:
    """Ставит преобразование; `ai_model` - модель петли ИИ этого прогона (иначе модель пилота).

    `auto_start` - ставит автозапуск, а не человек: в очереди такое задание ждёт за ручными.
    """
    if ai_model is not None:
        check_ai_model(ai_model)
    if not is_pdf(revision):
        raise DomainError(ErrorCode.CAD_INPUT_INVALID, "Файл не PDF: посчитать его нельзя")
    scales = await resolve_scales(session, revision=revision, pages=pages, auto_scale=auto_scale)
    params = build_params(pages, scales, settings)
    # Профиль оформления тома (ADR-0049): текущая версия идёт движку в параметрах; нет профиля -
    # параметры и задание прежние. Другая версия профиля - другой хеш и другой ключ задания.
    profile = await cad_style_profiles.get_profile(
        session, workspace_id=project.workspace_id, document_id=revision.document_id
    )
    style_ref: dict[str, Any] | None = None
    if profile is not None:
        params["style_profile"] = profile.current.style
        style_ref = {"version": profile.current.version, "sha256": profile.current.sha256}
    if convert_hints is not None:
        params["convert_hints"] = convert_hints.to_params()
    return await enqueue_convert(
        session,
        project=project,
        revision=revision,
        params=params,
        style_ref=style_ref,
        settings=settings,
        ai_model=ai_model,
        auto_start=auto_start,
    )


async def enqueue_convert(
    session: AsyncSession,
    *,
    project: Project,
    revision: DocumentRevision,
    params: dict[str, Any],
    style_ref: dict[str, Any] | None,
    settings: Settings,
    ai_model: str | None = None,
    auto_start: bool = False,
) -> Job:
    """Ставит преобразование с готовыми параметрами; ключ идемпотентности - от всех параметров.

    `ai_model` (из набора `AI_LOOP_MODELS`) уходит в полезную нагрузку и в ключ: тот же лист с
    другой моделью - новое задание; параметры движка и их хеш модель не меняет.
    Профиль сверяется с пином здесь: повторное преобразование несёт профиль исходного задания.
    """
    if ai_model is not None:
        check_ai_model(ai_model)
    cad_style_profiles.ensure_style_supported(params.get("style_profile"), settings)
    job = await jobs_service.enqueue(
        session,
        job_type=JobType.CAD_PDF_CONVERT,
        workspace_id=project.workspace_id,
        project_id=project.id,
        idempotency_key=idempotency_key(revision.id, params, ai_model),
        payload={
            **({AI_MODEL_KEY: ai_model} if ai_model is not None else {}),
            **({AUTO_START_KEY: True} if auto_start else {}),
            "revision_id": str(revision.id),
            "params": params,
            "params_sha256": params_sha256(params),
            "engine_version": ENGINE_VERSION,
            "engine_archive_sha256": ENGINE_ARCHIVE_SHA256,
            **({"style_profile": style_ref} if style_ref is not None else {}),
        },
    )
    if not auto_start and jobs_service.is_auto_start(job):
        # Человек запустил лист, который уже ждёт в автозапуске: ключ вернул то же задание.
        # Под блокировкой: взятое исполнителем задание само пишет payload, его не трогаем.
        await session.refresh(job, with_for_update=True)
        if job.status is JobStatus.QUEUED:
            jobs_service.take_over(job)
            await session.flush()
    return await requeue_if_retryable_failure(session, job, settings=settings, refresh=True)


async def requeue_if_retryable_failure(
    session: AsyncSession, job: Job, *, settings: Settings, refresh: bool
) -> Job:
    """Повторная постановка по тому же ключу: упавшее повторяемо — новая попытка того же задания.

    `jobs.enqueue` идемпотентен при любом статусе и возвращает существующее задание; без этого
    «Преобразовать заново» после сбоя инфраструктуры возвращало бы то же упавшее задание.
    Неповторяемый отказ (детерминированный движок) возвращается как есть. Строка берётся под
    блокировкой: два одновременных запроса не ставят задание дважды. `refresh` — подтянуть
    лимиты из текущих настроек (преобразование; у трасс лимиты берутся при выполнении).
    """
    if job.status is not JobStatus.FAILED:
        return job
    await session.refresh(job, with_for_update=True)
    retryable, _reason = retry_state(job)
    if not retryable:
        return job
    if refresh:
        refresh_limits(job, settings)
    return await jobs_service.retry(session, job=job)


async def get_cad_job(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    job_id: uuid.UUID,
    job_types: tuple[JobType, ...] = CAD_JOB_TYPES,
) -> Job | None:
    """Задание CAD видно только в своём пространстве, проекте и ревизии; иначе — None (404)."""
    job = await jobs_service.get_job(session, workspace_id=workspace_id, job_id=job_id)
    if (
        job is None
        or job.job_type not in job_types
        or job.project_id != project_id
        or job.payload.get("revision_id") != str(revision_id)
    ):
        return None
    return job


def result_of(job: Job) -> dict[str, Any]:
    result = job.payload.get("cad_result")
    return result if isinstance(result, dict) else {}


def result_for_attempt(job: Job, attempt: int) -> dict[str, Any]:
    """Итог указанной попытки: текущий или сохранённый при пересчёте (`cad_results`).

    Прошлая попытка route-задания остаётся только для просмотра; итога нет - пустой словарь.
    """
    result = result_of(job)
    if result.get("attempt") == attempt:
        return result
    stash = job.payload.get("cad_results")
    row = stash.get(str(attempt)) if isinstance(stash, dict) else None
    return row if isinstance(row, dict) else {}


def find_artifact(job: Job, name: str, attempt: int | None = None) -> dict[str, Any] | None:
    """Файл итога: текущего или, если указана попытка, этой попытки."""
    result = result_of(job) if attempt is None else result_for_attempt(job, attempt)
    artifacts = result.get("artifacts")
    if not isinstance(artifacts, list):
        return None
    for item in artifacts:
        if isinstance(item, dict) and item.get("name") == name:
            return item
    return None


# ------------------------------------------------------------------ интерфейс контура CAD

# Почему повтор не предлагается. Повтор — то же задание, новая попытка (jobs.retry); он
# разрешён только для отказов из jobs.RETRYABLE_ERROR_CODES: движок детерминирован, и тот же
# PDF с теми же параметрами даст тот же отказ.
_NOT_RETRYABLE_REASONS: Final = {
    ErrorCode.CAD_INPUT_INVALID.value: "PDF не прошёл проверку перед расчётом: повтор того же "
    "файла даст тот же отказ. Загрузите исправленный PDF новой версией файла.",
    ErrorCode.CAD_AUTO_SCALE_UNCONFIRMED.value: "Масштаб не подтверждён размерами чертежа: "
    "повтор даст тот же отказ. Откалибруйте лист вручную и посчитайте заново.",
    ErrorCode.CAD_PARAMS_INVALID.value: "Параметры не подходят или такой страницы нет в PDF: "
    "запустите расчёт с другим выбором страниц.",
    ErrorCode.CAD_INPUT_LIMIT_EXCEEDED.value: "PDF слишком большой для расчёта: выберите меньше "
    "страниц.",
    ErrorCode.CAD_ENGINE_FAILED.value: "Повтор не поможет: на том же PDF и с теми же "
    "параметрами результат будет тем же.",
    ErrorCode.CAD_ENGINE_UNAVAILABLE.value: "Расчёт листов на сервере не настроен или не прошёл "
    "проверку. Обратитесь к администратору: повторить можно после исправления.",
    ErrorCode.CAD_MEP_NOT_BUILT.value: "Повтор не поможет: на том же виде и с теми же "
    "параметрами отказ будет тем же. Результат изменят другие отметки этажа или обновление "
    "портала.",
}


def retry_state(job: Job) -> tuple[bool, str | None]:
    """Можно ли повторить задание из интерфейса и, если нет, — почему."""
    if job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
        return False, "Задание ещё в очереди или выполняется."
    if job.status is JobStatus.SUCCEEDED:
        return False, (
            "Расчёт уже завершён успешно, повтор его не изменит. Для нового расчёта загрузите "
            "новую версию PDF или выберите другие страницы."
        )
    if job.status is JobStatus.CANCELLED:
        return False, "Задание отменено."
    if jobs_service.is_retryable(job):
        return True, None
    code = job.error_code or ""
    return False, _NOT_RETRYABLE_REASONS.get(
        code, f"Отказ {code or 'без кода'} повтором не чинится."
    )


async def list_cad_jobs(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: int | None = None,
    limit: int = 20,
) -> list[Job]:
    """Задания CAD ревизии, новые сверху. Пространство и проект — в самом запросе.

    С `page_index` (с 0) — только задания этой страницы: преобразование, у которого страница
    входит в `params.pages`, и трассы MEP с `payload.page_index`. Фильтр в SQL: иначе при
    массовом прогоне задание листа не попадает в последние `limit` заданий всей ревизии.
    """
    conditions = [
        Job.workspace_id == workspace_id,
        Job.project_id == project_id,
        Job.job_type.in_(CAD_JOB_TYPES),
        Job.payload["revision_id"].astext == str(revision_id),
    ]
    if page_index is not None:
        conditions.append(
            or_(
                and_(
                    Job.job_type == JobType.CAD_PDF_CONVERT,
                    Job.payload["params"]["pages"].contains([page_index]),
                ),
                and_(
                    Job.job_type == JobType.CAD_MEP_ROUTE,
                    Job.payload["page_index"].astext == str(page_index),
                ),
            )
        )
    query = select(Job).where(*conditions).order_by(Job.created_at.desc()).limit(limit)
    return list((await session.execute(query)).scalars().all())


def current_result(job: Job) -> dict[str, Any]:
    """Результат только текущей попытки. Итог прошлой попытки текущим не выдаётся."""
    # Повтор возвращает задание в очередь, а номер попытки растёт только при захвате:
    # у поставленного задания текущего итога нет, итог прошлой попытки — только в истории.
    if job.status is JobStatus.QUEUED:
        return {}
    result = result_of(job)
    return result if result.get("attempt") == job.attempt else {}


def view_folder(page_index: int, view: int) -> str:
    """Каталог вида в артефактах: legacy-номер страницы с 1, вид с 1 (как у runner)."""
    if page_index < 0 or page_index > 998 or view < 0 or view > 99:
        raise ValueError("недопустимый номер страницы или вида")
    return f"views/p{page_index + 1:03d}_v{view:02d}"


# Ограничение для JSON-артефактов, которые сервер разбирает сам: диагностика вида и превью.
MAX_JSON_ARTIFACT_BYTES: Final = 32 * 1024 * 1024
