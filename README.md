# Quantor

Портал автоматизированного подсчёта строительных объёмов по проектной документации. Инженер загружает чертежи, портал
разбирает комплект, помогает построить конструкции по плану и считает объёмы. Числа считает детерминированный движок, а не
нейросеть; результаты автоматики — кандидаты, пока их не подтвердил человек.

## Что умеет

Закрыты этапы 1, 1.5 и 2A: фундамент, админка и ручной обмер. Идёт этап 2B — сравнение моделей, которые строят
геометрию; параллельно развивается пилот PDF → CAD.

| Возможность                                                                          | Флаг                                      | Состояние                 |
| ------------------------------------------------------------------------------------ | ----------------------------------------- | ------------------------- |
| Проекты, документы и ревизии, загрузка PDF и распознанных пакетов, просмотр чертежей | —                                         | работает                  |
| Ручной обмер: калибровка масштаба, счёт, длины, площади с отверстиями                | `takeoff.manual`                          | пилот                     |
| PDF → CAD: стены, монолит, зоны, отделка, фасады, 3D этажа и здания, сверка с ВОР    | `cad.export`                              | пилот                     |
| Согласованность комплекта: паспорта листов, связь АР и ИОС, вопросы к документации   | `project.consistency`                     | пилот                     |
| Модель здания из IFC                                                                 | `model.import`                            | пилот                     |
| Версии тендера, обмен расчётами с TENDER                                             | `tender.versions`, `tender.exchange`      | пилот                     |
| Проекты из TenderHUB                                                                 | `integrations.tenderhub`                  | включается ключом доступа |
| Расчётный контур стадии П                                                            | `calc.portal`                             | в разработке, закрыт      |
| Автоматический подсчёт моделью, шлюз моделей, отчёты                                 | `takeoff.ai`, `models.gateway`, `reports` | закрыты                   |

Пилотные флаги по умолчанию выключены, их включают на рабочее пространство в админке. Полный реестр —
[features.py](apps/api/app/core/features.py).

## Что нужно на машине

| Инструмент | Версия           | Проверка                                                             |
| ---------- | ---------------- | -------------------------------------------------------------------- |
| Node.js    | ≥ 20.9           | `node --version`                                                     |
| pnpm       | 11.10.0          | `pnpm --version`; без установки — `npx --yes pnpm@11.10.0 <команда>` |
| Python     | 3.12 или 3.13    | `py -3.12 --version` (Windows), `python3.12 --version` (Linux/macOS) |
| Docker     | любой актуальный | `docker --version`, Docker должен быть **запущен**                   |

## Запуск с нуля

```bash
git clone https://github.com/baldmaxim/Quantor.git quantor
cd quantor

pnpm install       # зависимости Node
pnpm run setup     # окружение Python: apps/api/.venv + зависимости

pnpm infra:up      # PostgreSQL/PostGIS и MinIO в Docker
pnpm db:migrate    # миграции базы
pnpm dev           # API, исполнитель заданий, портал и админка
```

| Адрес                            | Что там                                          |
| -------------------------------- | ------------------------------------------------ |
| <http://localhost:3000>          | портал                                           |
| <http://localhost:3001>          | админка: пользователи, флаги, задания            |
| <http://localhost:8000/api/docs> | документация API                                 |
| <http://localhost:9001>          | консоль MinIO, логин и пароль — из `example.env` |

Без `.env` всё работает на локальных умолчаниях, вход — под встроенным пользователем разработчика. Чтобы изменить
настройки, скопируйте `example.env` в `.env`. На Windows то же самое запускается из меню `Quantor.cmd`.

Проверка бэкенда напрямую:

```bash
curl http://localhost:8000/health/live     # {"status":"ok"}
curl http://localhost:8000/health/ready    # состояние базы и хранилища
curl http://localhost:8000/api/v1/meta     # версии и флаги возможностей
```

### Задания CAD

`pnpm dev` не запускает `cad-worker`, поэтому локально задания PDF → CAD остаются в очереди. Исполнителю нужны движок из
отдельного репозитория [CAD_engine](https://github.com/baldmaxim/CAD_engine) и переменные `CAD_*`
([config.py](apps/api/app/core/config.py)); запуск — `node scripts/py.mjs -m app.cad_worker`. Готовое окружение собирает
[Dockerfile.cad-worker](deploy/Dockerfile.cad-worker).

### Запуск с другого компьютера

Приложения слушают `0.0.0.0`, поэтому портал доступен по сети. На машине, где он запущен, укажите в `.env` адрес хоста и
перезапустите `pnpm dev`:

```dotenv
NEXT_PUBLIC_API_BASE_URL=http://192.168.1.50:8000
API_CORS_ORIGINS=http://192.168.1.50:3000
```

## Команды

| Команда                             | Что делает                                                                              |
| ----------------------------------- | --------------------------------------------------------------------------------------- |
| `pnpm dev`                          | API, исполнитель заданий, портал и админка                                              |
| `pnpm infra:up` / `pnpm infra:down` | поднимает и останавливает PostgreSQL и MinIO                                            |
| `pnpm lint`                         | `ruff`, `eslint` и `prettier --check`                                                   |
| `pnpm typecheck`                    | `mypy` и `tsc`                                                                          |
| `pnpm test`                         | `pytest` и `vitest`; тесты базы без PostgreSQL пропускаются                             |
| `pnpm test:e2e`                     | Playwright для портала и админки (нужен `pnpm exec playwright install chromium webkit`) |
| `pnpm build`                        | генерация клиента API, сборка портала и админки                                         |
| `pnpm db:migrate`                   | накатывает миграции                                                                     |
| `pnpm api-client:generate`          | FastAPI → `openapi.json` → TypeScript-клиент; выполнять после каждого изменения API     |

Полный список — [reference.md](docs/ai/rules/reference.md), запуск одного теста — [environment.md](docs/ai/rules/environment.md).

## Структура

```text
apps/web              портал: Next.js + React + TypeScript
apps/admin            админка, отдельное приложение
apps/api              API и исполнители заданий: FastAPI + SQLAlchemy + Alembic
packages/api-client   TypeScript-клиент, генерируется из OpenAPI (не править руками)
packages/ui           общие компоненты портала и админки
tools                 офлайн-инструменты: обвязка движка CAD, пакет модели, бенчмарки, клиент API для агентов
vision                ML-контур: датасеты, обучение, оценка моделей
infra                 docker compose для разработки: PostgreSQL/PostGIS + MinIO
deploy                боевые образы, compose и скрипты выкладки
scripts               кроссплатформенные команды разработчика
docs                  решения, отчёты этапов, правила
_prompts              пакеты промтов этапов
```

Как части связаны между собой — [карта кода](docs/ai/rules/architecture.md).

## Документация

- [Правила разработки и границы этапа](AGENTS.md) — прочитать до первой правки; [состояние работ](docs/ai/STATE.md)
- [Архитектурные решения](docs/adr/README.md)
- [API для агентов и скриптов](docs/agent-api.md), [формат обмена с TENDER](docs/tender-exchange/01-format.md)
- [Выкладка на боевой сервер](deploy.md), [первичная установка](deploy/README.md)
- Отчёты: [ручной обмер, этап 2A](docs/stage2a/16-acceptance.md), [этап 2B](docs/stage2b/), [обводка CAD](docs/cad-outline/),
  [модель здания](docs/building-model/), [расчётный контур](docs/calc/)

## Если что-то не запускается

| Симптом                                  | Причина и что делать                                                             |
| ---------------------------------------- | -------------------------------------------------------------------------------- |
| `pnpm run setup` не находит Python       | поставьте 3.12, на Windows — `winget install Python.Python.3.12`                 |
| `pnpm infra:up` пишет про docker         | запустите Docker и повторите                                                     |
| порт 5432 занят локальным PostgreSQL     | в `.env` поставьте `POSTGRES_PORT=5433` и повторите `pnpm infra:up`              |
| порт 9000 занят                          | в `.env` поставьте `S3_PORT=9002` и `S3_ENDPOINT_URL=http://localhost:9002`      |
| «API недоступен» на странице проектов    | бэкенд не запущен или в `NEXT_PUBLIC_API_BASE_URL` не тот адрес                  |
| `/health/ready` отвечает `degraded`      | смотрите `components` в ответе: не подняты контейнеры или отстала схема базы     |
| `database_schema` в состоянии `outdated` | код обновился, миграции не накатаны (обычно после `git pull`): `pnpm db:migrate` |
| задание CAD не выходит из очереди        | не запущен `cad-worker`, см. «Задания CAD»                                       |
| CI падает на `api-client:check`          | выполните `pnpm api-client:generate` и закоммитьте результат                     |

## Проекты из TenderHUB

Портал умеет заводить проект по тендеру TenderHUB: на странице «Проекты» появляется
кнопка «Из TenderHUB». Из тендера берутся номер, название и заказчик — позиции ВОР и
строки смет не переносятся, расчёт остаётся в TenderHUB ([ADR-0011](docs/adr/0011-integraciya-s-tenderhub.md)).

Чтобы включить:

1. Выпустите ключ в TenderHUB: «Настройки → Доступ к API», область `tenders:read`.
   Секрет `thk_…` показывается один раз.
2. Положите его в `.env` в корне репозитория:

   ```dotenv
   TENDERHUB_API_URL=https://gp.su10.ru
   TENDERHUB_API_TOKEN=thk_...
   ```

3. Перезапустите `pnpm dev`.

Ключ читает только сервер: в браузер он не попадает и в ответах API не появляется.
Пока ключа нет, возможность `integrations.tenderhub` в `/api/v1/meta` выключена и
кнопки в интерфейсе не будет — портал не предлагает того, чего не сможет сделать.

Проверить связь, не открывая портал:

```bash
curl -s --compressed "$TENDERHUB_API_URL/api/v1/tenders/brief?is_archived=false" \
  -H "X-API-Key: $TENDERHUB_API_TOKEN"
```

Заголовок именно `X-API-Key`. `Authorization: Bearer` — путь сессии человека: исправный
ключ, посланный так, получит `401`, и перевыпуск ключа не поможет.
