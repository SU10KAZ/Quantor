"""Безопасные коды ошибок.

Наружу уходит стабильный код и короткое сообщение на русском; подробности остаются в логах.
Код — часть контракта: интерфейс опирается на него, а не на текст сообщения.
"""

from __future__ import annotations

from enum import StrEnum

from fastapi import HTTPException, status


class ErrorCode(StrEnum):
    NOT_FOUND = "NOT_FOUND"
    VALIDATION_FAILED = "VALIDATION_FAILED"

    # --- вход и права ---
    UNAUTHENTICATED = "UNAUTHENTICATED"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    CREDENTIAL_INVALID = "CREDENTIAL_INVALID"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    CSRF_FAILED = "CSRF_FAILED"
    WORKSPACE_FORBIDDEN = "WORKSPACE_FORBIDDEN"
    WORKSPACE_NOT_FOUND = "WORKSPACE_NOT_FOUND"
    MEMBERSHIP_EXISTS = "MEMBERSHIP_EXISTS"
    LAST_ADMIN_REMOVAL = "LAST_ADMIN_REMOVAL"

    # --- локальный вход ---
    ACCOUNT_PENDING = "ACCOUNT_PENDING"
    ACCOUNT_REJECTED = "ACCOUNT_REJECTED"
    ACCOUNT_DISABLED = "ACCOUNT_DISABLED"
    TOO_MANY_ATTEMPTS = "TOO_MANY_ATTEMPTS"
    CREDENTIAL_TOO_WEAK = "CREDENTIAL_TOO_WEAK"
    USER_STATE_INVALID = "USER_STATE_INVALID"
    USER_SELF_ACTION = "USER_SELF_ACTION"

    # --- контур управления ---
    SETTING_UNKNOWN = "SETTING_UNKNOWN"
    SETTING_VALUE_INVALID = "SETTING_VALUE_INVALID"
    SETTING_SCOPE_INVALID = "SETTING_SCOPE_INVALID"
    FLAG_UNKNOWN = "FLAG_UNKNOWN"
    FLAG_NOT_EDITABLE = "FLAG_NOT_EDITABLE"
    FLAG_SCOPE_INVALID = "FLAG_SCOPE_INVALID"
    FEATURE_DISABLED = "FEATURE_DISABLED"
    TENDERHUB_BINDING_CONFLICT = "TENDERHUB_BINDING_CONFLICT"
    TENDERHUB_BINDING_IMMUTABLE = "TENDERHUB_BINDING_IMMUTABLE"

    # --- провайдер личности ---
    AUTH_NOT_CONFIGURED = "AUTH_NOT_CONFIGURED"
    OIDC_STATE_INVALID = "OIDC_STATE_INVALID"
    OIDC_DISCOVERY_FAILED = "OIDC_DISCOVERY_FAILED"
    OIDC_EXCHANGE_FAILED = "OIDC_EXCHANGE_FAILED"

    # --- приём файлов ---
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    MIME_MISMATCH = "MIME_MISMATCH"
    UPLOAD_TOO_LARGE = "UPLOAD_TOO_LARGE"
    EMPTY_FILE = "EMPTY_FILE"
    CORRUPT_ARCHIVE = "CORRUPT_ARCHIVE"

    # --- импорт распознанного пакета ---
    ARCHIVE_UNSAFE_PATH = "ARCHIVE_UNSAFE_PATH"
    ARCHIVE_LIMIT_EXCEEDED = "ARCHIVE_LIMIT_EXCEEDED"
    LEGACY_PDF_MISSING = "LEGACY_PDF_MISSING"
    LEGACY_BLOCKS_INVALID = "LEGACY_BLOCKS_INVALID"
    LEGACY_SCHEMA_UNSUPPORTED = "LEGACY_SCHEMA_UNSUPPORTED"
    IMPORT_FAILED = "IMPORT_FAILED"

    # --- каноническая геометрия страницы PDF (ADR-0016) ---
    GEOMETRY_NOT_READY = "GEOMETRY_NOT_READY"
    PDF_UNREADABLE = "PDF_UNREADABLE"
    PDF_ENCRYPTED = "PDF_ENCRYPTED"
    PDF_PAGE_COUNT_MISMATCH = "PDF_PAGE_COUNT_MISMATCH"
    PDF_PAGE_GEOMETRY_INVALID = "PDF_PAGE_GEOMETRY_INVALID"
    GEOMETRY_EXTRACT_FAILED = "GEOMETRY_EXTRACT_FAILED"
    # Паспорт листа (ADR-0043): задание разбора комплекта не удалось выполнить.
    SHEET_PASSPORT_EXTRACT_FAILED = "SHEET_PASSPORT_EXTRACT_FAILED"
    # Вопросы к документации: задание поиска ответов не удалось выполнить.
    DOC_QUESTIONS_SEARCH_FAILED = "DOC_QUESTIONS_SEARCH_FAILED"
    # Ведомости листов: задание разбора ведомостей не удалось выполнить.
    SHEET_REGISTER_EXTRACT_FAILED = "SHEET_REGISTER_EXTRACT_FAILED"
    # Совмещение планов: задание совмещения не удалось выполнить.
    PLAN_ALIGN_FAILED = "PLAN_ALIGN_FAILED"
    PROJECT_VOLUMES_FAILED = "PROJECT_VOLUMES_FAILED"
    CAD_MODEL_IFC_FAILED = "CAD_MODEL_IFC_FAILED"
    CAD_MODEL_IFC_EMPTY = "CAD_MODEL_IFC_EMPTY"
    CAD_MONOLITH_SOURCE_FAILED = "CAD_MONOLITH_SOURCE_FAILED"

    # --- калибровка масштаба (ADR-0018) ---
    SCALE_GEOMETRY_REQUIRED = "SCALE_GEOMETRY_REQUIRED"
    SCALE_SEGMENT_TOO_SHORT = "SCALE_SEGMENT_TOO_SHORT"

    # --- ручной обмер (ADR-0019) ---
    MEASUREMENT_VERSION_CONFLICT = "MEASUREMENT_VERSION_CONFLICT"
    # Имя строки обмера уникально в проекте. Без своего кода нарушение уникальности уходило
    # наружу отказом базы (503): пользователь читал «база недоступна» там, где занято имя.
    TAKEOFF_NAME_TAKEN = "TAKEOFF_NAME_TAKEN"
    # Контур не годится для площади: самопересечение, нулевое ребро, отверстие вне контура
    # (ADR-0026). Отдельный код, а не VALIDATION_FAILED: интерфейсу нужно показать, что именно
    # не так с фигурой, а не «данные некорректны».
    GEOMETRY_INVALID = "GEOMETRY_INVALID"

    # --- расчётный контур: реестр фактов (ADR-0030) ---
    CALC_FACT_TYPE_UNKNOWN = "CALC_FACT_TYPE_UNKNOWN"
    CALC_SUBJECT_INVALID = "CALC_SUBJECT_INVALID"
    CALC_VALUE_INVALID = "CALC_VALUE_INVALID"
    CALC_UNIT_MISMATCH = "CALC_UNIT_MISMATCH"
    # Метод получения есть, но пишет его не человек: «вычислено» без запуска расчёта или
    # «измерено» без обмера было бы подделкой происхождения.
    CALC_METHOD_NOT_AVAILABLE = "CALC_METHOD_NOT_AVAILABLE"
    CALC_EVIDENCE_REQUIRED = "CALC_EVIDENCE_REQUIRED"
    CALC_EVIDENCE_INVALID = "CALC_EVIDENCE_INVALID"
    # Источник не годится для факта: ручной ввод от имени документа, количество из ВОР
    # Заказчика. ВОР — объект сверки, а не эталон.
    CALC_SOURCE_NOT_ALLOWED = "CALC_SOURCE_NOT_ALLOWED"
    CALC_FACT_NOT_ACTIVE = "CALC_FACT_NOT_ACTIVE"
    # Проверяющий подтверждает, но не вносит: своё утверждение автор не подтверждает и не отклоняет.
    CALC_FACT_SELF_REVIEW = "CALC_FACT_SELF_REVIEW"
    CALC_DECISION_INVALID = "CALC_DECISION_INVALID"
    CALC_CONFLICT_CLOSED = "CALC_CONFLICT_CLOSED"
    CALC_DOCUMENT_NOT_RECOGNIZED = "CALC_DOCUMENT_NOT_RECOGNIZED"
    CALC_REVISION_NOT_LATEST = "CALC_REVISION_NOT_LATEST"

    # --- расчётный контур: реестр правил (ADR-0030, PROMPT 03) ---
    CALC_RULE_KEY_TAKEN = "CALC_RULE_KEY_TAKEN"
    CALC_RULE_CONTENT_INVALID = "CALC_RULE_CONTENT_INVALID"
    # Утверждённая версия неизменна: правка — только новой версией.
    CALC_RULE_NOT_DRAFT = "CALC_RULE_NOT_DRAFT"
    CALC_RULE_DRAFT_EXISTS = "CALC_RULE_DRAFT_EXISTS"
    CALC_RULE_TRANSITION_INVALID = "CALC_RULE_TRANSITION_INVALID"
    CALC_RULE_APPROVAL_BLOCKED = "CALC_RULE_APPROVAL_BLOCKED"
    # Версию утверждает не её автор и не последний редактор: инженерная проверка — второй человек.
    CALC_RULE_SELF_APPROVAL = "CALC_RULE_SELF_APPROVAL"
    CALC_LEGACY_OUT_OF_SCOPE = "CALC_LEGACY_OUT_OF_SCOPE"

    # --- расчётный контур: расчётное ядро (ADR-0030, PROMPT 04) ---
    # Тот же ключ идемпотентности с другим запросом: вернуть чужой запуск было бы подменой.
    CALC_RUN_IDEMPOTENCY_CONFLICT = "CALC_RUN_IDEMPOTENCY_CONFLICT"
    CALC_RUN_COMPARE_INVALID = "CALC_RUN_COMPARE_INVALID"
    # Решение инженера — только по кратности-диапазону узла запуска синтеза и внутри диапазона.
    CALC_SYNTHESIS_DECISION_INVALID = "CALC_SYNTHESIS_DECISION_INVALID"

    # --- инфраструктура ---
    STORAGE_UNAVAILABLE = "STORAGE_UNAVAILABLE"
    DATABASE_UNAVAILABLE = "DATABASE_UNAVAILABLE"
    # База работает, но запрос отвергла: нарушенное ограничение, несовместимые данные или схема.
    DATABASE_REJECTED = "DATABASE_REJECTED"
    CONTENT_NOT_AVAILABLE = "CONTENT_NOT_AVAILABLE"

    # --- задания ---
    JOB_TRANSITION_INVALID = "JOB_TRANSITION_INVALID"
    JOB_LEASE_LOST = "JOB_LEASE_LOST"
    JOB_TIMEOUT = "JOB_TIMEOUT"
    JOB_NOT_RETRYABLE = "JOB_NOT_RETRYABLE"
    WORKER_UNAVAILABLE = "WORKER_UNAVAILABLE"

    # --- PDF -> CAD, QA-контур (docs/building-model/cad-engine-integration-contract.md) ---
    CAD_INPUT_INVALID = "CAD_INPUT_INVALID"
    CAD_PARAMS_INVALID = "CAD_PARAMS_INVALID"
    CAD_JOB_SUPERSEDED = "CAD_JOB_SUPERSEDED"
    CAD_INPUT_LIMIT_EXCEEDED = "CAD_INPUT_LIMIT_EXCEEDED"
    CAD_ENGINE_FAILED = "CAD_ENGINE_FAILED"
    CAD_ENGINE_UNAVAILABLE = "CAD_ENGINE_UNAVAILABLE"
    CAD_RESULT_NOT_READY = "CAD_RESULT_NOT_READY"
    CAD_REMARKS_BINDING_MISMATCH = "CAD_REMARKS_BINDING_MISMATCH"
    # Переписка по замечанию (ADR-0066): действие не подходит к состоянию, исполнитель не годится.
    CAD_REMARK_TRANSITION_INVALID = "CAD_REMARK_TRANSITION_INVALID"
    CAD_REMARK_ASSIGNEE_INVALID = "CAD_REMARK_ASSIGNEE_INVALID"
    # У выбранной страницы нет действующей калибровки листа (ADR-0018, ADR-0036 п. 4).
    CAD_CALIBRATION_REQUIRED = "CAD_CALIBRATION_REQUIRED"
    # Лист без калибровки, масштаб по размерным цепочкам движок не подтвердил (ADR-0045).
    CAD_AUTO_SCALE_UNCONFIRMED = "CAD_AUTO_SCALE_UNCONFIRMED"
    # Трассы механики (ADR-0036 п. 8): гейты решений человека и отказ генератора.
    CAD_OPEN_REMARKS = "CAD_OPEN_REMARKS"
    CAD_ALREADY_DECIDED = "CAD_ALREADY_DECIDED"
    CAD_VIEW_NOT_APPROVED = "CAD_VIEW_NOT_APPROVED"
    # Лист - разрез АР: 3D этажа не строится, разрез даёт только отметки и высоты этажей (ADR-0050).
    CAD_SHEET_IS_SECTION = "CAD_SHEET_IS_SECTION"
    CAD_ROUTES_NOT_ACCEPTED = "CAD_ROUTES_NOT_ACCEPTED"
    CAD_MEP_NOT_BUILT = "CAD_MEP_NOT_BUILT"
    # Отзыв решений и отметки этажа из документации (ADR-0036 п. 8).
    CAD_ALREADY_REVOKED = "CAD_ALREADY_REVOKED"
    CAD_ROUTES_ACCEPTED = "CAD_ROUTES_ACCEPTED"
    # Ручная привязка корпуса к площадке (ADR-0052): точки не годятся для привязки.
    CAD_SITE_PIN_INVALID = "CAD_SITE_PIN_INVALID"
    CAD_VIEW_APPROVAL_REVOKED = "CAD_VIEW_APPROVAL_REVOKED"
    CAD_ELEVATION_NOT_FOUND = "CAD_ELEVATION_NOT_FOUND"
    CAD_FLOOR_HEIGHT_NOT_FOUND = "CAD_FLOOR_HEIGHT_NOT_FOUND"
    CAD_RECOMPUTE_SAME_PARAMS = "CAD_RECOMPUTE_SAME_PARAMS"
    # Конструкции кладки и монолита (ADR-0038): результата ещё нет / расчёт этого вида идёт.
    CAD_WALLS_NOT_READY = "CAD_WALLS_NOT_READY"
    CAD_WALLS_CHANGED = "CAD_WALLS_CHANGED"
    CAD_WALLS_BUSY = "CAD_WALLS_BUSY"
    # Автоматическая разметка зон: на листе уже есть зоны / разметка этого вида уже идёт.
    CAD_ZONES_NOT_EMPTY = "CAD_ZONES_NOT_EMPTY"
    CAD_ZONES_BUSY = "CAD_ZONES_BUSY"
    # Трассы в 3D (ADR-0041): у листа нет успешных трасс / трассы построены без routes3d.json.
    CAD_ROUTES_NOT_FOUND = "CAD_ROUTES_NOT_FOUND"
    CAD_ROUTES3D_MISSING = "CAD_ROUTES3D_MISSING"
    # ЭОМ и СС этажа: генератор не построил сети / у листа нет построенных ЭОМ и СС.
    CAD_EOM_NOT_BUILT = "CAD_EOM_NOT_BUILT"
    CAD_EOM_NOT_FOUND = "CAD_EOM_NOT_FOUND"
    # Модель здания (ADR-0053): пакет не прошёл проверку / версия не в том состоянии.
    MODEL_PACKAGE_INVALID = "MODEL_PACKAGE_INVALID"
    MODEL_VERSION_STATE = "MODEL_VERSION_STATE"
    MODEL_IFC_NOT_BUILT = "MODEL_IFC_NOT_BUILT"
    MODEL_IFC_NOT_FOUND = "MODEL_IFC_NOT_FOUND"
    BUILDING_SNAPSHOT_NOT_FOUND = "BUILDING_SNAPSHOT_NOT_FOUND"
    # ВОР Заказчика в контуре CAD (ADR-0038 п. 5): файл не разобран как таблица ВОР.
    CAD_VOR_PARSE_FAILED = "CAD_VOR_PARSE_FAILED"
    # Шаблоны отделки помещений (ADR-0042): название занято / тип помещения уже у другого шаблона.
    CAD_FINISH_TEMPLATE_NAME_TAKEN = "CAD_FINISH_TEMPLATE_NAME_TAKEN"
    CAD_FINISH_ROOM_TYPE_TAKEN = "CAD_FINISH_ROOM_TYPE_TAKEN"
    CAD_ROOF_TEMPLATE_NAME_TAKEN = "CAD_ROOF_TEMPLATE_NAME_TAKEN"
    # Кровля: решение по ведомости, посчитанной по прежнему расчёту листа (ADR-0064).
    CAD_ROOF_OUTDATED = "CAD_ROOF_OUTDATED"
    # Гидроизоляция (ADR-0072): название состава занято / решение по прежнему расчёту листа.
    CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN = "CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN"
    CAD_WET_OUTDATED = "CAD_WET_OUTDATED"
    # Подземная гидроизоляция (ADR-0073): запись по ведомости, которую с тех пор изменили.
    CAD_UNDERGROUND_OUTDATED = "CAD_UNDERGROUND_OUTDATED"
    # Профиль оформления проектировщика (ADR-0049): запись поверх устаревшей версии.
    CAD_STYLE_PROFILE_VERSION_CONFLICT = "CAD_STYLE_PROFILE_VERSION_CONFLICT"
    # Принятие предпросмотра, у которого нет профиля: задание не выполнено или подпись не снята.
    CAD_STYLE_PREVIEW_NOT_READY = "CAD_STYLE_PREVIEW_NOT_READY"
    # В профиле есть поля, которых не понимает закреплённый движок (pins.json): к движку не идёт.
    CAD_STYLE_PROFILE_UNSUPPORTED = "CAD_STYLE_PROFILE_UNSUPPORTED"

    # --- поставщики моделей ---
    MODEL_PROVIDER_NOT_CONFIGURED = "MODEL_PROVIDER_NOT_CONFIGURED"

    # --- TenderHUB ---
    TENDERHUB_DISABLED = "TENDERHUB_DISABLED"
    TENDERHUB_AUTH_FAILED = "TENDERHUB_AUTH_FAILED"
    TENDERHUB_FORBIDDEN = "TENDERHUB_FORBIDDEN"
    TENDERHUB_RATE_LIMITED = "TENDERHUB_RATE_LIMITED"
    TENDERHUB_UNAVAILABLE = "TENDERHUB_UNAVAILABLE"
    TENDERHUB_TENDER_NOT_FOUND = "TENDERHUB_TENDER_NOT_FOUND"
    TENDERHUB_ALREADY_LINKED = "TENDERHUB_ALREADY_LINKED"
    # Один номер тендера — один проект (ADR-0035): другая версия того же номера добавляется
    # в существующий проект версией, а не создаёт второй проект.
    TENDERHUB_NUMBER_TAKEN = "TENDERHUB_NUMBER_TAKEN"

    # --- версия тендера (ADR-0035) ---
    TENDER_VERSION_FROZEN = "TENDER_VERSION_FROZEN"
    TENDER_VERSION_DRAFT_EXISTS = "TENDER_VERSION_DRAFT_EXISTS"
    TENDER_VERSION_EMPTY = "TENDER_VERSION_EMPTY"
    TENDER_VERSION_REVISION_NO_HASH = "TENDER_VERSION_REVISION_NO_HASH"
    TENDER_VERSION_REVISION_MISMATCH = "TENDER_VERSION_REVISION_MISMATCH"
    TENDER_VERSION_NUMBER_MISMATCH = "TENDER_VERSION_NUMBER_MISMATCH"
    TENDER_VERSION_LINK_FORBIDDEN = "TENDER_VERSION_LINK_FORBIDDEN"

    # --- обмен расчётами с TENDER (ADR-0051) ---
    TENDER_PACKAGE_INVALID = "TENDER_PACKAGE_INVALID"
    TENDER_PRICE_FORBIDDEN = "TENDER_PRICE_FORBIDDEN"
    TENDER_BASE_UNKNOWN = "TENDER_BASE_UNKNOWN"
    TENDER_VIEW_UNKNOWN = "TENDER_VIEW_UNKNOWN"
    TENDER_FIT_TOO_LARGE = "TENDER_FIT_TOO_LARGE"
    TENDER_PROJECT_MISMATCH = "TENDER_PROJECT_MISMATCH"
    # Построение и показ трасс ВИС движка закрыты флагом `cad.mep_engine`.
    CAD_MEP_ENGINE_DISABLED = "CAD_MEP_ENGINE_DISABLED"

    # Пакетный импорт тендерной документации.
    TENDER_IMPORT_NOT_FOUND = "TENDER_IMPORT_NOT_FOUND"
    TENDER_IMPORT_ITEM_NOT_FOUND = "TENDER_IMPORT_ITEM_NOT_FOUND"
    TENDER_IMPORT_HASH_MISMATCH = "TENDER_IMPORT_HASH_MISMATCH"
    TENDER_IMPORT_ITEM_DONE = "TENDER_IMPORT_ITEM_DONE"
    TENDER_IMPORT_CREATE_FORBIDDEN = "TENDER_IMPORT_CREATE_FORBIDDEN"
    TENDER_IMPORT_OCR_CONFLICT = "TENDER_IMPORT_OCR_CONFLICT"
    TENDER_IMPORT_PDF_MISMATCH = "TENDER_IMPORT_PDF_MISMATCH"


MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.NOT_FOUND: "Объект не найден",
    ErrorCode.VALIDATION_FAILED: "Некорректные данные запроса",
    ErrorCode.UNAUTHENTICATED: "Требуется вход в портал",
    ErrorCode.SESSION_EXPIRED: "Сеанс истёк, войдите снова",
    ErrorCode.CREDENTIAL_INVALID: "Учётные данные недействительны",
    ErrorCode.PERMISSION_DENIED: "Недостаточно прав для этого действия",
    ErrorCode.CSRF_FAILED: "Запрос не подтверждён",
    ErrorCode.WORKSPACE_FORBIDDEN: "Нет доступа к этому рабочему пространству",
    ErrorCode.WORKSPACE_NOT_FOUND: "Рабочее пространство не найдено",
    ErrorCode.MEMBERSHIP_EXISTS: "Участник уже добавлен в пространство",
    ErrorCode.LAST_ADMIN_REMOVAL: "Нельзя убрать последнего администратора пространства",
    ErrorCode.ACCOUNT_PENDING: "Заявка ещё не одобрена администратором",
    ErrorCode.ACCOUNT_REJECTED: "Заявка на доступ отклонена",
    ErrorCode.ACCOUNT_DISABLED: "Учётная запись отключена",
    ErrorCode.TOO_MANY_ATTEMPTS: "Слишком много неудачных попыток, повторите позже",
    ErrorCode.CREDENTIAL_TOO_WEAK: "Пароль слишком простой",
    ErrorCode.USER_STATE_INVALID: "Действие недоступно в текущем состоянии пользователя",
    ErrorCode.USER_SELF_ACTION: "Это действие нельзя выполнить над собственной учётной записью",
    ErrorCode.SETTING_UNKNOWN: "Такой настройки нет",
    ErrorCode.SETTING_VALUE_INVALID: "Значение настройки не подходит",
    ErrorCode.SETTING_SCOPE_INVALID: "Настройка не переопределяется на этом уровне",
    ErrorCode.FLAG_UNKNOWN: "Такого флага возможностей нет",
    ErrorCode.FLAG_NOT_EDITABLE: "Флаг закрыт до готовности возможности",
    ErrorCode.FLAG_SCOPE_INVALID: "Флаг не переопределяется на уровне пространства",
    ErrorCode.FEATURE_DISABLED: "Возможность не включена для этого рабочего пространства",
    ErrorCode.TENDERHUB_BINDING_CONFLICT: "Этот тендер уже привязан к другому проекту",
    ErrorCode.TENDERHUB_BINDING_IMMUTABLE: "Связь с тендером меняется только администратором",
    ErrorCode.AUTH_NOT_CONFIGURED: "Вход в портал не настроен",
    ErrorCode.OIDC_STATE_INVALID: "Ответ провайдера входа не принят",
    ErrorCode.OIDC_DISCOVERY_FAILED: "Провайдер входа недоступен",
    ErrorCode.OIDC_EXCHANGE_FAILED: "Провайдер входа не подтвердил вход",
    ErrorCode.UNSUPPORTED_FILE_TYPE: "Такой тип файла не поддерживается",
    ErrorCode.MIME_MISMATCH: "Содержимое файла не соответствует расширению",
    ErrorCode.UPLOAD_TOO_LARGE: "Файл слишком большой",
    ErrorCode.EMPTY_FILE: "Файл пуст",
    ErrorCode.CORRUPT_ARCHIVE: "Архив повреждён",
    ErrorCode.ARCHIVE_UNSAFE_PATH: "В архиве есть небезопасный файл",
    ErrorCode.ARCHIVE_LIMIT_EXCEEDED: "Архив превышает допустимые пределы",
    ErrorCode.LEGACY_PDF_MISSING: "В пакете нет исходного PDF",
    ErrorCode.LEGACY_BLOCKS_INVALID: "Файл распознанных областей некорректен",
    ErrorCode.LEGACY_SCHEMA_UNSUPPORTED: "Версия схемы пакета не поддерживается",
    ErrorCode.IMPORT_FAILED: "Импорт пакета не удался",
    ErrorCode.GEOMETRY_NOT_READY: "Геометрия страницы ещё не извлечена",
    ErrorCode.PDF_UNREADABLE: "Файл не читается как PDF",
    ErrorCode.PDF_ENCRYPTED: "PDF защищён паролем",
    ErrorCode.PDF_PAGE_COUNT_MISMATCH: "Число страниц PDF не совпадает с числом листов",
    ErrorCode.PDF_PAGE_GEOMETRY_INVALID: "Геометрия страницы некорректна",
    ErrorCode.GEOMETRY_EXTRACT_FAILED: "Извлечь геометрию страниц не удалось",
    ErrorCode.DOC_QUESTIONS_SEARCH_FAILED: "Найти ответы на вопросы к документации не удалось",
    ErrorCode.SHEET_REGISTER_EXTRACT_FAILED: "Разобрать ведомости листов не удалось",
    ErrorCode.PLAN_ALIGN_FAILED: "Совместить планы с уровнями не удалось",
    ErrorCode.PROJECT_VOLUMES_FAILED: "Посчитать объёмы проекта не удалось",
    ErrorCode.CAD_MODEL_IFC_FAILED: "Выгрузить модель в IFC не удалось",
    ErrorCode.CAD_MODEL_IFC_EMPTY: (
        "Выгружать нечего: нет одобренных видов с отметкой и совмещением по осям"
    ),
    ErrorCode.CAD_MONOLITH_SOURCE_FAILED: "Сравнить монолит АР и КР не удалось",
    ErrorCode.SCALE_GEOMETRY_REQUIRED: "Масштаб нельзя задать до извлечения геометрии страницы",
    ErrorCode.SCALE_SEGMENT_TOO_SHORT: "Отрезок калибровки слишком короткий",
    ErrorCode.SHEET_PASSPORT_EXTRACT_FAILED: "Разобрать паспорта листов не удалось",
    ErrorCode.MEASUREMENT_VERSION_CONFLICT: "Измерение изменено другим пользователем",
    ErrorCode.TAKEOFF_NAME_TAKEN: "Строка с таким названием в проекте уже есть",
    ErrorCode.CALC_FACT_TYPE_UNKNOWN: "Неизвестный тип факта",
    ErrorCode.CALC_SUBJECT_INVALID: "Место или система факта указаны не так, как требует тип",
    ErrorCode.CALC_VALUE_INVALID: "Значение не подходит типу факта",
    ErrorCode.CALC_UNIT_MISMATCH: "Единица измерения не подходит типу факта",
    ErrorCode.CALC_METHOD_NOT_AVAILABLE: "Этот метод получения не записывается вручную",
    ErrorCode.CALC_EVIDENCE_REQUIRED: "Для этого метода нужно свидетельство",
    ErrorCode.CALC_EVIDENCE_INVALID: "Свидетельство ссылается на документ или лист вне проекта",
    ErrorCode.CALC_SOURCE_NOT_ALLOWED: "Источник не подходит для этого факта",
    ErrorCode.CALC_FACT_NOT_ACTIVE: "Утверждение уже заменено или отозвано",
    ErrorCode.CALC_FACT_SELF_REVIEW: (
        "Своё утверждение автор не проверяет: подтверждает или отклоняет другой человек, "
        "а ошибочное ручное значение автор отзывает"
    ),
    ErrorCode.CALC_DECISION_INVALID: "Решение должно выбрать действующее утверждение этого факта",
    ErrorCode.CALC_CONFLICT_CLOSED: "Расхождения больше нет — решать нечего",
    ErrorCode.CALC_DOCUMENT_NOT_RECOGNIZED: (
        "У документа нет распознанного текста: факты собираются только из распознанного пакета"
    ),
    ErrorCode.CALC_RULE_KEY_TAKEN: "Правило с таким ключом уже есть",
    ErrorCode.CALC_RULE_CONTENT_INVALID: "Содержание правила не прошло проверку",
    ErrorCode.CALC_RULE_NOT_DRAFT: (
        "Версия уже не черновик: её содержание не меняется — создайте новую версию"
    ),
    ErrorCode.CALC_RULE_DRAFT_EXISTS: "У правила уже есть черновик — сначала решите его",
    ErrorCode.CALC_RULE_TRANSITION_INVALID: "Такой переход статуса версии правила запрещён",
    ErrorCode.CALC_RULE_APPROVAL_BLOCKED: "Версию нельзя утвердить: не хватает основания",
    ErrorCode.CALC_RULE_SELF_APPROVAL: (
        "Автор или последний редактор версии не может сам её утвердить"
    ),
    ErrorCode.CALC_LEGACY_OUT_OF_SCOPE: (
        "Правило старого портала вне расчётного контура: цены, НДС и импорт счетов не переносятся"
    ),
    ErrorCode.CALC_RUN_IDEMPOTENCY_CONFLICT: (
        "Ключ идемпотентности уже использован для другого запроса расчёта"
    ),
    ErrorCode.CALC_RUN_COMPARE_INVALID: "Сравнивать можно только запуски одного проекта",
    ErrorCode.CALC_SYNTHESIS_DECISION_INVALID: (
        "Решение возможно только по диапазону кратности узла и внутри этого диапазона"
    ),
    ErrorCode.CALC_REVISION_NOT_LATEST: (
        "У документа есть более новая версия файла — собирайте факты из неё"
    ),
    ErrorCode.GEOMETRY_INVALID: "Контур не годится для площади",
    ErrorCode.STORAGE_UNAVAILABLE: "Хранилище файлов недоступно",
    ErrorCode.DATABASE_UNAVAILABLE: "База данных недоступна",
    ErrorCode.DATABASE_REJECTED: "Внутренняя ошибка портала: база отклонила запрос",
    ErrorCode.CONTENT_NOT_AVAILABLE: "Эта версия файла недоступна в хранилище",
    ErrorCode.JOB_TRANSITION_INVALID: "Недопустимый переход состояния задания",
    ErrorCode.JOB_LEASE_LOST: "Исполнитель перестал отвечать, задание брошено",
    ErrorCode.JOB_TIMEOUT: "Задание не уложилось в отведённое время",
    ErrorCode.CAD_INPUT_INVALID: "PDF не подходит для расчёта",
    ErrorCode.CAD_PARAMS_INVALID: "Параметры расчёта не приняты: проверьте выбор страниц",
    ErrorCode.CAD_JOB_SUPERSEDED: "Задание заменено новым: обновились правила расчёта",
    ErrorCode.CAD_INPUT_LIMIT_EXCEEDED: "PDF слишком большой для расчёта: выберите меньше страниц",
    ErrorCode.CAD_ENGINE_FAILED: "Расчёт листа не дал проверенного результата",
    ErrorCode.CAD_ENGINE_UNAVAILABLE: "Расчёт листов на сервере не настроен или не прошёл проверку",
    ErrorCode.CAD_RESULT_NOT_READY: "Результат расчёта ещё не готов",
    ErrorCode.CAD_REMARKS_BINDING_MISMATCH: "Замечания относятся к другому результату расчёта",
    ErrorCode.CAD_REMARK_TRANSITION_INVALID: "Действие не подходит к состоянию замечания",
    ErrorCode.CAD_REMARK_ASSIGNEE_INVALID: "Этого пользователя нельзя назначить исполнителем",
    ErrorCode.CAD_CALIBRATION_REQUIRED: "Откалибруйте масштаб выбранных листов перед расчётом",
    ErrorCode.CAD_AUTO_SCALE_UNCONFIRMED: "Масштаб листа не подтверждён размерами чертежа — "
    "откалибруйте лист вручную и посчитайте заново",
    ErrorCode.CAD_OPEN_REMARKS: "Есть неисправленные замечания к этому результату",
    ErrorCode.CAD_ALREADY_DECIDED: "Решение по этому результату уже принято",
    ErrorCode.CAD_VIEW_NOT_APPROVED: "Вид не одобрен для построения трасс",
    ErrorCode.CAD_SHEET_IS_SECTION: "Лист - разрез: 3D этажа не строится",
    ErrorCode.CAD_ROUTES_NOT_ACCEPTED: "Трассы не приняты: DXF трасс недоступен",
    ErrorCode.CAD_MEP_NOT_BUILT: "Трассы не построены: расчёт не нашёл решения",
    ErrorCode.CAD_ALREADY_REVOKED: "Решение уже отозвано",
    ErrorCode.CAD_SITE_PIN_INVALID: "Точки не годятся для привязки корпуса к площадке",
    ErrorCode.CAD_ROUTES_ACCEPTED: "По этому одобрению приняты трассы: сначала отзовите принятие",
    ErrorCode.CAD_VIEW_APPROVAL_REVOKED: "Одобрение вида отозвано",
    ErrorCode.CAD_ELEVATION_NOT_FOUND: (
        "Отметка пола не найдена в документации: введите её вручную"
    ),
    ErrorCode.CAD_FLOOR_HEIGHT_NOT_FOUND: (
        "Высота этажа не определена по документации: введите её вручную"
    ),
    ErrorCode.CAD_RECOMPUTE_SAME_PARAMS: (
        "Пересчёт с теми же отметкой и высотой даст тот же результат"
    ),
    ErrorCode.CAD_WALLS_NOT_READY: "Конструкции вида ещё не посчитаны",
    ErrorCode.CAD_WALLS_CHANGED: (
        "Лист пересчитан, пока вы его смотрели: проверьте плиту на новом результате и примите её"
    ),
    ErrorCode.CAD_WALLS_BUSY: "Расчёт конструкций этого вида уже идёт",
    ErrorCode.CAD_ZONES_NOT_EMPTY: (
        "На листе есть зоны, созданные или правленные человеком либо неизвестного происхождения: "
        "автоматическая разметка их не заменяет. Удалите зоны листа и запустите разметку снова"
    ),
    ErrorCode.CAD_ZONES_BUSY: "Разметка зон уже идёт",
    ErrorCode.CAD_ROUTES_NOT_FOUND: "Для листа нет построенных трасс механики",
    ErrorCode.CAD_ROUTES3D_MISSING: "Трассы построены прежней версией: перестройте трассы",
    ErrorCode.CAD_EOM_NOT_BUILT: "ЭОМ и СС этажа не построены: расчёт не нашёл решения",
    ErrorCode.CAD_EOM_NOT_FOUND: "Для листа нет построенных ЭОМ и СС",
    ErrorCode.MODEL_PACKAGE_INVALID: "Пакет модели не прошёл проверку",
    ErrorCode.MODEL_VERSION_STATE: "Версия модели в другом состоянии",
    ErrorCode.MODEL_IFC_NOT_BUILT: "Модель из IFC не построена",
    ErrorCode.MODEL_IFC_NOT_FOUND: "В проекте нет загруженных IFC",
    ErrorCode.BUILDING_SNAPSHOT_NOT_FOUND: "Снимка модели здания ещё нет",
    ErrorCode.CAD_VOR_PARSE_FAILED: "Файл не удалось разобрать как ВОР",
    ErrorCode.CAD_STYLE_PROFILE_VERSION_CONFLICT: (
        "Профиль оформления изменён другим пользователем: обновите и повторите"
    ),
    ErrorCode.CAD_STYLE_PREVIEW_NOT_READY: (
        "Предпросмотр профиля ещё не готов или не дал профиля: принимать нечего"
    ),
    ErrorCode.CAD_STYLE_PROFILE_UNSUPPORTED: (
        "Расчёт пока не читает такой профиль оформления: дождитесь обновления портала"
    ),
    ErrorCode.CAD_FINISH_TEMPLATE_NAME_TAKEN: "Шаблон отделки с таким названием уже есть в проекте",
    ErrorCode.CAD_ROOF_TEMPLATE_NAME_TAKEN: "Состав кровли с таким названием уже есть в проекте",
    ErrorCode.CAD_ROOF_OUTDATED: "Расчёт листа обновился: проверьте участки заново",
    ErrorCode.CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN: (
        "Состав гидроизоляции с таким названием уже есть в проекте"
    ),
    ErrorCode.CAD_WET_OUTDATED: "Расчёт листа обновился: проверьте помещения заново",
    ErrorCode.CAD_UNDERGROUND_OUTDATED: (
        "Подземную часть изменили после показа: обновите ведомость и повторите"
    ),
    ErrorCode.CAD_FINISH_ROOM_TYPE_TAKEN: (
        "Тип помещения уже назначен другому шаблону отделки проекта"
    ),
    ErrorCode.JOB_NOT_RETRYABLE: "Этот отказ повтором не чинится",
    ErrorCode.WORKER_UNAVAILABLE: "Исполнитель заданий недоступен",
    ErrorCode.MODEL_PROVIDER_NOT_CONFIGURED: "Поставщик моделей не настроен",
    ErrorCode.TENDERHUB_DISABLED: "Интеграция с TenderHUB не настроена",
    ErrorCode.TENDERHUB_AUTH_FAILED: "TenderHUB не принял ключ доступа",
    ErrorCode.TENDERHUB_FORBIDDEN: "Ключу TenderHUB не выдан доступ к этим данным",
    ErrorCode.TENDERHUB_RATE_LIMITED: "TenderHUB ограничил частоту запросов",
    ErrorCode.TENDERHUB_UNAVAILABLE: "TenderHUB недоступен",
    ErrorCode.TENDERHUB_TENDER_NOT_FOUND: "Тендер не найден в TenderHUB",
    ErrorCode.TENDERHUB_ALREADY_LINKED: "Проект по этому тендеру уже создан",
    ErrorCode.TENDERHUB_NUMBER_TAKEN: (
        "Проект с этим номером тендера уже есть — добавьте версию в него, а не создавайте второй"
    ),
    ErrorCode.TENDER_VERSION_FROZEN: "Версия заморожена и не меняется",
    ErrorCode.TENDER_VERSION_DRAFT_EXISTS: (
        "У проекта уже есть черновик версии — заморозьте или удалите его"
    ),
    ErrorCode.TENDER_VERSION_EMPTY: "В версии нет документов — замораживать нечего",
    ErrorCode.TENDER_VERSION_REVISION_NO_HASH: (
        "У одного из файлов нет контрольной суммы — заморозить комплект с ним нельзя"
    ),
    ErrorCode.TENDER_VERSION_REVISION_MISMATCH: (
        "Выбранная версия файла не принадлежит этому документу"
    ),
    ErrorCode.TENDER_VERSION_NUMBER_MISMATCH: (
        "Номер тендера в HUBTender не совпадает с номером проекта"
    ),
    ErrorCode.TENDER_VERSION_LINK_FORBIDDEN: (
        "Проект заведён вручную: связывать его версию с тендером HUBTender нельзя"
    ),
    ErrorCode.TENDER_PACKAGE_INVALID: "Пакет расчёта не прошёл проверку",
    ErrorCode.TENDER_PRICE_FORBIDDEN: "В пакете расчёта есть стоимость: цены в Quantor не хранятся",
    ErrorCode.TENDER_BASE_UNKNOWN: "Выпуск базы из пакета не найден в этом проекте или отозван",
    ErrorCode.TENDER_VIEW_UNKNOWN: "Вид из пакета не входит в выпуск базы",
    ErrorCode.TENDER_FIT_TOO_LARGE: "Привязка к осям хуже допустимой: отклонение больше 500 мм",
    ErrorCode.TENDER_PROJECT_MISMATCH: "Пакет расчёта составлен для другого проекта",
    ErrorCode.CAD_MEP_ENGINE_DISABLED: (
        "Построение трасс ВИС в портале отключено: расчёты систем приходят из TENDER"
    ),
    ErrorCode.TENDER_IMPORT_NOT_FOUND: "Пакетный импорт не найден",
    ErrorCode.TENDER_IMPORT_ITEM_NOT_FOUND: "В пакетном импорте нет такой позиции",
    ErrorCode.TENDER_IMPORT_HASH_MISMATCH: (
        "Загруженный файл не совпадает с заявленным в перечне пакетного импорта"
    ),
    ErrorCode.TENDER_IMPORT_ITEM_DONE: "Позиция пакетного импорта уже обработана",
    ErrorCode.TENDER_IMPORT_CREATE_FORBIDDEN: (
        "Объекта по тендеру нет, а создавать его токену не разрешено: нужна область tender_import"
    ),
    ErrorCode.TENDER_IMPORT_OCR_CONFLICT: (
        "Этот PDF уже распознан другим результатом: прежние данные оставлены как есть"
    ),
    ErrorCode.TENDER_IMPORT_PDF_MISMATCH: "PDF в загруженном архиве не совпадает с заявленным",
}

# HTTP-статус зависит от кода: клиенту важно отличать свою ошибку от отказа инфраструктуры.
STATUS_CODES: dict[ErrorCode, int] = {
    ErrorCode.NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.VALIDATION_FAILED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 401 — «не знаю, кто ты», 403 — «знаю, но нельзя». Чужое рабочее пространство отвечает
    # не отсюда, а обычным 404: 403 подтвердил бы, что объект существует (ADR-0012).
    ErrorCode.UNAUTHENTICATED: status.HTTP_401_UNAUTHORIZED,
    ErrorCode.SESSION_EXPIRED: status.HTTP_401_UNAUTHORIZED,
    ErrorCode.CREDENTIAL_INVALID: status.HTTP_401_UNAUTHORIZED,
    ErrorCode.PERMISSION_DENIED: status.HTTP_403_FORBIDDEN,
    ErrorCode.CSRF_FAILED: status.HTTP_403_FORBIDDEN,
    ErrorCode.WORKSPACE_FORBIDDEN: status.HTTP_403_FORBIDDEN,
    ErrorCode.WORKSPACE_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.MEMBERSHIP_EXISTS: status.HTTP_409_CONFLICT,
    ErrorCode.LAST_ADMIN_REMOVAL: status.HTTP_409_CONFLICT,
    ErrorCode.ACCOUNT_PENDING: status.HTTP_403_FORBIDDEN,
    ErrorCode.ACCOUNT_REJECTED: status.HTTP_403_FORBIDDEN,
    ErrorCode.ACCOUNT_DISABLED: status.HTTP_403_FORBIDDEN,
    ErrorCode.TOO_MANY_ATTEMPTS: status.HTTP_429_TOO_MANY_REQUESTS,
    ErrorCode.CREDENTIAL_TOO_WEAK: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.USER_STATE_INVALID: status.HTTP_409_CONFLICT,
    ErrorCode.USER_SELF_ACTION: status.HTTP_409_CONFLICT,
    # Провайдер личности — такая же внешняя система, как TenderHUB, и отвечает так же:
    # не настроен — 503, не отвечает — 502, прислал негодный ответ — 400.
    ErrorCode.SETTING_UNKNOWN: status.HTTP_404_NOT_FOUND,
    ErrorCode.SETTING_VALUE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.SETTING_SCOPE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.FLAG_UNKNOWN: status.HTTP_404_NOT_FOUND,
    # 409, а не 403: право у администратора есть, но возможность ещё не готова —
    # это конфликт с состоянием продукта, а не отказ в доступе.
    ErrorCode.FLAG_NOT_EDITABLE: status.HTTP_409_CONFLICT,
    ErrorCode.FLAG_SCOPE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 403, а не 404: существование возможности не секрет — оно видно в /api/v1/meta, а
    # отдельный код позволяет интерфейсу объяснить, почему отказ (ADR-0023).
    ErrorCode.FEATURE_DISABLED: status.HTTP_403_FORBIDDEN,
    ErrorCode.TENDERHUB_BINDING_CONFLICT: status.HTTP_409_CONFLICT,
    ErrorCode.TENDERHUB_BINDING_IMMUTABLE: status.HTTP_409_CONFLICT,
    ErrorCode.AUTH_NOT_CONFIGURED: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.OIDC_STATE_INVALID: status.HTTP_400_BAD_REQUEST,
    ErrorCode.OIDC_DISCOVERY_FAILED: status.HTTP_502_BAD_GATEWAY,
    ErrorCode.OIDC_EXCHANGE_FAILED: status.HTTP_502_BAD_GATEWAY,
    ErrorCode.UNSUPPORTED_FILE_TYPE: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    ErrorCode.MIME_MISMATCH: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    ErrorCode.UPLOAD_TOO_LARGE: status.HTTP_413_CONTENT_TOO_LARGE,
    ErrorCode.EMPTY_FILE: status.HTTP_400_BAD_REQUEST,
    ErrorCode.CORRUPT_ARCHIVE: status.HTTP_400_BAD_REQUEST,
    ErrorCode.ARCHIVE_UNSAFE_PATH: status.HTTP_400_BAD_REQUEST,
    ErrorCode.ARCHIVE_LIMIT_EXCEEDED: status.HTTP_413_CONTENT_TOO_LARGE,
    ErrorCode.LEGACY_PDF_MISSING: status.HTTP_400_BAD_REQUEST,
    ErrorCode.LEGACY_BLOCKS_INVALID: status.HTTP_400_BAD_REQUEST,
    ErrorCode.LEGACY_SCHEMA_UNSUPPORTED: status.HTTP_400_BAD_REQUEST,
    ErrorCode.GEOMETRY_NOT_READY: status.HTTP_409_CONFLICT,
    ErrorCode.PDF_UNREADABLE: status.HTTP_400_BAD_REQUEST,
    ErrorCode.PDF_ENCRYPTED: status.HTTP_400_BAD_REQUEST,
    ErrorCode.PDF_PAGE_COUNT_MISMATCH: status.HTTP_409_CONFLICT,
    ErrorCode.PDF_PAGE_GEOMETRY_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.IMPORT_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.GEOMETRY_EXTRACT_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.DOC_QUESTIONS_SEARCH_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.SHEET_REGISTER_EXTRACT_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.PLAN_ALIGN_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.PROJECT_VOLUMES_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.CAD_MODEL_IFC_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.CAD_MODEL_IFC_EMPTY: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_MONOLITH_SOURCE_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.SCALE_GEOMETRY_REQUIRED: status.HTTP_409_CONFLICT,
    ErrorCode.SCALE_SEGMENT_TOO_SHORT: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.MEASUREMENT_VERSION_CONFLICT: status.HTTP_409_CONFLICT,
    ErrorCode.TAKEOFF_NAME_TAKEN: status.HTTP_409_CONFLICT,
    ErrorCode.SHEET_PASSPORT_EXTRACT_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.CALC_FACT_TYPE_UNKNOWN: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_SUBJECT_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_VALUE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_UNIT_MISMATCH: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_METHOD_NOT_AVAILABLE: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_EVIDENCE_REQUIRED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_EVIDENCE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_SOURCE_NOT_ALLOWED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_FACT_NOT_ACTIVE: status.HTTP_409_CONFLICT,
    ErrorCode.CALC_FACT_SELF_REVIEW: status.HTTP_403_FORBIDDEN,
    ErrorCode.CALC_DECISION_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_CONFLICT_CLOSED: status.HTTP_409_CONFLICT,
    ErrorCode.CALC_DOCUMENT_NOT_RECOGNIZED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_REVISION_NOT_LATEST: status.HTTP_409_CONFLICT,
    ErrorCode.CALC_RULE_KEY_TAKEN: status.HTTP_409_CONFLICT,
    ErrorCode.CALC_RULE_CONTENT_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_RULE_NOT_DRAFT: status.HTTP_409_CONFLICT,
    ErrorCode.CALC_RULE_DRAFT_EXISTS: status.HTTP_409_CONFLICT,
    ErrorCode.CALC_RULE_TRANSITION_INVALID: status.HTTP_409_CONFLICT,
    ErrorCode.CALC_RULE_APPROVAL_BLOCKED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_RULE_SELF_APPROVAL: status.HTTP_403_FORBIDDEN,
    ErrorCode.CALC_LEGACY_OUT_OF_SCOPE: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_RUN_IDEMPOTENCY_CONFLICT: status.HTTP_409_CONFLICT,
    ErrorCode.CALC_RUN_COMPARE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CALC_SYNTHESIS_DECISION_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.GEOMETRY_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.STORAGE_UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.DATABASE_UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.DATABASE_REJECTED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.CONTENT_NOT_AVAILABLE: status.HTTP_404_NOT_FOUND,
    ErrorCode.JOB_TRANSITION_INVALID: status.HTTP_409_CONFLICT,
    # Брошенное задание и исчерпанный срок — это состояние задания, а не ошибка
    # запроса: наружу они уходят в поле задания, а не HTTP-кодом. Статус нужен
    # только на случай, когда их всё же поднимают исключением.
    ErrorCode.JOB_LEASE_LOST: status.HTTP_409_CONFLICT,
    ErrorCode.JOB_TIMEOUT: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_INPUT_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_PARAMS_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_JOB_SUPERSEDED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_INPUT_LIMIT_EXCEEDED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_ENGINE_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.CAD_ENGINE_UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.CAD_RESULT_NOT_READY: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_REMARKS_BINDING_MISMATCH: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_REMARK_TRANSITION_INVALID: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_REMARK_ASSIGNEE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_CALIBRATION_REQUIRED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_AUTO_SCALE_UNCONFIRMED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_OPEN_REMARKS: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_ALREADY_DECIDED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_VIEW_NOT_APPROVED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_SHEET_IS_SECTION: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_ROUTES_NOT_ACCEPTED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_MEP_NOT_BUILT: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_ALREADY_REVOKED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_SITE_PIN_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_ROUTES_ACCEPTED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_VIEW_APPROVAL_REVOKED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_ELEVATION_NOT_FOUND: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_FLOOR_HEIGHT_NOT_FOUND: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_RECOMPUTE_SAME_PARAMS: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_WALLS_NOT_READY: status.HTTP_404_NOT_FOUND,
    ErrorCode.CAD_WALLS_CHANGED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_WALLS_BUSY: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_ZONES_NOT_EMPTY: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_ZONES_BUSY: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_ROUTES_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.CAD_ROUTES3D_MISSING: status.HTTP_404_NOT_FOUND,
    ErrorCode.CAD_EOM_NOT_BUILT: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_EOM_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.MODEL_PACKAGE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.MODEL_VERSION_STATE: status.HTTP_409_CONFLICT,
    ErrorCode.MODEL_IFC_NOT_BUILT: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.MODEL_IFC_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.BUILDING_SNAPSHOT_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.CAD_VOR_PARSE_FAILED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_FINISH_TEMPLATE_NAME_TAKEN: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_FINISH_ROOM_TYPE_TAKEN: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_ROOF_TEMPLATE_NAME_TAKEN: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_ROOF_OUTDATED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_WET_OUTDATED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_UNDERGROUND_OUTDATED: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_STYLE_PROFILE_VERSION_CONFLICT: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_STYLE_PREVIEW_NOT_READY: status.HTTP_409_CONFLICT,
    ErrorCode.CAD_STYLE_PROFILE_UNSUPPORTED: status.HTTP_409_CONFLICT,
    ErrorCode.JOB_NOT_RETRYABLE: status.HTTP_409_CONFLICT,
    ErrorCode.WORKER_UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.MODEL_PROVIDER_NOT_CONFIGURED: status.HTTP_409_CONFLICT,
    # Отказы внешней системы — 502: клиент не виноват, но и повторять запрос бессмысленно,
    # пока не поправят ключ или доступ на той стороне.
    ErrorCode.TENDERHUB_DISABLED: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.TENDERHUB_AUTH_FAILED: status.HTTP_502_BAD_GATEWAY,
    ErrorCode.TENDERHUB_FORBIDDEN: status.HTTP_502_BAD_GATEWAY,
    ErrorCode.TENDERHUB_RATE_LIMITED: status.HTTP_429_TOO_MANY_REQUESTS,
    ErrorCode.TENDERHUB_UNAVAILABLE: status.HTTP_502_BAD_GATEWAY,
    ErrorCode.TENDERHUB_TENDER_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.TENDERHUB_ALREADY_LINKED: status.HTTP_409_CONFLICT,
    ErrorCode.TENDERHUB_NUMBER_TAKEN: status.HTTP_409_CONFLICT,
    ErrorCode.TENDER_VERSION_FROZEN: status.HTTP_409_CONFLICT,
    ErrorCode.TENDER_VERSION_DRAFT_EXISTS: status.HTTP_409_CONFLICT,
    ErrorCode.TENDER_VERSION_EMPTY: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.TENDER_VERSION_REVISION_NO_HASH: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.TENDER_VERSION_REVISION_MISMATCH: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.TENDER_VERSION_NUMBER_MISMATCH: status.HTTP_409_CONFLICT,
    ErrorCode.TENDER_VERSION_LINK_FORBIDDEN: status.HTTP_409_CONFLICT,
    ErrorCode.TENDER_PACKAGE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.TENDER_PRICE_FORBIDDEN: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.TENDER_BASE_UNKNOWN: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.TENDER_VIEW_UNKNOWN: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.TENDER_FIT_TOO_LARGE: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.TENDER_PROJECT_MISMATCH: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CAD_MEP_ENGINE_DISABLED: status.HTTP_409_CONFLICT,
    ErrorCode.TENDER_IMPORT_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.TENDER_IMPORT_ITEM_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.TENDER_IMPORT_HASH_MISMATCH: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.TENDER_IMPORT_ITEM_DONE: status.HTTP_409_CONFLICT,
    ErrorCode.TENDER_IMPORT_CREATE_FORBIDDEN: status.HTTP_403_FORBIDDEN,
    ErrorCode.TENDER_IMPORT_OCR_CONFLICT: status.HTTP_409_CONFLICT,
    ErrorCode.TENDER_IMPORT_PDF_MISMATCH: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


class DomainError(Exception):
    """Ошибка предметной области с безопасным кодом.

    `issue` — машиночитаемое уточнение для интерфейса: что именно и где не так. Туда кладутся
    только коды и номера, никогда не данные запроса целиком.
    """

    def __init__(
        self,
        code: ErrorCode,
        detail: str | None = None,
        *,
        issue: dict[str, str | int | None] | None = None,
    ) -> None:
        self.code = code
        self.detail = detail or MESSAGES[code]
        self.issue = issue
        super().__init__(self.detail)

    @property
    def status_code(self) -> int:
        return STATUS_CODES[self.code]


class InvariantError(Exception):
    """Нарушение внутреннего инварианта: данные в базе не такие, какими должны быть.

    Это ошибка портала, а не пользователя, поэтому наружу уходит обычная пятисотка,
    а подробности — в логи.
    """


def not_found(what: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": ErrorCode.NOT_FOUND.value, "message": f"{what} не найден"},
    )


def http_error(
    code: ErrorCode,
    status_code: int | None = None,
    message: str | None = None,
    headers: dict[str, str] | None = None,
) -> HTTPException:
    """Ошибка с безопасным кодом.

    headers нужен отказам аутентификации: 401 без `WWW-Authenticate` формально неполон,
    и клиенты, различающие способы входа, по нему ориентируются.
    """
    return HTTPException(
        status_code=status_code or STATUS_CODES[code],
        detail={"code": code.value, "message": message or MESSAGES[code]},
        headers=headers,
    )
