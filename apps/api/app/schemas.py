"""Схемы API v1.

Единственный источник контракта: из них генерируется OpenAPI, а из него — TypeScript-клиент.
Руками DTO на фронтенде не дублируются (ADR-0001).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from app.contracts.models import DataPolicy, ProviderKind
from app.core.config import AuthMode
from app.domain import (
    COORDINATES_PER_POINT,
    MAX_HOLE_POINTS_TOTAL,
    MAX_MEASUREMENT_BATCH,
    MAX_MEASUREMENT_POINTS,
    MAX_POLYGON_HOLES,
    ApprovalStatus,
    ArtifactKind,
    AuditResult,
    DocumentKind,
    GeometryIssueCode,
    GeometryStatus,
    GeometryType,
    JobScope,
    JobStatus,
    JobType,
    LengthUnit,
    MeasurementSource,
    OverrideScope,
    ProcessingStatus,
    ProjectSource,
    ProjectStatus,
    QuantityState,
    QuantityUnit,
    RegionShape,
    Role,
    ScaleScopeKind,
    ScaleSource,
    ValueSource,
    VerificationState,
    WorkspaceStatus,
)
from app.services.diagnostics import ProbeSource, ProbeStatus

if TYPE_CHECKING:
    from app.models import DocumentRevision
    from app.services.uploads import UploadOutcome

# Пагинация обязательна: на одном листе бывают сотни областей, во всём документе — тысячи.
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 500

# Значение настройки в контракте: перечисление возможных форм, а не произвольный JSON.
# Свободный тип здесь означал бы, что клиент не знает, что ему придёт.
SettingValueJson = bool | int | str | list[str]

# --- границы геометрии обмера ---
#
# Пределы стоят на контракте, а не только в сервисе. Разница в том, где запрос умирает:
# многоугольник в сто тысяч вершин, отвергнутый сервисом, уже разобран и оплачен памятью,
# а отвергнутый схемой — нет.
#
# Диапазон координат [0, 1] здесь намеренно **не** проверяется: он остаётся доменным
# правилом сервиса, и без этого проверка атомарности пакета стала бы бессодержательной —
# негодная точка отсеивалась бы до того, как дошла до транзакции.
Coordinate = Annotated[float, Field(allow_inf_nan=False)]
"""Одна координата. NaN и бесконечность отвергаются до сервиса: JSON их пропускает."""

MeasurementPoint = Annotated[
    list[Coordinate], Field(min_length=COORDINATES_PER_POINT, max_length=COORDINATES_PER_POINT)
]
"""Пара координат. Без верхней границы одна «точка» из миллиона чисел обошла бы предел
на число точек."""

MeasurementPoints = Annotated[
    list[MeasurementPoint], Field(min_length=1, max_length=MAX_MEASUREMENT_POINTS)
]

MeasurementHoleRing = Annotated[
    list[MeasurementPoint], Field(min_length=1, max_length=MAX_HOLE_POINTS_TOTAL)
]
"""Кольцо отверстия. Нижняя граница «три точки» — доменное правило сервиса, как и у контура."""

MeasurementHoles = Annotated[list[MeasurementHoleRing], Field(max_length=MAX_POLYGON_HOLES)]
"""Отверстия многоугольника (ADR-0026). Сумма вершин всех колец ограничена отдельно — валидатором
модели: предел на кольцо её не держит."""


def _bounded_hole_points(holes: list[list[list[float]]] | None) -> None:
    if holes is None:
        return
    total = sum(len(ring) for ring in holes)
    if total > MAX_HOLE_POINTS_TOTAL:
        raise ValueError(f"В отверстиях {total} вершин, предел суммы {MAX_HOLE_POINTS_TOTAL}")


class Page[ItemT](BaseModel):
    """Страница списка. total нужен интерфейсу, чтобы показать общее количество."""

    items: list[ItemT]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class ApiModel(BaseModel):
    """База для схем, читаемых прямо из моделей SQLAlchemy."""

    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------------ вход и права


class SessionUser(BaseModel):
    """Личность текущего сеанса. Ни токенов, ни секретов — только то, что рисует интерфейс."""

    id: uuid.UUID
    email: str | None
    display_name: str | None
    is_platform_admin: bool


class SessionWorkspace(BaseModel):
    """Пространство, доступное пользователю, и его роль в нём."""

    id: uuid.UUID
    slug: str
    name: str
    role: Role


class SessionResponse(BaseModel):
    """Состояние сеанса.

    Отдаётся и портале, и админке: обе решают по нему, что показывать. Права перечислены
    явно — интерфейс не должен знать состав ролей и повторять его у себя.
    """

    authenticated: bool
    auth_mode: AuthMode
    user: SessionUser | None = None
    workspace_id: uuid.UUID | None = None
    role: Role | None = None
    permissions: list[str] = Field(default_factory=list)
    workspaces: list[SessionWorkspace] = Field(default_factory=list)
    """Пространства пользователя. Переключатель показывается только если их больше одного."""
    csrf_token: str | None = None
    """Значение для заголовка X-CSRF-Token. В dev-режиме отсутствует: проверки нет."""
    must_change_password: bool = False
    """Пароль выдан администратором и должен быть сменён до работы в портале (ADR-0031)."""


class LogoutResponse(BaseModel):
    """Результат выхода. Повторный выход не ошибка — сеанса уже нет."""

    ok: bool = True


# --- локальный вход (ADR-0031) ---
#
# Пароль — только во входных схемах и только как SecretStr: в контракте он помечен
# `writeOnly`, в логах и трейсбеках печатается маской. Ни одна выходная схема пароля
# не содержит — это проверяет тест контракта.

# Проверка адреса нарочно грубая: настоящая проверка почты — письмо, которого здесь нет.
# Её роль — отсечь очевидную ошибку ввода, а допуск всё равно выдаёт администратор.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
MAX_PASSWORD_LENGTH = 256


class RegisterRequest(BaseModel):
    """Заявка на доступ к порталу."""

    email: str = Field(min_length=3, max_length=320, pattern=EMAIL_PATTERN)
    display_name: str = Field(min_length=1, max_length=200)
    password: SecretStr = Field(max_length=MAX_PASSWORD_LENGTH)


class RegisterResponse(BaseModel):
    """Заявка принята.

    Ответ одинаков для нового адреса и для уже известного: иначе форма регистрации
    отвечала бы на вопрос «есть ли у портала такой пользователь» кому угодно.
    """

    status: Literal["pending"] = "pending"


class PasswordLoginRequest(BaseModel):
    """Вход по почте и паролю."""

    email: str = Field(min_length=3, max_length=320)
    password: SecretStr = Field(max_length=MAX_PASSWORD_LENGTH)


class PasswordLoginResponse(BaseModel):
    """Вход выполнен, cookie сеанса выставлены ответом."""

    must_change_password: bool
    """Пароль выдан администратором: интерфейс сначала ведёт на смену пароля."""


class ChangePasswordRequest(BaseModel):
    """Смена собственного пароля. Текущий пароль обязателен и при выданном администратором."""

    current_password: SecretStr = Field(max_length=MAX_PASSWORD_LENGTH)
    new_password: SecretStr = Field(max_length=MAX_PASSWORD_LENGTH)


class ChangePasswordResponse(BaseModel):
    """Пароль сменён. Прочие сеансы пользователя отозваны, текущий продолжает работать."""

    ok: bool = True


# ------------------------------------------------------- пользователи и доступ (админка)


class AdminUserRead(BaseModel):
    """Пользователь в административном списке.

    Пароля и его хеша здесь нет ни в каком виде — только признаки, нужные решению
    администратора: локальный ли вход, заблокирован ли перебором, ждёт ли смены пароля.
    """

    id: uuid.UUID
    email: str | None
    display_name: str | None
    is_local: bool
    """Вход по паролю портала, а не через внешний провайдер."""
    approval_status: ApprovalStatus
    is_active: bool
    is_platform_admin: bool
    must_change_password: bool
    locked_until: datetime | None
    last_login_at: datetime | None
    created_at: datetime
    memberships: list[SessionWorkspace] = Field(default_factory=list)


class AdminWorkspaceRead(ApiModel):
    """Рабочее пространство для выбора при выдаче доступа."""

    id: uuid.UUID
    slug: str
    name: str
    status: WorkspaceStatus


class UserApproveRequest(BaseModel):
    """Одобрение заявки: доступ выдаётся сразу в конкретное пространство с конкретной ролью."""

    workspace_id: uuid.UUID
    role: Role


class UserMembershipRequest(BaseModel):
    """Назначение или смена роли пользователя в пространстве."""

    workspace_id: uuid.UUID
    role: Role


class AdminSetPasswordRequest(BaseModel):
    """Временный пароль от администратора. Пользователь обязан сменить его при входе."""

    password: SecretStr = Field(max_length=MAX_PASSWORD_LENGTH)


# ------------------------------------------------------------------ контур управления


class SettingStateRead(BaseModel):
    """Настройка вместе с действующим значением и его происхождением.

    Определение и значение в одном ответе намеренно: страница настроек строится из
    метаданных реестра, а не из зашитой в интерфейс копии списка.
    """

    key: str
    title: str
    description: str
    category: str
    value_type: str
    value: SettingValueJson
    default_value: SettingValueJson
    source: ValueSource
    """default | system | workspace | deployment — где значение задано на самом деле."""
    allowed_scopes: list[OverrideScope]
    editable: bool
    """False — значение задано окружением и из портала не меняется."""
    restart_required: bool
    is_secret: bool
    minimum: int | None = None
    maximum: int | None = None
    choices: list[str] = Field(default_factory=list)
    updated_by: str | None = None
    updated_at: str | None = None


class SettingOverrideWrite(BaseModel):
    scope: OverrideScope
    value: SettingValueJson


class FlagStateRead(BaseModel):
    """Флаг вместе с тем, откуда взялось его значение и можно ли его трогать."""

    key: str
    title: str
    description: str
    stage: str
    effective: bool
    default: bool
    source: ValueSource
    reason: str
    admin_editable: bool
    """False — возможность не готова. Право есть, включать нечего."""
    workspace_scoped: bool
    follows_configuration: bool


class FlagOverrideWrite(BaseModel):
    scope: OverrideScope
    enabled: bool
    reason: Annotated[str | None, Field(default=None, max_length=500)] = None


class AuditEventRead(ApiModel):
    """Запись журнала. Только чтение: операций изменения у журнала нет вовсе."""

    id: uuid.UUID
    created_at: datetime
    actor_label: str | None
    actor_role: str | None
    workspace_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: str | None
    result: AuditResult
    error_code: str | None
    before_summary: dict[str, Any] | None
    after_summary: dict[str, Any] | None
    request_id: str | None


class TenderHubStatusRead(BaseModel):
    """Состояние интеграции. Ключ не показывается ни в каком виде — только факт наличия."""

    configured: bool
    credential_state: Literal["configured", "missing"]
    base_url: str
    """Адрес внешней системы. Не секрет: он есть в документации вендора."""
    linked_project_count: int


class TenderHubProbeRead(BaseModel):
    """Результат явной проверки связи. Выполняется по кнопке, а не при открытии страницы."""

    ok: bool
    checked_at: datetime
    duration_ms: float = Field(ge=0)
    error_code: str | None = None
    tender_count: int | None = None


class TenderBindingPreviewRead(BaseModel):
    """Предпросмотр перепривязки: что было, что станет и что мешает."""

    project_id: uuid.UUID
    current_external_id: str | None
    current_external_ref: str | None
    target_external_id: str
    target_external_ref: str | None
    target_title: str
    target_client_name: str | None
    conflicting_project_id: uuid.UUID | None
    conflicting_project_name: str | None
    is_noop: bool


class TenderRebindRequest(BaseModel):
    tender_id: Annotated[str, Field(min_length=1, max_length=128)]
    confirm: bool = False
    """Подтверждение обязательно: перепривязка не должна происходить с одного нажатия."""


class WorkerRead(BaseModel):
    """Исполнитель заданий. Показывается в эксплуатации, а не пользователю."""

    id: str
    host: str
    pid: int
    version: str
    started_at: datetime
    heartbeat_at: datetime
    current_job_id: uuid.UUID | None
    is_alive: bool
    """Пульс свежее порога. Считается сервером: у клиента свои часы."""


class AdminJobRead(ApiModel):
    """Задание в эксплуатационном виде.

    Отдельно от `JobRead`: пользователю не нужны попытки и исполнитель, а администратору
    без них не разобрать, почему задание висит. Полезная нагрузка сюда не попадает —
    в ней лежат идентификаторы и пути, а не то, что стоит показывать целиком.
    """

    id: uuid.UUID
    project_id: uuid.UUID | None
    project_name: str | None = None
    """Имя проекта. Заполняется только в списке заданий, в остальных ответах пусто."""
    workspace_id: uuid.UUID | None
    """Пусто — задание общесистемное: оно вне арендаторов и не видно ни одному из них."""
    scope: JobScope
    """Область видимости. Выводится из пары идентификаторов, отдельной колонки в базе нет."""
    job_type: JobType
    status: JobStatus
    progress: float | None
    stage: str | None
    error_code: str | None
    error_message: str | None
    attempt: int
    max_attempts: int
    worker_id: str | None
    lease_expires_at: datetime | None
    heartbeat_at: datetime | None
    available_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime
    is_retryable: bool
    """Считается сервером по коду отказа: битый архив повтором не чинится."""


class AdminJobsCancelRequest(BaseModel):
    """Массовая отмена заданий: выбранные по идентификаторам либо вся активная очередь.

    Ровно одно из двух: непустой `job_ids` или `all_active=true`. Пустое тело отменило бы
    ничего, а оба сразу — неясно, чего хотел вызывающий.
    """

    job_ids: Annotated[list[uuid.UUID] | None, Field(max_length=500)] = None
    all_active: bool = False
    project_id: uuid.UUID | None = None
    """Сужает отмену до проекта: и для `all_active`, и для `job_ids`."""

    @model_validator(mode="after")
    def _exactly_one_selector(self) -> AdminJobsCancelRequest:
        has_ids = bool(self.job_ids)
        if has_ids == self.all_active:
            raise ValueError("Укажите ровно одно: непустой job_ids или all_active=true")
        return self


class AdminJobsCancelResult(BaseModel):
    """Итог массовой отмены."""

    cancelled: int
    skipped: int
    """Запрошенные `job_ids`, которые не найдены, не видны или уже завершены."""
    cancelled_ids: list[uuid.UUID]


class JobStatsRead(BaseModel):
    """Счётчики очереди для панели обзора."""

    queued: int
    running: int
    failed_recently: int
    """Отказы за сутки. Ноль здесь — это ноль, а не «не измеряли»."""
    workers_alive: int
    workers_total: int


class ModelSpecRead(BaseModel):
    """Одна модель у поставщика."""

    model_id: str
    capabilities: list[str]
    context_tokens: int
    max_output_tokens: int


class ModelProviderRead(BaseModel):
    """Поставщик моделей в административном виде.

    Поля под значение ключа здесь нет. Наружу уходит имя переменной окружения и признак
    «задана» — маскировать нечего там, где нечего показывать (промт 07).
    """

    id: str
    name: str
    kind: ProviderKind
    policy: DataPolicy
    """local_only | remote_allowed | restricted_data — куда позволено уходить данным."""
    endpoint_label: str
    base_url: str
    timeout_seconds: float
    max_concurrency: int
    enabled: bool
    is_usable: bool
    """Включён и готов: поставщику с ключом без ключа делать нечего."""
    runs_locally: bool
    credential_env: str | None
    credential_configured: bool | None
    models: list[ModelSpecRead]


class ModelProviderProbeRead(BaseModel):
    """Результат явной проверки связи. Задержка появляется только здесь и только по кнопке."""

    provider_id: str
    status: Literal["healthy", "unavailable"]
    checked_at: datetime
    latency_ms: float = Field(ge=0)
    detail: str | None = None


class ComponentDiagnosticsRead(BaseModel):
    """Состояние одного компонента установки.

    `source` показывается рядом со статусом намеренно: «в порядке» без ответа на вопрос
    «когда и откуда это известно» — половина сведений.
    """

    name: str
    title: str
    status: ProbeStatus
    source: ProbeSource
    checked_at: datetime
    duration_ms: float | None = None
    detail: str | None = None
    remediation: str | None = None
    """Что сделать. Команда или действие — но никогда не учётные данные."""
    facts: dict[str, str] = Field(default_factory=dict)


class DiagnosticsReport(BaseModel):
    """Сводка по установке. Итог считается по обязательным компонентам."""

    status: ProbeStatus
    generated_at: datetime
    components: list[ComponentDiagnosticsRead]


# --------------------------------------------------------------------------- проекты


class ProjectNameMixin(BaseModel):
    """Имя проекта обрезается до проверки длины.

    Иначе строка из одних пробелов проходит min_length и превращается в пустое имя
    уже после сохранения.
    """

    @field_validator("name", mode="before", check_fields=False)
    @classmethod
    def _strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ProjectCreate(ProjectNameMixin):
    name: Annotated[str, Field(min_length=1, max_length=200)]


class ProjectUpdate(ProjectNameMixin):
    name: Annotated[str | None, Field(default=None, min_length=1, max_length=200)] = None
    status: ProjectStatus | None = None


class ProjectRead(ApiModel):
    id: uuid.UUID
    name: str
    status: ProjectStatus
    source: ProjectSource
    """Откуда взялся проект: заведён руками или подтянут из внешней системы."""
    external_ref: str | None
    """Человекочитаемая ссылка на источник — номер тендера. Идентификатор наружу не нужен."""
    created_at: datetime
    updated_at: datetime


class ProjectJobSummary(ApiModel):
    """Состояние последнего задания проекта.

    Компактнее полного JobRead: список проектов не должен тащить служебные поля,
    которые в нём всё равно не показать.
    """

    id: uuid.UUID
    job_type: JobType
    status: JobStatus
    progress: float | None
    stage: str | None
    error_code: str | None
    finished_at: datetime | None


class ProjectSummary(ProjectRead):
    """Проект вместе с производными счётчиками — то, что нужно списку и карточке.

    Последнее задание отдаётся здесь же: иначе, чтобы увидеть ход импорта, пришлось бы
    открывать каждый проект по очереди.
    """

    document_count: int = Field(ge=0)
    sheet_count: int = Field(ge=0)
    last_job: ProjectJobSummary | None = None


# --------------------------------------------------------------------------- документы


class DocumentRead(ApiModel):
    id: uuid.UUID
    project_id: uuid.UUID
    display_name: str
    discipline: str | None
    document_kind: DocumentKind
    include_in_calc: bool
    include_in_calc_override: bool | None = None
    created_at: datetime
    updated_at: datetime


class DocumentUpdate(BaseModel):
    """Изменение настроек документа (включение или исключение из расчёта)."""

    include_in_calc: bool | None = None


class DocumentRevisionRead(ApiModel):
    id: uuid.UUID
    document_id: uuid.UUID
    revision_label: str | None
    source_filename: str
    source_mime: str
    source_size: int
    source_sha256: str
    processing_status: ProcessingStatus
    processing_error_code: str | None
    geometry_status: GeometryStatus
    """Состояние извлечения канонической геометрии страниц.

    Отвечает на вопрос «почему у листа нет геометрии» без обращения к журналу заданий:
    не извлекали, извлекаем, готово или не удалось — это разные экраны (ADR-0016).
    """
    geometry_error_code: str | None
    sheet_count: int = Field(ge=0)
    """Сколько листов уже создано у этой ревизии.

    Открывать рабочую область нечем, пока листов нет, поэтому счётчик едет вместе с
    ревизией: иначе клиент был бы вынужден спрашивать листы каждой ревизии по очереди,
    только чтобы решить, показывать ли кнопку «Открыть».
    """
    source_metadata: dict[str, Any]
    created_at: datetime

    @classmethod
    def of(cls, revision: DocumentRevision, sheet_count: int) -> DocumentRevisionRead:
        """Собирает ответ из ревизии и посчитанного отдельно числа листов."""
        return cls(
            id=revision.id,
            document_id=revision.document_id,
            revision_label=revision.revision_label,
            source_filename=revision.source_filename,
            source_mime=revision.source_mime,
            source_size=revision.source_size,
            source_sha256=revision.source_sha256,
            processing_status=revision.processing_status,
            processing_error_code=revision.processing_error_code,
            geometry_status=revision.geometry_status,
            geometry_error_code=revision.geometry_error_code,
            sheet_count=sheet_count,
            source_metadata=revision.source_metadata,
            created_at=revision.created_at,
        )


class RecognitionArtifactRead(ApiModel):
    id: uuid.UUID
    revision_id: uuid.UUID
    artifact_kind: ArtifactKind
    schema_version: int | None
    sha256: str
    source_filename: str
    metadata: dict[str, Any] = Field(validation_alias="artifact_metadata")
    created_at: datetime


class ContentUrl(BaseModel):
    """Ссылка на файл ревизии прямо из хранилища.

    API не проксирует бинарные данные: документ на 50–500 МБ не должен проходить через
    процесс приложения (ADR-0002).
    """

    url: str
    expires_in: int = Field(gt=0)
    filename: str
    content_type: str


# --------------------------------------------------------------------------- листы и области


class SheetRead(ApiModel):
    id: uuid.UUID
    revision_id: uuid.UUID
    page_index: int
    page_label: str | None
    width_px: int | None
    height_px: int | None
    rotation: int
    region_count: int = Field(ge=0)
    title: str | None = Field(
        default=None,
        description="Название листа из штампа распознавалки; нет штампа — null",
    )


class PageGeometryRead(ApiModel):
    """Каноническая геометрия страницы (ADR-0016).

    Пространство `pdf_display_points_top_left`: точка PDF, начало в левом верхнем углу,
    поворот **уже учтён** в отображаемых размерах. Поэтому перевод из нормализованных
    координат — умножение, без повторного поворота.

    Размеры и рамки передаются строками: `JSON.parse` превращает число в float64, и
    каноническая десятичная запись, на которой построен отпечаток, теряется.
    """

    sheet_id: uuid.UUID
    coordinate_space: str
    display_width_pt: Decimal
    display_height_pt: Decimal
    pdf_rotation: int
    media_box: list[str]
    """Рамки в исходном пространстве PDF: начало внизу слева, поворот не применён.

    Диагностика и происхождение, а не короткий путь к измерению: отображаемая страница —
    это crop_box, пересечённый с media_box и повёрнутый.
    """
    crop_box: list[str]
    parser_name: str
    parser_version: str
    source_sha256: str
    geometry_fingerprint: str
    """Отпечаток содержимого: одним сравнением отвечает, та ли это геометрия."""
    extracted_at: datetime


# --------------------------------------------------------------------------- обмеры


class TakeoffItemRead(ApiModel):
    """Строка списка обмеров (ADR-0019)."""

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    code: str | None
    geometry_type: GeometryType
    display_unit: QuantityUnit
    """Выводится из типа геометрии, а не задаётся: иначе площадь однажды покажется в метрах."""
    color_key: str
    ordinal: int
    archived_at: datetime | None
    """Заполнено — строка в архиве и новых измерений не принимает."""
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class TakeoffItemCreate(BaseModel):
    name: Annotated[str | None, Field(default=None, min_length=1, max_length=200)] = None
    """Пусто — название придумывает сервер: «Линия 1», «Площадь 2».

    Клиент так не умеет: имена уникальны в проекте вместе с архивными строками, а их в
    обычном списке нет — промах вернулся бы отказом базы, а не понятной ошибкой.
    """
    geometry_type: GeometryType
    code: Annotated[str | None, Field(default=None, max_length=64)] = None
    color_key: Annotated[str | None, Field(default=None, max_length=32)] = None
    """Ключ палитры темы. Единица показа сюда не входит — она следует из типа."""


class TakeoffItemUpdate(BaseModel):
    """Изменяемые поля строки.

    Типа геометрии здесь нет: сменить его у строки с измерениями значило бы объявить
    посчитанные точки площадями.
    """

    name: Annotated[str | None, Field(default=None, min_length=1, max_length=200)] = None
    code: Annotated[str | None, Field(default=None, max_length=64)] = None
    color_key: Annotated[str | None, Field(default=None, max_length=32)] = None
    ordinal: int | None = None


class MeasurementRead(ApiModel):
    """Геометрия обмера на листе."""

    id: uuid.UUID
    takeoff_item_id: uuid.UUID
    sheet_id: uuid.UUID
    geometry_type: GeometryType
    points: list[list[float]]
    """Нормализованные точки листа: [[x, y], …] от левого верхнего угла, значения в [0, 1].
    У многоугольника — внешний контур."""
    holes: list[list[list[float]]] = Field(default_factory=list)
    """Отверстия многоугольника: кольца в том же каноне, что `points` (ADR-0026). Пусто у прочих
    типов и у многоугольника без отверстий."""
    source: MeasurementSource
    scale_calibration_id: uuid.UUID | None
    """Та калибровка, по которой посчитано, а не действующая сейчас (ADR-0018)."""
    version: int
    """Растёт на каждое изменение. Передаётся обратно при правке — иначе 409."""
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class MeasurementCreate(BaseModel):
    takeoff_item_id: uuid.UUID
    points: MeasurementPoints
    holes: MeasurementHoles = Field(default_factory=list)
    """Отверстия многоугольника (ADR-0026). У прочих типов — только пустой список."""
    scale_calibration_id: uuid.UUID | None = None
    """Пусто — берётся действующая калибровка листа, если она есть."""

    @model_validator(mode="after")
    def _holes_are_bounded(self) -> MeasurementCreate:
        _bounded_hole_points(self.holes)
        return self


class MeasurementBatchCreate(BaseModel):
    """Пакетная постановка точек.

    Нужна счёту: пользователь ставит метки подряд, и ждать ответа сервера на каждый щелчок
    он не должен. Предел размера жёсткий — пакет без предела становится способом положить
    сервер одним запросом.
    """

    takeoff_item_id: uuid.UUID
    items: Annotated[list[MeasurementPoints], Field(min_length=1, max_length=MAX_MEASUREMENT_BATCH)]
    scale_calibration_id: uuid.UUID | None = None


class MeasurementUpdate(BaseModel):
    """Правка геометрии с проверкой версии.

    Версия обязательна: без неё старый клиент молча перетёр бы чужую правку.
    """

    points: MeasurementPoints
    holes: MeasurementHoles | None = None
    """Отверстия. Не передано — остаются прежние: клиент, тянущий вершину контура, не обязан
    знать про отверстия, а стереть их молча было бы потерей чужой работы."""
    version: Annotated[int, Field(ge=1)]

    @model_validator(mode="after")
    def _holes_are_bounded(self) -> MeasurementUpdate:
        _bounded_hole_points(self.holes)
        return self


class MeasurementQuantityRead(ApiModel):
    """Величина одного измерения вместе с происхождением.

    Числа передаются строками, как и коэффициент калибровки: `JSON.parse` превратил бы их
    в float64 и потерял точную десятичную запись, по которой величину проверяют.

    Показ и канон лежат рядом намеренно. Метры — это отображение, и обратный пересчёт из
    округлённых метров уже не даст исходного (ADR-0017).
    """

    measurement_id: uuid.UUID
    takeoff_item_id: uuid.UUID
    state: QuantityState
    """`ready` — величина есть. `unavailable_*` — не ноль, а отсутствие основания.
    `invalid_geometry` — контур недействителен, площади у него нет."""
    geometry_issue: GeometryIssueCode | None = None
    """Почему контур недействителен — при `invalid_geometry`, иначе пусто (ADR-0026)."""

    value: Decimal | None
    unit: QuantityUnit
    canonical_value: Decimal | None
    canonical_unit: str

    # --- происхождение: без него величину нечем объяснить (ADR-0008) ---
    rule_key: str
    """Правило с версией: `count.v1`, `length.v1`, `area.v1`, `area_with_holes.v1`."""
    rule_version: str
    page_geometry_fingerprint: str | None
    scale_calibration_id: uuid.UUID | None
    """Та калибровка, по которой посчитано, а не действующая сейчас."""
    input_fingerprint: str
    """Отпечаток входа. Изменилась геометрия или коэффициент — отпечаток другой."""
    verification_state: VerificationState


class TakeoffItemQuantityRead(ApiModel):
    """Итог по строке обмера в пределах одного листа."""

    takeoff_item_id: uuid.UUID
    unit: QuantityUnit
    canonical_unit: str
    value: Decimal
    canonical_value: Decimal
    rule_key: str
    """Правило итога. Если в строке смешаны правила (многоугольники с отверстиями и без), —
    их ключи через «+» по алфавиту: итог честно называет всё, чем посчитан."""
    measurement_count: int
    """Сколько измерений вошло в итог."""
    unavailable_count: int
    """Сколько не вошло: у них нет масштаба или геометрии. Нулями они не считаются."""
    invalid_count: int = 0
    """Сколько не вошло, потому что контур недействителен (ADR-0026). Отдельно от
    `unavailable_count`: нет масштаба — это про лист, недействительный контур — про фигуру."""


class SheetQuantitiesRead(ApiModel):
    """Величины открытого листа.

    Область указана явно — лист и его ревизия. Итог по документу складывал бы измерения
    разных ревизий и посчитал бы одни и те же двери дважды (ADR-0019).
    """

    sheet_id: uuid.UUID
    revision_id: uuid.UUID
    page_geometry_fingerprint: str | None
    measurements: list[MeasurementQuantityRead]
    totals: list[TakeoffItemQuantityRead]


class ScaleCalibrationRead(ApiModel):
    """Калибровка масштаба листа (ADR-0018).

    Числа передаются строками: `JSON.parse` превратил бы их в float64 и потерял точную
    десятичную запись, по которой калибровку проверяют.
    """

    id: uuid.UUID
    sheet_id: uuid.UUID
    scope_kind: ScaleScopeKind
    mm_per_pt: Decimal
    """Сколько миллиметров мира в одной точке PDF. Единственное, что нужно для расчёта."""

    # --- доказательство: без него коэффициент нечем проверить ---
    point_a_x: Decimal
    point_a_y: Decimal
    point_b_x: Decimal
    point_b_y: Decimal
    input_value: Decimal
    """Что именно набрал человек — до приведения к миллиметрам."""
    input_unit: LengthUnit
    known_distance_mm: Decimal
    page_distance_pt: Decimal
    page_geometry_fingerprint: str

    source: ScaleSource
    verification_state: VerificationState
    is_default: bool
    """Действующая калибровка листа: предлагается новым измерениям."""
    supersedes_id: uuid.UUID | None
    created_by: uuid.UUID | None
    verified_by: uuid.UUID | None
    verified_at: datetime | None
    created_at: datetime


class ScaleCalibrationCreate(BaseModel):
    """Запрос на ручную калибровку.

    Коэффициент сюда не передаётся и не принимается: его считает сервер из точек и
    канонической геометрии страницы. Иначе величину можно было бы задать запросом.
    """

    point_a: Annotated[list[Decimal], Field(min_length=2, max_length=2)]
    """Первая точка в нормализованных координатах листа: [x, y] в диапазоне [0, 1]."""
    point_b: Annotated[list[Decimal], Field(min_length=2, max_length=2)]
    known_distance: Annotated[Decimal, Field(gt=0)]
    """Известный размер, как он подписан на чертеже."""
    unit: LengthUnit = LengthUnit.MM
    make_default: bool = True
    supersedes_id: uuid.UUID | None = None
    """Какую калибровку эта заменяет. Ссылка, а не удаление: цепочка версий остаётся."""


class ScaleVerificationWrite(BaseModel):
    """Подтверждение калибровки или снятие подтверждения."""

    state: VerificationState


class RegionRead(ApiModel):
    """Область распознавания.

    coords_norm — [x0, y0, x1, y1] от левого верхнего угла листа, значения в [0, 1].
    Перевод в экранные координаты выполняет клиент при отрисовке (ADR-0008).
    """

    id: uuid.UUID
    sheet_id: uuid.UUID
    external_block_id: str
    ordinal: int | None
    block_type: str
    shape_type: RegionShape
    coords_norm: list[float]
    polygon_points: list[list[float]] | None
    recognition_status: str | None
    raw_content_md: str | None
    legacy_metadata: dict[str, Any]


# --------------------------------------------------------------------------- загрузка


class UploadedFileType(ApiModel):
    """Что портал умеет делать с файлом такого расширения."""

    extension: str
    document_kind: DocumentKind
    capability: str
    schedules_import: bool
    max_size_bytes: int = Field(gt=0)


class UploadRead(BaseModel):
    """Результат загрузки.

    is_duplicate означает, что такой файл в проекте уже был: возвращается прежняя ревизия,
    вторая копия не создаётся.
    """

    document: DocumentRead
    revision: DocumentRevisionRead
    job: JobRead | None
    is_duplicate: bool

    @classmethod
    def from_outcome(cls, outcome: UploadOutcome) -> UploadRead:
        return cls(
            document=DocumentRead.model_validate(outcome.document),
            revision=DocumentRevisionRead.of(outcome.revision, outcome.sheet_count),
            job=JobRead.model_validate(outcome.job) if outcome.job else None,
            is_duplicate=outcome.is_duplicate,
        )


# --------------------------------------------------------------------------- задания


class JobRead(ApiModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    job_type: JobType
    status: JobStatus
    progress: float | None
    stage: str | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class TenderBriefRead(BaseModel):
    """Тендер TenderHUB в том виде, в каком его показывает портал.

    Сметные строки и суммы сюда не входят: портал на Stage 1 не ведёт расчёт, и
    показывать чужие деньги как свой результат нельзя (границы этапа в CLAUDE.md).
    """

    id: str
    tender_number: str | None
    title: str
    client_name: str | None
    version: int | None
    construction_scope: str | None
    submission_deadline: str | None
    updated_at: str | None
    imported_project_id: uuid.UUID | None
    """Проект портала, уже созданный по этому тендеру. None — тендер ещё не подключён."""
    same_number_project_id: uuid.UUID | None
    """Проект, уже занявший номер этого тендера под другой строкой HUBTender.

    Другая версия того же номера добавляется в этот проект версией тендера, а не создаёт
    новый проект (ADR-0035). Пусто, если у строки есть собственный проект или номер свободен.
    """


class TenderImport(BaseModel):
    """Запрос на создание проекта по тендеру."""

    tender_id: Annotated[str, Field(min_length=1, max_length=128)]
    name: Annotated[str | None, Field(default=None, max_length=200)] = None
    """Имя проекта. Пусто — берётся из тендера."""
