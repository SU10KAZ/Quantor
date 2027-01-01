"""Типизированная конфигурация из переменных окружения.

Умолчания рассчитаны на локальный стек из infra/docker-compose.yml, поэтому портал
запускается без .env. Секреты хранятся в SecretStr, чтобы не утекать в логи и трейсбеки.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import AliasChoices, AwareDatetime, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# apps/api/app/core/config.py -> apps/api/app/core -> app -> api -> apps -> корень репозитория
REPO_ROOT = Path(__file__).resolve().parents[4]
API_ROOT = Path(__file__).resolve().parents[2]

# Способ входа. `dev` — фиксированная личность без проверки, `oidc` — внешний провайдер
# (ADR-0012), `local` — свой вход по почте и паролю с одобрением администратора (ADR-0031).
AuthMode = Literal["dev", "oidc", "local"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", API_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: Literal["local", "test", "staging", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Портал (3000) и админка (3001): те же адреса, что в example.env.
    api_cors_origins: str = (
        "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3001,http://127.0.0.1:3001"
    )

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "quantor"
    postgres_user: str = "quantor"
    postgres_password: SecretStr = SecretStr("quantor_dev_password")

    s3_endpoint_url: str = "http://localhost:9000"
    s3_region: str = "us-east-1"
    s3_access_key_id: str = "quantor_dev"
    s3_secret_access_key: SecretStr = SecretStr("quantor_dev_secret")
    s3_bucket: str = "quantor-dev"
    s3_use_path_style: bool = True
    # Адрес хранилища, каким его видит браузер. Ссылки на файлы подписываются под него,
    # а API и воркер ходят в хранилище по внутреннему `s3_endpoint_url`. Пусто — адрес один:
    # так работает локальный стенд, где MinIO виден браузеру напрямую.
    s3_public_endpoint_url: str = ""

    # Таймаут проверок готовности, чтобы /health/ready не висел на недоступной зависимости.
    readiness_timeout_seconds: float = Field(default=3.0, gt=0)

    # Время жизни ссылки на файл ревизии. Просмотрщик открывает документ надолго, поэтому
    # ссылка должна пережить сеанс работы, но не превращаться в постоянную публичную.
    content_url_ttl_seconds: int = Field(default=3600, gt=0, le=24 * 3600)

    # Ограничения приёма файлов. Эталонный архив распознавалки — 47 МБ, документы бывают
    # в разы больше, поэтому предел с запасом и настраивается окружением.
    max_upload_size_bytes: int = Field(default=1024 * 1024 * 1024, gt=0)

    # Предел JSON-тела запроса. Файлы сюда не попадают: они приходят потоком с собственным
    # ограничением. Самый крупный законный JSON — пакет измерений: 200 фигур по 10 000 точек
    # не бывает, но даже сотня тысяч пар координат укладывается в пару мегабайт. Предел
    # нужен не ради этих запросов, а против запроса, который никто не собирался посылать.
    max_json_body_bytes: int = Field(default=4 * 1024 * 1024, gt=0)

    # Пределы для недоверенного архива распознавалки. Эталонный пакет — 4 файла и 52 МБ
    # в распакованном виде, так что запас многократный.
    archive_max_files: int = Field(default=64, gt=0)
    archive_max_total_bytes: int = Field(default=2 * 1024**3, gt=0)
    archive_max_file_bytes: int = Field(default=1024**3, gt=0)
    archive_max_compression_ratio: int = Field(default=200, gt=1)

    # Предел времени на запрос к базе. Без него зависший запрос держит соединение
    # и рабочий поток приложения до бесконечности.
    database_statement_timeout_seconds: float = Field(default=15.0, gt=0)

    # --- TenderHUB ---
    #
    # Ключ читается из окружения и нигде больше не появляется: ни в логе, ни в ответе API,
    # ни в сгенерированном клиенте. Наружу уходит только признак «интеграция настроена».
    #
    # Имя переменной — то, под которым ключ уже лежит в .env; вендорская документация
    # называет её TENDERHUB_API_KEY, поэтому принимаем оба варианта.
    tenderhub_api_url: str = "https://gp.su10.ru"
    tenderhub_api_token: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("TENDERHUB_API_TOKEN", "TENDERHUB_API_KEY"),
    )
    tenderhub_timeout_seconds: float = Field(default=20.0, gt=0)

    # --- поставщики моделей ---
    #
    # JSON-массив описаний. Задаётся развёртыванием: адрес модели и ключ к ней относятся
    # к устройству установки, а не к продуктовым настройкам (промт 07). Ключи здесь не
    # хранятся — только имя переменной окружения, в которой лежит ключ.
    model_providers: str = ""

    # --- исполнение заданий ---
    #
    # `worker` — задания забирает отдельный процесс (`python -m app.worker`).
    # `inline` — прежнее поведение Stage 1: фоновая задача внутри процесса API. Оставлен
    # для запуска без воркера и для тестов, которые выполняют задание явно.
    job_executor: Literal["worker", "inline"] = "worker"

    worker_poll_interval_seconds: float = Field(default=1.0, gt=0)
    # Срок владения заданием. Пульс шлётся втрое чаще: одна пропущенная отметка не должна
    # приводить к тому, что задание отберут у живого исполнителя.
    worker_lease_seconds: int = Field(default=60, gt=0)
    worker_concurrency: int = Field(default=1, gt=0)
    worker_retry_base_seconds: int = Field(default=15, gt=0)
    worker_retry_max_seconds: int = Field(default=900, gt=0)
    # Через сколько молчания исполнитель считается мёртвым. Втрое больше аренды.
    worker_stale_after_seconds: int = Field(default=180, gt=0)

    # Разбор паспорта листа (ADR-0043) идёт подпроцессом на каждый PDF: предел адресного
    # пространства (RLIMIT_AS) и время. Превышение - ошибка файла, а не гибель исполнителя.
    sheet_passport_parse_memory_mb: int = Field(default=1024, ge=64, le=16384)
    sheet_passport_parse_timeout_seconds: float = Field(default=600.0, gt=0)
    # Предел распакованного текста страниц одной ревизии (В1): защита от gzip-бомбы.
    sheet_passport_page_text_max_mb: int = Field(default=256, ge=1, le=4096)

    # --- PDF -> CAD (app/cad_worker, ADR-0036) ---
    #
    # Боевой гейт маршрутов — флаг пространства `cad.export`, а не эта настройка.
    # `cad_qa_enabled` — только QA-режим local/test (вне них валидатор ниже роняет запуск).
    # Исполнитель стартует, если движок сконфигурирован. Движок — отдельный интерпретатор
    # с закреплёнными зависимостями и SHA-закреплённый архив; в процесс API ни PyMuPDF,
    # ни Shapely не импортируются.
    cad_qa_enabled: bool = False
    cad_engine_python: str = ""
    cad_engine_runner: str = ""
    cad_engine_archive: str = ""
    # Пусто — системный каталог временных файлов + quantor-cad.
    cad_work_root: str = ""
    cad_total_timeout_seconds: int = Field(default=2700, ge=10, le=7200)
    # Предел адресного пространства конвертации (RLIMIT_AS раннера). 3072 не хватало крупным листам
    # (1 этаж корпуса с подземкой — `std::bad_alloc`); 6144 — как в compose и deploy/README.
    cad_max_memory_mb: int = Field(default=6144, ge=256, le=16384)
    # Аудит армирования (ADR-0079) выполняется в отдельном HTTP-сервисе.
    cad_rebar_audit_worker_url: str = ""
    cad_rebar_audit_timeout_s: int = Field(default=30, gt=0)
    cad_rebar_audit_memory_mb: int = Field(default=1024, gt=0)
    cad_rebar_audit_max_nodes: int = Field(default=20000, gt=0)
    # Генераторы CAD (трассы и зоны `cad_mep`, конструкции `cad_walls`) живут в репозитории движка
    # и закреплены в `tools/cad_engine/pins.json` (раздел `generators`, ADR-0036 п. 8, ADR-0038).
    # API читает оттуда только версию генератора и sha256 параметров; пусто — pins.json в корне
    # репозитория (/app в образах). Каталог генераторов `cad_generators_root` (в нём лежат
    # `cad_mep/` и `cad_walls/`, как в репозитории движка) нужен только исполнителю: пусто и нет
    # явного `cad_mep_runner` / `cad_walls_runner` — генератор не настроен. Файл параметров
    # исполнитель читает по `cad_mep_params` / `cad_walls_params` (пусто — внутри
    # `cad_generators_root`) и сверяет с pins: генератор в образе не совпал с пином - отказ задания.
    cad_engine_pins: str = ""
    cad_generators_root: str = ""
    cad_mep_runner: str = ""
    cad_mep_params: str = ""
    cad_walls_runner: str = ""
    cad_walls_params: str = ""
    cad_review_pilot: str = ""
    cad_review_ssh_config: str = ""
    cad_review_timeout_seconds: int = Field(default=480, ge=30, le=1800)
    # ИИ-проверка вида (`cad_ai_review`): JSON пилота `AiLoopPilot`; SSH - `cad_review_ssh_config`.
    cad_ai_loop: str = ""
    # Отдельные профили ручного запуска. Права на автоход они не дают.
    cad_ai_manual_profiles: str = ""
    # Отдельное разрешение на автоматические обращения. Без профиля проекта не действует.
    cad_ai_auto_projects: frozenset[UUID] = frozenset()
    # В общем режиме для новых КР вместо накопительного бюджета пилота применяем
    # лимит одновременных заданий. Автоход платной проверки и планы АР не меняются.
    pipeline_auto_kr_all: bool = False
    pipeline_auto_facades: bool = False
    cad_ai_timeout_seconds: int = Field(default=900, ge=60, le=3600)
    # Автопайплайн (S0-A): JSON пилота `PipelineAutoPilot`; пусто или невалидно - выключен.
    pipeline_auto: str = ""
    # Кому расчёт листов начинается сам (ADR-0075). `pilot` - только проекты из `pipeline_auto`;
    # `all` - ещё и все проекты пространств с флагом `cad.export`: только расчёт планов АР, без ИИ.
    pipeline_auto_scope: Literal["pilot", "all"] = "pilot"
    # Порог режима `all`, дата и время с часовым поясом: сами считаются только версии файлов,
    # загруженные не раньше. Пусто - режим `all` не работает (ошибка в журнале): без порога
    # первая же загрузка запустила бы старые тома.
    pipeline_auto_since: AwareDatetime | None = None
    # Сколько преобразований автозапуска одновременно ждут и идут: на проект и на пространство.
    # Том АР в 100 обычно помещается, большой проект - нет (дамп боя 2026-12-25: в томе с планами
    # медиана 22 и максимум 146 планов, в проекте - от 12 до 501). Остаток запускает человек.
    pipeline_auto_max_sheets_per_project: int = Field(default=100, ge=0, le=1000)
    pipeline_auto_max_sheets_per_workspace: int = Field(default=200, ge=0, le=5000)
    # ЭОМ и СС этажа (`cad_eom`): как `cad_mep` — скрипт и параметры из каталога генераторов.
    cad_eom_runner: str = ""
    cad_eom_params: str = ""
    # Фасады АР (`cad_facades`, ADR-0048): так же, скрипт и параметры из каталога генераторов.
    cad_facades_runner: str = ""
    cad_facades_params: str = ""
    # Монолит КР (`cad_monolith`): скрипт и параметры из каталога генераторов.
    cad_monolith_runner: str = ""
    cad_monolith_params: str = ""
    # Модель здания из IFC (`cad_model`): так же скрипт и параметры из каталога генераторов.
    cad_model_runner: str = ""
    cad_model_params: str = ""
    # Свой интерпретатор: ifcopenshell и trimesh стоят отдельно от закреплённых пакетов движка
    # (lock `tools/cad_model/`), окружение остальных генераторов не меняется. Пусто — как у движка.
    cad_model_python: str = ""
    # Проверка выгрузки IFC тем же интерпретатором. Пусто — скрипт из tools/ifc_bridge.
    cad_ifc_verify_runner: str = ""
    # Разбор IFC тяжелее остальных заданий CAD: свой предел памяти (адресного пространства)
    # процесса генератора. Пять облегчённых IFC Капельского (76 МБ, 21 тыс. элементов,
    # 1,5 млн треугольников): пик 1,7 ГБ, проходят и при 3072. Выше памяти контейнера
    # cad-worker (CAD_WORKER_MEM_LIMIT, 4g) поднимать бессмысленно.
    cad_model_max_memory_mb: int = Field(default=3584, ge=256, le=16384)

    # --- вход в портал ---
    #
    # `dev` — фиксированная личность без провайдера: так работают `pnpm dev` и тесты.
    # `oidc` — настоящий провайдер. `local` — вход по почте и паролю, доступ выдаёт
    # администратор (ADR-0031). Валидатор ниже не даёт запустить `dev` вне локальной
    # среды: тихий откат к режиму без проверки — это ровно тот способ, которым портал
    # открывают наружу, не заметив.
    auth_mode: AuthMode = "dev"

    auth_cookie_name: str = "quantor_session"
    auth_csrf_cookie_name: str = "quantor_csrf"
    # Домен cookie задаётся только в бою: `admin.example.ru` и `api.example.ru` должны
    # получить общий cookie, локально же домен указывать нельзя — браузер отвергнет.
    auth_cookie_domain: str = ""
    auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    # Срок простоя: сеанс без активности дольше него гаснет. Активность продлевает
    # сеанс (скользящий срок), но не дальше `auth_session_max_lifetime_seconds`.
    # 400 суток — предел срока cookie в Chrome: выход по сроку случается только после
    # 400 суток без единого захода, пока человек заходит — его не выбрасывает.
    auth_session_ttl_seconds: int = Field(default=400 * 24 * 3600, gt=0)
    # Абсолютный предел жизни сеанса от входа. По умолчанию 10 лет — фактически без
    # предела; оставлен как рычаг безопасности: в среде его можно сузить.
    auth_session_max_lifetime_seconds: int = Field(default=10 * 365 * 24 * 3600, gt=0)

    # Кому выдать права администратора платформы при первом входе. Список почт или
    # субъектов через запятую. Зашивать первого администратора в миграцию нельзя:
    # его идентификатор зависит от провайдера, которого на момент миграции ещё нет.
    auth_bootstrap_platform_admins: str = ""

    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: SecretStr = SecretStr("")
    # Ожидаемый получатель токена. Пусто — проверяется совпадение с client_id.
    oidc_audience: str = ""
    oidc_scopes: str = "openid profile email"
    oidc_jwks_ttl_seconds: int = Field(default=3600, gt=0)
    oidc_timeout_seconds: float = Field(default=10.0, gt=0)

    # Куда вернуть браузер после входа. Отдельно от CORS: список источников разрешает
    # запросы, а сюда уходит переадресация, и подставлять её из запроса нельзя.
    portal_base_url: str = "http://localhost:3000"

    # Вход ИИ-чатов по OAuth (ADR-0054). Издатель - `portal_base_url`. Сюда чат может вернуть
    # человека после разрешения: точный адрес или префикс, оканчивающийся на «/». Адреса этого
    # компьютера (http://localhost, 127.0.0.1 - Claude Code и другие программы) - отдельным флагом.
    oauth_redirect_uris: str = (
        "https://claude.ai/api/mcp/auth_callback,"
        "https://claude.com/api/mcp/auth_callback,"
        "https://chatgpt.com/connector_platform_oauth_redirect,"
        "https://chatgpt.com/connector/oauth/"
    )
    oauth_allow_loopback: bool = True

    # Аварийное переопределение настроек: `documents.content_url_ttl_seconds=900`.
    # Рычаг на случай, когда неудачное значение в базе положило портал и добраться до
    # админки уже нельзя. Поэтому старше базы и только для чтения из интерфейса.
    settings_overrides: str = ""

    # Переопределение флагов возможностей: `takeoff.ai=true,reports=true`.
    # Включение флага не создаёт функциональность — оно лишь перестаёт её прятать.
    feature_flags: str = ""

    @field_validator("pipeline_auto_since", mode="before")
    @classmethod
    def _blank_since(cls, value: object) -> object:
        """Пустая строка в окружении - порог не задан."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("api_cors_origins")
    @classmethod
    def _strip_origins(cls, value: str) -> str:
        return value.strip()

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.api_cors_origins.split(",") if origin.strip()]

    @property
    def oauth_redirect_allowlist(self) -> list[str]:
        return [item.strip() for item in self.oauth_redirect_uris.split(",") if item.strip()]

    @property
    def tenderhub_enabled(self) -> bool:
        """Интеграция включена ровно тогда, когда задан ключ. Отдельного флага нет намеренно:
        включённая возможность без ключа — это обещание, которое портал не выполнит."""
        return bool(self.tenderhub_api_token.get_secret_value().strip())

    @model_validator(mode="after")
    def _check_auth_is_usable(self) -> Settings:
        """Негодная настройка входа роняет запуск, а не первый запрос.

        Оба случая одинаково опасны: dev-режим вне локальной среды открывает портал всем,
        а режим OIDC без адреса провайдера обещает вход, которого не будет.
        """
        if self.auth_mode == "dev" and not self.is_local:
            raise ValueError(
                f"AUTH_MODE=dev недопустим при ENVIRONMENT={self.environment}: "
                "настройте вход (AUTH_MODE=local или AUTH_MODE=oidc с OIDC_ISSUER)"
            )
        if self.auth_mode == "oidc" and not (
            self.oidc_issuer.strip() and self.oidc_client_id.strip()
        ):
            raise ValueError("AUTH_MODE=oidc требует OIDC_ISSUER и OIDC_CLIENT_ID")
        if self.cad_qa_enabled and not self.is_local:
            raise ValueError(
                f"CAD_QA_ENABLED недопустим при ENVIRONMENT={self.environment}: это QA-режим "
                "local/test; в бою CAD открывает флаг пространства cad.export (ADR-0036)"
            )
        return self

    @property
    def is_local(self) -> bool:
        return self.environment in ("local", "test")

    @property
    def worker_heartbeat_interval_seconds(self) -> float:
        """Как часто продлевать аренду. Втрое чаще её срока — с запасом на одну потерю."""
        return max(self.worker_lease_seconds / 3, 1.0)

    @property
    def auth_cookie_secure(self) -> bool:
        """Вне локальной среды cookie уходит только по HTTPS."""
        return not self.is_local

    @property
    def s3_presign_endpoint_url(self) -> str:
        """Под какой адрес подписываются ссылки для браузера."""
        return self.s3_public_endpoint_url.strip() or self.s3_endpoint_url

    @property
    def oidc_expected_audience(self) -> str:
        return self.oidc_audience.strip() or self.oidc_client_id.strip()

    @property
    def oidc_scope_list(self) -> list[str]:
        return [scope for scope in self.oidc_scopes.split() if scope]

    @property
    def bootstrap_platform_admins(self) -> frozenset[str]:
        """Опознаватели первых администраторов, приведённые к нижнему регистру."""
        raw = self.auth_bootstrap_platform_admins.split(",")
        return frozenset(item.strip().lower() for item in raw if item.strip())

    @property
    def database_url(self) -> str:
        """DSN для SQLAlchemy async. Пароль подставляется только здесь и не логируется."""
        password = self.postgres_password.get_secret_value()
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
