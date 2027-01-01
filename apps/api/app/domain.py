"""Перечисления предметной области.

Хранятся как строки с CHECK-ограничением, а не как нативные типы PostgreSQL: добавить значение
в молодую схему приходится часто, и ALTER TYPE в миграциях этому только мешает.
"""

from __future__ import annotations

from enum import StrEnum


class WorkspaceStatus(StrEnum):
    """Состояние рабочего пространства.

    Приостановленное пространство остаётся в базе со всеми данными: удаление арендатора —
    отдельная операция с другими последствиями, и путать её с временным отключением нельзя.
    """

    ACTIVE = "active"
    SUSPENDED = "suspended"


class UserKind(StrEnum):
    """Человек или машина.

    Различие не косметическое: у машинной личности нет сессии в браузере, к ней неприменима
    политика второго фактора, и в журнале аудита её действия читаются иначе.
    """

    HUMAN = "human"
    SERVICE = "service"


class Role(StrEnum):
    """Роль — именованный набор разрешений, а не проверяемая сущность.

    Бизнес-код спрашивает разрешение (`Permission`), а не имя роли: состав набора меняется
    в одном месте, а не по всем обработчикам. Соответствие описано в `app/auth/permissions.py`.

    `PLATFORM_ADMIN` и `SERVICE` относятся к платформе и живут на самой личности; остальные
    выдаются членством в конкретном рабочем пространстве.
    """

    PLATFORM_ADMIN = "platform_admin"
    WORKSPACE_ADMIN = "workspace_admin"
    ENGINEER = "engineer"
    REVIEWER = "reviewer"
    VIEWER = "viewer"
    SERVICE = "service"


class ApprovalStatus(StrEnum):
    """Допуск личности к порталу (ADR-0031).

    Самостоятельная регистрация заводит заявку, а не доступ: войти можно только после
    одобрения администратором платформы. Отклонённая заявка остаётся строкой — повторная
    регистрация на тот же адрес не должна тихо превращаться в новую заявку.
    """

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


# Роли платформенного уровня. Ограничение в базе не даёт положить их в членство: иначе
# администратором платформы стал бы любой, кто может добавить себе строку в своём же
# пространстве.
PLATFORM_ROLES: frozenset[Role] = frozenset({Role.PLATFORM_ADMIN, Role.SERVICE})

# Роли, выдаваемые членством. Дополнение к платформенным, а не отдельный список: новая роль
# попадает ровно в одну группу и забыть её нельзя.
WORKSPACE_ROLES: frozenset[Role] = frozenset(Role) - PLATFORM_ROLES


class OverrideScope(StrEnum):
    """Уровень, на котором переопределяется настройка или флаг.

    `PROJECT` объявлен, но ни одной настройке пока не разрешён: контракт готов к
    расширению, а выдавать несуществующий уровень за работающий нельзя. Тест следит,
    чтобы уровень не появился в определениях раньше, чем в коде, который его читает.
    """

    SYSTEM = "system"
    WORKSPACE = "workspace"
    PROJECT = "project"


class ValueSource(StrEnum):
    """Откуда взялось действующее значение настройки или флага.

    Показывается администратору вместе со значением: «включено» без ответа на вопрос
    «кем и где» — это половина сведений, по которой ничего не починить.
    """

    DEFAULT = "default"
    SYSTEM = "system"
    WORKSPACE = "workspace"
    DEPLOYMENT = "deployment"


class AuditResult(StrEnum):
    """Чем закончилось действие.

    Отказ записывается наравне с успехом: попытка сделать то, на что нет прав, —
    это ровно то событие, ради которого журнал и заводят.
    """

    SUCCESS = "success"
    FAILURE = "failure"
    DENIED = "denied"


class AuditAction(StrEnum):
    """Словарь действий журнала.

    В базе — обычная строка, а не CHECK: набор пополняется каждый этап, и миграция
    на каждое новое действие была бы трением без выигрыша. Соответствие значений этому
    перечислению проверяется тестом.
    """

    LOGIN_SUCCEEDED = "login_succeeded"
    LOGIN_FAILED = "login_failed"
    LOGOUT = "logout"
    SESSION_REVOKED = "session_revoked"
    CREDENTIAL_CHANGED = "credential_changed"

    USER_REGISTERED = "user_registered"
    USER_APPROVED = "user_approved"
    USER_REJECTED = "user_rejected"
    USER_DISABLED = "user_disabled"
    USER_ENABLED = "user_enabled"
    USER_MEMBERSHIP_SET = "user_membership_set"
    USER_CREDENTIAL_RESET = "user_credential_reset"

    SETTING_OVERRIDE_SET = "setting_override_set"
    SETTING_OVERRIDE_DELETED = "setting_override_deleted"

    FEATURE_FLAG_OVERRIDE_SET = "feature_flag_override_set"
    FEATURE_FLAG_OVERRIDE_DELETED = "feature_flag_override_deleted"

    TENDERHUB_CONNECTION_TESTED = "tenderhub_connection_tested"
    TENDERHUB_PROJECT_REBOUND = "tenderhub_project_rebound"
    TENDERHUB_PROJECT_UNLINKED = "tenderhub_project_unlinked"

    TAKEOFF_ITEM_CREATED = "takeoff_item_created"
    TAKEOFF_ITEM_UPDATED = "takeoff_item_updated"
    TAKEOFF_ITEM_ARCHIVED = "takeoff_item_archived"
    MEASUREMENT_CREATED = "measurement_created"
    MEASUREMENT_UPDATED = "measurement_updated"
    MEASUREMENT_DELETED = "measurement_deleted"
    MEASUREMENT_BATCH_CREATED = "measurement_batch_created"
    CAD_ZONE_CREATED = "cad_zone_created"
    CAD_ZONE_RESHAPED = "cad_zone_reshaped"
    CAD_ZONE_DELETED = "cad_zone_deleted"
    SCALE_CALIBRATION_CREATED = "scale_calibration_created"
    SCALE_CALIBRATION_DEFAULT_SET = "scale_calibration_default_set"
    SCALE_CALIBRATION_VERIFIED = "scale_calibration_verified"

    CALC_SOURCE_CREATED = "calc_source_created"
    CALC_FACT_CREATED = "calc_fact_created"
    CALC_FACT_REVIEWED = "calc_fact_reviewed"
    CALC_FACT_WITHDRAWN = "calc_fact_withdrawn"
    CALC_CONFLICT_DECIDED = "calc_conflict_decided"
    CALC_INSPECTION_COMPLETED = "calc_inspection_completed"
    CALC_RULE_CREATED = "calc_rule_created"
    CALC_RULE_DRAFT_UPDATED = "calc_rule_draft_updated"
    CALC_RULE_VERSION_CREATED = "calc_rule_version_created"
    CALC_RULE_APPROVED = "calc_rule_approved"
    CALC_RULE_REJECTED = "calc_rule_rejected"
    CALC_RULE_DEPRECATED = "calc_rule_deprecated"
    CALC_RUN_CREATED = "calc_run_created"
    CALC_SYNTHESIS_RUN_CREATED = "calc_synthesis_run_created"
    CALC_SYNTHESIS_DECIDED = "calc_synthesis_decided"
    CALC_PASSPORT_CREATED = "calc_passport_created"

    TENDER_VERSION_CREATED = "tender_version_created"
    TENDER_VERSION_UPDATED = "tender_version_updated"
    TENDER_VERSION_DELETED = "tender_version_deleted"
    TENDER_VERSION_DOCUMENT_SET = "tender_version_document_set"
    TENDER_VERSION_DOCUMENT_REMOVED = "tender_version_document_removed"
    TENDER_VERSION_FROZEN = "tender_version_frozen"
    MODEL_VERSION_COMMITTED = "model_version_committed"
    MODEL_VERSION_APPROVED = "model_version_approved"
    MODEL_VERSION_DELETED = "model_version_deleted"

    API_ACCESS_CREATED = "api_token_created"
    API_ACCESS_REVOKED = "api_token_revoked"
    TENDER_BASE_RELEASED = "tender_base_released"
    TENDER_BASE_REVOKED = "tender_base_revoked"
    TENDER_CALC_UPLOADED = "tender_calc_uploaded"
    TENDER_CALC_WITHDRAWN = "tender_calc_withdrawn"

    JOB_RETRIED = "job_retried"
    JOB_CANCELLED = "job_cancelled"

    PERMISSION_DENIED = "permission_denied"


class ProjectStatus(StrEnum):
    """Жизненный цикл проекта. Ход импорта сюда не пишется — он живёт в Job и ревизиях."""

    ACTIVE = "active"
    ARCHIVED = "archived"


class TenderVersionStatus(StrEnum):
    """Состояние версии тендера (ADR-0035): черновик собирается, замороженная неизменна."""

    DRAFT = "draft"
    FROZEN = "frozen"


class ModelVersionStatus(StrEnum):
    """Версия модели здания (ADR-0053): загрузка, кандидат, утверждена, заменена."""

    UPLOADING = "uploading"
    CANDIDATE = "candidate"
    APPROVED = "approved"
    SUPERSEDED = "superseded"


class ProjectSource(StrEnum):
    """Откуда взялся проект.

    Нужен, чтобы отличить заведённый руками проект от подтянутого из внешней системы:
    у второго есть чужой идентификатор, и повторно создавать его нельзя.
    """

    MANUAL = "manual"
    TENDERHUB = "tenderhub"


class DocumentKind(StrEnum):
    """Природа документа. BIM-форматы принимаются на хранение, но не разбираются."""

    PDF = "pdf"
    RECOGNIZED_PACKAGE = "recognized_package"
    REVIT = "revit"
    NAVISWORKS = "navisworks"
    IFC = "ifc"
    OTHER = "other"


class ProcessingStatus(StrEnum):
    """Состояние обработки конкретной ревизии.

    Единственное изменяемое поле ревизии: описывает не файл, а ход работы над ним.
    """

    PENDING = "pending"
    UNPROCESSED = "unprocessed"
    PROCESSOR_UNAVAILABLE = "processor_unavailable"
    IMPORTING = "importing"
    READY = "ready"
    FAILED = "failed"


class ArtifactKind(StrEnum):
    """Роль файла внутри распознанного пакета."""

    BLOCKS_JSON = "blocks_json"
    RESULTS_MD = "results_md"
    RESULTS_HTML = "results_html"
    PACKAGE_ZIP = "package_zip"
    OTHER = "other"


class RegionShape(StrEnum):
    RECTANGLE = "rectangle"
    POLYGON = "polygon"


class GeometryType(StrEnum):
    """Что именно измеряют."""

    COUNT = "count"
    LINE = "line"
    POLYLINE = "polyline"
    POLYGON = "polygon"


class MeasurementSource(StrEnum):
    """Кто создал геометрию. Влияет на порядок проверки, а не на саму величину."""

    MANUAL = "manual"
    AI = "ai"
    IMPORTED = "imported"


class ScaleSource(StrEnum):
    """Откуда взялся масштаб чертежа.

    На Stage 2A публичный API создаёт только `manual`. Остальные объявлены как контракт,
    но записать их через эндпоинт нельзя: иначе ручную калибровку можно было бы выдать
    за автоматически подтверждённую (ADR-0018).
    """

    MANUAL = "manual"
    DETECTED_DIMENSION = "detected_dimension"
    IMPORTED = "imported"


class QuantityUnit(StrEnum):
    """Единица показа величины.

    Выводится из типа геометрии и проверяется базой: хранить её отдельно и позволить
    разойтись с типом — значит однажды показать площадь в метрах (ADR-0019).
    """

    PCS = "pcs"
    M = "m"
    M2 = "m2"


# Единственное соответствие типа геометрии и единицы. Второго списка нет намеренно:
# два перечня одного и того же расходятся при первой же правке.
UNIT_BY_GEOMETRY: dict[GeometryType, QuantityUnit] = {
    GeometryType.COUNT: QuantityUnit.PCS,
    GeometryType.LINE: QuantityUnit.M,
    GeometryType.POLYLINE: QuantityUnit.M,
    GeometryType.POLYGON: QuantityUnit.M2,
}

# Сколько точек имеет смысл у каждого типа. Многоугольник из двух точек не имеет площади.
MIN_POINTS_BY_GEOMETRY: dict[GeometryType, int] = {
    GeometryType.COUNT: 1,
    GeometryType.LINE: 2,
    GeometryType.POLYLINE: 2,
    GeometryType.POLYGON: 3,
}

# Типы с фиксированным числом точек: у них верхняя граница совпадает с нижней.
EXACT_POINTS_BY_GEOMETRY: dict[GeometryType, int] = {
    GeometryType.COUNT: 1,
    GeometryType.LINE: 2,
}


class QuantityState(StrEnum):
    """Состояние величины.

    `unavailable` — не ошибка и не ноль: геометрия есть, а основания для перевода в метры
    нет. Показать вместо этого ноль значило бы соврать в смете: строка с нулём выглядит
    посчитанной, строка с прочерком видна сразу.
    """

    READY = "ready"
    UNAVAILABLE_NO_SCALE = "unavailable_no_scale"
    UNAVAILABLE_NO_GEOMETRY = "unavailable_no_geometry"
    # Контур недействителен: самопересечение, нулевое ребро, отверстие вне контура (ADR-0026).
    # Не ноль и не «нет масштаба»: величина есть у правильной фигуры, а эта фигура неправильна.
    INVALID_GEOMETRY = "invalid_geometry"


class GeometryIssueCode(StrEnum):
    """Почему контур не годится для площади (ADR-0026).

    Коды стабильны: по ним объясняет интерфейс и по ним же проверяются тесты.
    """

    TOO_FEW_VERTICES = "too_few_vertices"
    DUPLICATE_VERTEX = "duplicate_vertex"
    DEGENERATE_RING = "degenerate_ring"
    SELF_INTERSECTION = "self_intersection"
    RING_INTERSECTION = "ring_intersection"
    HOLE_OUTSIDE_OUTER = "hole_outside_outer"
    HOLE_INSIDE_HOLE = "hole_inside_hole"
    TOO_COMPLEX = "too_complex"


# Верхние границы геометрии. Живут здесь, а не в сервисе, потому что граница API обязана
# отвергать переросший запрос **до** разбора: многоугольник в сто тысяч вершин, дошедший
# до проверки в сервисе, уже оплачен памятью и временем.
#
# Числа с запасом к наблюдаемому: контур этажа на архитектурном плане — это сотни вершин,
# а не тысячи; счётные метки ставят десятками за подход.
MAX_MEASUREMENT_POINTS = 10_000
MAX_MEASUREMENT_BATCH = 200
# Отверстия многоугольника (ADR-0026). Предел числа колец и **суммы** их вершин: без второго
# двести отверстий по десять тысяч вершин прошли бы каждое своё ограничение.
MAX_POLYGON_HOLES = 200
MAX_HOLE_POINTS_TOTAL = 10_000
# Пара координат — ровно две. Без этого предела одна «точка» из миллиона чисел пролезла бы
# сквозь ограничение на число точек.
COORDINATES_PER_POINT = 2


class ScaleScopeKind(StrEnum):
    """На что распространяется калибровка.

    Лист с планом 1:100 и узлом 1:20 — обычное дело, поэтому `region` объявлен сразу.
    На Stage 2A создаётся только `sheet`, но схема локальный масштаб не запрещает:
    модель, исходящая из одного масштаба на лист, не пережила бы первый же такой чертёж.
    """

    SHEET = "sheet"
    REGION = "region"


class LengthUnit(StrEnum):
    """Единица, в которой человек вводит известный размер.

    Внутренний канон — миллиметр: именно в нём проставлены размеры на строительных
    чертежах. Введённое значение сохраняется вместе с единицей — как доказательство
    того, что именно набрал человек.
    """

    MM = "mm"
    CM = "cm"
    M = "m"

    @property
    def to_mm(self) -> int:
        return {LengthUnit.MM: 1, LengthUnit.CM: 10, LengthUnit.M: 1000}[self]


class VerificationState(StrEnum):
    """Состояние проверки человеком."""

    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    DISPUTED = "disputed"


class JobType(StrEnum):
    """Типы заданий.

    Реальны legacy_import и pdf_geometry_extract. Остальные объявлены как контракт и
    не исполняются.
    """

    LEGACY_IMPORT = "legacy_import"
    # Каноническая геометрия страниц PDF (ADR-0016). Ставится и после обычной загрузки PDF,
    # и после импорта пакета: это не распознавание, а чтение размеров страницы.
    PDF_GEOMETRY_EXTRACT = "pdf_geometry_extract"
    # PDF -> DXF отдельным движком в отдельном исполнителе (QA-контур, app/cad_worker). Основной
    # исполнитель этот тип не берёт: в его реестре обработчика нет.
    CAD_PDF_CONVERT = "cad_pdf_convert"
    # Трассы механики по одобренному виду результата CAD (ADR-0036 п. 8): генератор tools/cad_mep
    # подпроцессом в том же cad-worker. Основной исполнитель этот тип не берёт.
    CAD_MEP_ROUTE = "cad_mep_route"
    # Конструкции кладки и монолита по DXF вида (ADR-0038): скрипт tools/cad_walls подпроцессом
    # в том же cad-worker. Основной исполнитель этот тип не берёт.
    CAD_WALLS = "cad_walls"
    CAD_OUTLINE_REVIEW = "cad_outline_review"
    # ИИ-проверка вида обводки моделью Claude (CLI на kg_claude), находки - замечания CAD.
    CAD_AI_REVIEW = "cad_ai_review"
    # Сопоставление позиций ВОР Заказчика с объектами Quantor моделью Claude (CLI на kg_claude):
    # предложения связей, количества модели не даются и не принимаются.
    CAD_AI_VOR_MAP = "cad_ai_vor_map"
    # 3D DXF этажа для AutoCAD по модели 3D-вида (ADR-0036 п. 6, ADR-0039): скрипт
    # tools/cad_walls/run_floor3d_dxf.py подпроцессом в том же cad-worker. Основной исполнитель
    # этот тип не берёт.
    CAD_FLOOR3D_DXF = "cad_floor3d_dxf"
    # Автоматическая разметка зон квартир по DXF вида (ADR-0036): CLI tools/cad_mep/run_zones.py
    # подпроцессом в том же cad-worker; результат пишется зонами листа через сервис зон. Основной
    # исполнитель этот тип не берёт.
    CAD_ZONES = "cad_zones"
    # Уровни по разрезам АР (кандидаты высот «чистый пол - низ плиты»): CLI cad_mep/run_sections.py
    # подпроцессом в том же cad-worker по исходному PDF ревизии; результат - кандидаты
    # `cad_section_levels`, принимает человек. Основной исполнитель этот тип не берёт.
    CAD_SECTIONS = "cad_sections"
    # Виды фасадов АР по векторам и тексту PDF (ADR-0048): генератор cad_facades из репозитория
    # движка подпроцессом в cad-worker по исходному PDF ревизии; результат - кандидаты
    # `cad_facade_views`, принимает человек. Основной исполнитель этот тип не берёт.
    CAD_FACADES = "cad_facades"
    # Монолит КР по исходному PDF ревизии: генератор cad_monolith из репозитория движка
    # подпроцессом в cad-worker; результат - полистовые маски в MinIO и строки
    # `cad_monolith_sheets`. Основной исполнитель этот тип не берёт.
    CAD_MONOLITH = "cad_monolith"
    # Предпросмотр профиля оформления тома по образцам человека (ADR-0049): скрипт движка
    # `style_samples.py` через runner `style` подпроцессом в cad-worker по исходному PDF ревизии;
    # результат - в payload задания, профиль появляется только после принятия человеком.
    # Основной исполнитель этот тип не берёт.
    CAD_STYLE_PREVIEW = "cad_style_preview"
    # ЭОМ и СС этажа по одобренному виду (тот же вид и уровни, что у трасс механики): генератор
    # cad_eom из репозитория движка подпроцессом в cad-worker. Основной исполнитель его не берёт.
    CAD_EOM_ROUTE = "cad_eom_route"
    # Модель здания из загруженных IFC проекта (ADR-0053): генератор cad_model из репозитория
    # движка подпроцессом в cad-worker; результат - версия модели (кандидат), её утверждает человек.
    MODEL_IFC_IMPORT = "model_ifc_import"
    # Паспорт листа по текстовому слою PDF проекта (ADR-0043, С1): разбор pypdf в основном
    # исполнителе, результат - кандидаты `sheet_passports`; подтверждает человек.
    SHEET_PASSPORT_EXTRACT = "sheet_passport_extract"
    # Поиск ответов на вопросы к документации по тексту страниц PDF (ADR-0043, шаг 2, В3): шаблоны
    # каталога consistency.doc_questions.v1 в основном исполнителе, результат - кандидаты
    # `doc_question_candidates`; ответом их делает человек. Числа модель не выдаёт.
    DOC_QUESTIONS_SEARCH = "doc_questions_search"
    # Ведомости листов по тексту страниц PDF (ADR-0043, С2, «ведомость ↔ листы»): разбор таблицы
    # ведомости в основном исполнителе, результат - кандидаты `sheet_registers`; подтверждает
    # человек.
    SHEET_REGISTER_EXTRACT = "sheet_register_extract"
    # Совмещение планов с уровнем по осям CAD (ADR-0043, С3): основной исполнитель читает walls.json
    # и кадр вида, результат - кандидаты `plan_alignments`; подтверждает человек.
    PLAN_ALIGN = "plan_align"
    # После сборки общей сетки основной исполнитель выпускает базу объекта для TENDER.
    TENDER_BASE_RELEASE = "tender_base_release"
    # «Объёмы» на главной проекта (ADR-0067): основной исполнитель читает итоги CAD всех листов и
    # решения человека и сохраняет свод в объектное хранилище. Без модели, OCR и растра.
    PROJECT_VOLUMES = "project_volumes"
    # Модель «Здания» в IFC (ADR-0071): основной исполнитель пишет файл текстом STEP по видам,
    # одобренным человеком, и кладёт его в объектное хранилище. Модель не меняется.
    CAD_MODEL_IFC = "cad_model_ifc"
    # Отчёт «АР и КР» (ADR-0074): основной исполнитель сравнивает монолит АР и КР по этажам и
    # сохраняет отчёт в объектное хранилище. Без модели; итоги обмера, ВОР и 3D не меняются.
    CAD_MONOLITH_SOURCE = "cad_monolith_source"
    # Черновик одного тома КР по маскам в IFC, «предварительно, не принято»: отдельно от принятой
    # модели, со своими маршрутами и ключом файла.
    CAD_MASK_IFC = "cad_mask_ifc"
    # Проверка готовой выгрузки «Здания» отдельным процессом в cad-worker.
    CAD_IFC_VERIFY = "cad_ifc_verify"


# Приоритет захвата заданий (ранг: меньше - раньше). Короткие дочерние CAD-задания (секунды-минута)
# не должны стоять за длинными преобразованиями листов: порядок захвата -
# `(ранг, available_at, created_at)`, внутри ранга по-прежнему FIFO. Схема таблицы не меняется:
# ранг вычисляется из `job_type` на лету (`jobs.CLAIM_SQL`, `cad_queue`).
URGENT_JOB_TYPES: frozenset[JobType] = frozenset(
    {
        JobType.CAD_WALLS,
        JobType.CAD_ZONES,
        JobType.CAD_SECTIONS,
        JobType.CAD_FACADES,
        JobType.CAD_MONOLITH,
        JobType.CAD_EOM_ROUTE,
        JobType.CAD_MEP_ROUTE,
        JobType.CAD_FLOOR3D_DXF,
        JobType.CAD_STYLE_PREVIEW,
    }
)  # ранг 0
HEAVY_JOB_TYPES: frozenset[JobType] = frozenset(
    {
        JobType.CAD_PDF_CONVERT,
        JobType.CAD_AI_REVIEW,
        JobType.CAD_OUTLINE_REVIEW,
        JobType.CAD_AI_VOR_MAP,
        JobType.MODEL_IFC_IMPORT,
        JobType.CAD_IFC_VERIFY,
    }
)  # ранг 2; все прочие типы - ранг 1
# Метка автозапуска: тома КР и листы АР ждут позади ручных запусков.
# Верхний уровень payload, а не `params`: ключ идемпотентности и хеш параметров от неё не зависят.
AUTO_START_KEY = "auto_start"


def job_claim_rank(job_type: str, *, auto_start: bool = False) -> int:
    """Ранг: 0 - срочное, 1 - обычное, 2 - тяжёлое, далее автозапуск КР (3) и листов (4)."""
    if auto_start and job_type == JobType.CAD_MONOLITH:
        return 3
    if job_type in URGENT_JOB_TYPES:
        return 0
    if job_type in HEAVY_JOB_TYPES:
        return 4 if auto_start else 2
    return 1


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED)


class JobScope(StrEnum):
    """Кому принадлежит задание.

    Это словарь контракта, а не колонка: область выводится из пары `workspace_id`/`project_id`
    у `Job`. Отдельная колонка была бы производной от той же пары и однажды разошлась бы с ней.

    `system` — обслуживание установки. Такое задание не видно ни одному рабочему пространству
    и доступно только через административный контур.
    """

    SYSTEM = "system"
    WORKSPACE = "workspace"
    PROJECT = "project"


class GeometryStatus(StrEnum):
    """Состояние извлечения канонической геометрии страниц ревизии.

    Относится ко всей ревизии, а не к отдельной странице: если число страниц в PDF не
    совпало с числом листов, доверять нельзя ни одной. Частично извлечённой геометрии не
    бывает (ADR-0016).

    Отдельно от `ProcessingStatus`: тот описывает распознавание — у PDF он `unprocessed`,
    пока к ревизии не прикреплён распознанный пакет, и `ready` после (ADR-0037). Одно поле
    на два независимых процесса означало бы, что успех одного стирает отказ другого.
    """

    # Ревизия не PDF: извлекать нечего, и это не отказ.
    NOT_APPLICABLE = "not_applicable"
    PENDING = "pending"
    EXTRACTING = "extracting"
    READY = "ready"
    FAILED = "failed"


# Пространство координат распознанного пакета. Канон описан в ADR-0008.
COORDINATE_SPACE_NORMALIZED_TOP_LEFT = "normalized_page_top_left"

# Пространство канонической геометрии страницы PDF (ADR-0016).
#
# Точка PDF (1/72 дюйма), начало в левом верхнем углу, поворот страницы **уже учтён**
# в отображаемых размерах. Поэтому перевод из нормализованных координат — умножение,
# без повторного поворота.
COORDINATE_SPACE_PDF_DISPLAY_POINTS_TOP_LEFT = "pdf_display_points_top_left"
