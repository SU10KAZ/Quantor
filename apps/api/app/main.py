"""Точка входа FastAPI.

Приложение обязано импортироваться без живой БД и хранилища: на этом держатся офлайн-экспорт
OpenAPI и тесты оболочки в CI. Подключения создаются лениво, при первом обращении.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import DBAPIError, OperationalError

from app import API_VERSION
from app.api import health
from app.api.v1.building_frame import qa_router as building_frame_qa_router
from app.api.v1.building_models import qa_router as building_models_qa_router
from app.api.v1.cad import qa_router as cad_qa_router
from app.api.v1.cad_building3d import qa_router as cad_building3d_qa_router
from app.api.v1.cad_clashes import qa_router as cad_clashes_qa_router
from app.api.v1.cad_constructions import qa_router as cad_constructions_qa_router
from app.api.v1.cad_eom import qa_router as cad_eom_qa_router
from app.api.v1.cad_facades import qa_router as cad_facades_qa_router
from app.api.v1.cad_finishes import qa_router as cad_finishes_qa_router
from app.api.v1.cad_floor3d import qa_router as cad_floor3d_qa_router
from app.api.v1.cad_mask_ifc import qa_router as cad_mask_ifc_qa_router
from app.api.v1.cad_mep import qa_router as cad_mep_qa_router
from app.api.v1.cad_model_ifc import qa_router as cad_model_ifc_qa_router
from app.api.v1.cad_monolith import qa_router as cad_monolith_qa_router
from app.api.v1.cad_pipeline import qa_router as cad_pipeline_qa_router
from app.api.v1.cad_queue import qa_router as cad_queue_qa_router
from app.api.v1.cad_remark_threads import qa_router as cad_remark_threads_qa_router
from app.api.v1.cad_risers import qa_router as cad_risers_qa_router
from app.api.v1.cad_roof import qa_router as cad_roof_qa_router
from app.api.v1.cad_sections import qa_router as cad_sections_qa_router
from app.api.v1.cad_site_pins import qa_router as cad_site_pins_qa_router
from app.api.v1.cad_style_profiles import qa_router as cad_style_profiles_qa_router
from app.api.v1.cad_underground import qa_router as cad_underground_qa_router
from app.api.v1.cad_vor import qa_router as cad_vor_qa_router
from app.api.v1.cad_waterproofing import qa_router as cad_waterproofing_qa_router
from app.api.v1.cad_zones import qa_router as cad_zones_qa_router
from app.api.v1.doc_questions import qa_router as doc_questions_qa_router
from app.api.v1.model_sheets import qa_router as model_sheets_qa_router
from app.api.v1.plan_alignments import qa_router as plan_alignments_qa_router
from app.api.v1.router import api_v1_router
from app.api.v1.sheet_passports import qa_router as sheet_passports_qa_router
from app.api.v1.sheet_registers import qa_router as sheet_registers_qa_router
from app.auth.session_cookie import SessionCookieMiddleware
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.core.middleware import JsonBodyLimitMiddleware, RequestContextMiddleware
from app.db.session import dispose_engine
from app.errors import MESSAGES, DomainError, ErrorCode
from app.services import cad_building_prebuild
from app.storage.base import StorageUnavailableError

DESCRIPTION = (
    "API портала автоматизированного подсчёта строительных объёмов: проекты, импорт "
    "распознанных пакетов, просмотрщик документации и ручной обмер с детерминированным "
    "расчётом величин. Вызовов моделей в API нет: AI-геометрия Stage 2B — офлайн-лаборатория."
)


def operation_id(route: APIRoute) -> str:
    """Читаемые имена операций.

    Умолчание FastAPI склеивает путь и метод (`read_meta_api_v1_meta_get`), из-за чего
    сгенерированный TypeScript-клиент получает нечитаемые функции. Имя обработчика уникально
    в пределах приложения и даёт `readMeta`, `liveness`, `readiness`.
    """
    return route.name


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    log = get_logger(__name__)
    log.info("api_startup", environment=settings.environment, api_version=API_VERSION)
    cad_building_prebuild.start(settings)
    try:
        yield
    finally:
        await cad_building_prebuild.stop()
        await dispose_engine()
        log.info("api_shutdown")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(level=settings.log_level, json_output=not settings.is_local)

    app = FastAPI(
        title="Quantor API",
        description=DESCRIPTION,
        version="0.1.0",
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
        lifespan=lifespan,
        generate_unique_id_function=operation_id,
    )

    # Порядок важен: предел тела стоит снаружи, чтобы переросший запрос не доходил
    # до разбора. Middleware выполняются в порядке, обратном добавлению.
    # Самым внутренним: на старте ответа дописывает cookie сеанса при скользящем сроке.
    app.add_middleware(SessionCookieMiddleware, settings=settings)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(JsonBodyLimitMiddleware, max_bytes=settings.max_json_body_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )

    _register_error_handlers(app)

    app.include_router(health.router)
    app.include_router(api_v1_router)
    # PDF -> CAD (ADR-0036): маршруты есть всегда, закрывает их флаг пространства `cad.export`.
    # `/pipeline` раньше `/{job_id}` из cad_qa_router.
    app.include_router(cad_pipeline_qa_router)
    app.include_router(cad_queue_qa_router)
    # Замечания проекта (ADR-0066): `/cad/remarks` раньше `/{job_id}` из cad_qa_router.
    app.include_router(cad_remark_threads_qa_router)
    # Отделка помещений (ADR-0042): `/cad/finishes` раньше `/{job_id}` из cad_qa_router.
    app.include_router(cad_finishes_qa_router)
    # Кровля (ADR-0064): `/cad/roof-templates` тоже раньше `/{job_id}`.
    app.include_router(cad_roof_qa_router)
    # Гидроизоляция (ADR-0072): `/cad/waterproofing-templates` тоже раньше `/{job_id}`.
    app.include_router(cad_waterproofing_qa_router)
    # Подземная гидроизоляция (ADR-0073): `/cad/underground` тоже раньше `/{job_id}`.
    app.include_router(cad_underground_qa_router)
    # Полистовой статус монолита КР: `/cad/monolith/...` раньше `/{job_id}` из cad_qa_router.
    app.include_router(cad_monolith_qa_router)
    # Сохранённая сверка АР и КР и выгрузки для проектировщика (ADR-0080).
    app.include_router(cad_clashes_qa_router)
    app.include_router(cad_qa_router)
    app.include_router(cad_mep_qa_router)
    # ЭОМ и СС этажа (генератор cad_eom) по тому же одобренному виду, что трассы механики.
    app.include_router(cad_eom_qa_router)
    app.include_router(cad_zones_qa_router)
    # Реестр стояков листа по проекту ИОС (ADR-0041).
    app.include_router(cad_risers_qa_router)
    # Разрезы АР: кандидаты уровней и принятая высота для трасс.
    app.include_router(cad_sections_qa_router)
    # Виды фасадов АР: кандидаты и решения человека (ADR-0048).
    app.include_router(cad_facades_qa_router)
    app.include_router(cad_constructions_qa_router)
    # ВОР Заказчика как объект сверки конструкций CAD (ADR-0038 п. 5).
    app.include_router(cad_style_profiles_qa_router)
    app.include_router(cad_vor_qa_router)
    # 3D-вид этажа (ADR-0039).
    app.include_router(cad_floor3d_qa_router)
    # Общий вид здания для 3D (ADR-0039).
    app.include_router(building_models_qa_router)
    app.include_router(model_sheets_qa_router)
    app.include_router(cad_building3d_qa_router)
    # Выгрузка модели «Здания» в IFC (ADR-0071).
    app.include_router(cad_model_ifc_qa_router)
    # Черновик тома КР по маскам в IFC: не принятая модель, свои маршруты.
    app.include_router(cad_mask_ifc_qa_router)
    # Ручная привязка корпуса к площадке (ADR-0052).
    app.include_router(cad_site_pins_qa_router)
    # Паспорт листа (ADR-0043, С1): маршруты закрыты флагом пространства `project.consistency`.
    app.include_router(sheet_passports_qa_router)
    app.include_router(doc_questions_qa_router)
    app.include_router(building_frame_qa_router)
    app.include_router(sheet_registers_qa_router)
    app.include_router(plan_alignments_qa_router)
    return app


def _error_body(
    code: ErrorCode,
    message: str | None = None,
    issue: dict[str, str | int | None] | None = None,
) -> dict[str, dict[str, object]]:
    body: dict[str, object] = {"code": code.value, "message": message or MESSAGES[code]}
    if issue is not None:
        body["issue"] = issue
    return {"detail": body}


# Классы SQLSTATE, при которых база жива, а запрос отвергнут: данные (22), ограничения (23),
# схема и права (42), запрет триггера (P0). Остальное - соединение, ресурсы, остановка -
# недоступность.
_REJECTED_SQLSTATE_CLASSES = frozenset({"22", "23", "42", "P0"})


def _rejected_sqlstate(error: Exception) -> str | None:
    """Код отказа, если база отвергла запрос; `None` - база недоступна.

    Без этого различия ошибка в данных показывалась как «База данных недоступна», и человек
    проверял сервер вместо того, чтобы сообщить об ошибке портала.
    """
    if not isinstance(error, DBAPIError):
        return None
    sqlstate = getattr(error.orig, "sqlstate", None)
    if isinstance(sqlstate, str) and sqlstate[:2] in _REJECTED_SQLSTATE_CLASSES:
        return sqlstate
    return None


def _register_error_handlers(app: FastAPI) -> None:
    """Наружу уходит стабильный код ошибки, подробности остаются в логах.

    Без этих обработчиков нарушенный инвариант задания и упавшая база превращаются
    в безликий 500, по которому невозможно ни объяснить пользователю причину,
    ни отличить поломку инфраструктуры от ошибки в данных.
    """
    log = get_logger(__name__)

    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, error: DomainError) -> JSONResponse:
        log.warning("domain_error", code=error.code.value)
        return JSONResponse(
            status_code=error.status_code,
            content=_error_body(error.code, error.detail, error.issue),
        )

    # ConnectionError нужен отдельно: отказ в соединении с базой приходит как обычная
    # ошибка сокета и SQLAlchemy её не оборачивает.
    @app.exception_handler(ConnectionError)
    @app.exception_handler(OperationalError)
    @app.exception_handler(DBAPIError)
    async def _database_error(_: Request, error: Exception) -> JSONResponse:
        sqlstate = _rejected_sqlstate(error)
        if sqlstate is not None:
            # Текст ошибки базы содержит значения строк: в лог идёт только код.
            log.error("database_rejected", error_type=type(error).__name__, sqlstate=sqlstate)
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content=_error_body(ErrorCode.DATABASE_REJECTED),
            )
        log.error("database_unavailable", error_type=type(error).__name__)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=_error_body(ErrorCode.DATABASE_UNAVAILABLE),
        )

    @app.exception_handler(StorageUnavailableError)
    async def _storage_error(_: Request, error: StorageUnavailableError) -> JSONResponse:
        log.error("storage_unavailable", error_type=type(error).__name__)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=_error_body(ErrorCode.STORAGE_UNAVAILABLE),
        )


app = create_app()
