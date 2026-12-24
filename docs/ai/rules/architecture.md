# Карта кода

Как связаны части репозитория. Запреты и инварианты — в [AGENTS.md](../../../AGENTS.md), здесь не повторяются. Заметка
расходится с деревом — верить дереву.

## Процессы

| Процесс      | Вход                       | Что делает                                                | В `pnpm dev` |
| ------------ | -------------------------- | --------------------------------------------------------- | ------------ |
| `api`        | `app.main:app`, :8000      | HTTP, постановка заданий                                  | да           |
| `worker`     | `python -m app.worker`     | импорт, геометрия PDF, паспорта листов, выпуск базы       | да           |
| `cad-worker` | `python -m app.cad_worker` | CAD-задания: движок и генераторы `CAD_engine`, импорт IFC | **нет**      |
| `web`        | `apps/web`, :3000          | портал                                                    | да           |
| `admin`      | `apps/admin`, :3001        | управление платформой, отдельное приложение (ADR-0013)    | да           |

`api`, `worker` и `cad-worker` — один код `apps/api` с разными точками входа (ADR-0014). `worker` CAD-типы не берёт: локально
без запущенного `cad-worker` CAD-задания остаются в очереди, это не ошибка. `JOB_EXECUTOR=inline` исполняет
задания внутри API — прежнее поведение Stage 1, по умолчанию `worker`.

## Бэкенд `apps/api/app`

- `api/v1/` — маршруты, по файлу на домен; логика — в `services/`. Общие зависимости — `api/v1/deps.py`.
- `services/` — логика; `contracts/` — Pydantic-контракты CAD, calc, MEP; `schemas.py` — схемы остального API.
- `models/` — таблицы SQLAlchemy; `domain.py` — перечисления, в том числе `JobType`; `core/features.py` — реестр флагов.
- Доступ — зависимостями маршрута: `require(Permission.…)` и `require_feature("<флаг>")`; маршруты без защиты ловит
  `tests/test_routes_deny_by_default.py`.
- Ошибка для клиента — `DomainError(ErrorCode.…)`; HTTP-код — в `STATUS_CODES` (`errors.py`), ответ собирает `main.py`.
- Обмер: `services/geometry/` (каноническая геометрия PDF) → `services/scale.py` (калибровка) → `services/quantity.py`
  (`count.v1`, `length.v1`, `area.v1`).

## Задания

Очередь — таблица `jobs` в PostgreSQL, отдельного брокера нет. `services/jobs.py`: `enqueue` → захват (`CLAIM_SQL`,
`for update skip locked`, ранг типа из `domain.py`) → аренда и `heartbeat` → `succeed` / `fail`; просроченную аренду
возвращает в очередь `release_expired`.

Новый тип задания: значение в `JobType` и при необходимости ранг (`domain.py`) → обработчик в `HANDLERS` ровно одного
исполнителя (`worker/registry.py` или `cad_worker/__init__.py`) → постановка из сервиса. Миграция ради нового значения не
нужна. Для CAD-типа проверить ещё списки в `services/cad.py`, `cad_queue.py`, `cad_pipeline.py` и `contracts/cad.py`.

## Конвейер CAD

- Исполнитель запускает движок и генераторы подпроцессом с `python -I`, в процесс `app` они не импортируются. Версии и
  хеши — `tools/cad_engine/pins.json`, читает `services/cad_pins.py`. Результат уходит в хранилище после сверки с манифестом.
- Сами ставятся после `cad_pdf_convert`: `cad_walls`, `cad_zones`, шаг петли ИИ пилота (`services/ai_loop.py`), перенос
  решений человека (`cad_decisions_carry.py`). Новые авто-зоны ставят пересчёт `cad_walls`.
- Трассы (`cad_mep_route`) ставят маршрут API и перенос решений, 3D DXF — маршрут API.
- Сводное состояние листа по стадиям собирает `services/cad_pipeline.py`; устаревание видно по версиям пинов.

## Фронтенд

- Перед кодом Next.js прочитать `apps/web/AGENTS.md`: версия новее обучающих данных, документация — в
  `node_modules/next/dist/docs/`.
- Рабочая область листа — `apps/web/src/app/(portal)/projects/[projectId]/workspace`, компоненты — `components/workspace/`,
  просмотрщик PDF — `components/viewer/` и `lib/viewer/`.
- Данные сервера — TanStack Query, модули `*-queries.ts` в `src/lib`; Zustand (`src/store/workspace.ts`) — только
  состояние панелей и режима.
- 3D — `three` (`lib/cad`, `lib/model`) и Speckle; новые тяжёлые модули подключать динамическим импортом.
- Общие для web и admin кнопки, диалоги, иконки и темы — `packages/ui`.
- Изменил API — `api-client:generate`. Руками в `packages/api-client` правят только `runtime.ts` (адрес API, cookie) и
  `openapi-ts.config.ts`; `src/` и `openapi.json` генерируются.

## Вне портала

- `../CAD_engine` — отдельный репозиторий движка и генераторов (ADR-0044); `tools/cad_engine` — пины и обвязка.
- `tools/model_package` — IFC → пакет QMP; `tools/benchmark_outline` — оценка обводки; `tools/model_bench` — сравнение
  версий нейронок; `tools/planswift_gt` — импорт PlanSwift; `vision/` — ML-контур.

## Что проверяет CI сверх lint, typecheck и test

`prettier --check` по всему репозиторию, включая `.md`; дрейф клиента (`api-client:check`); миграции: `upgrade head` →
`alembic check` → `downgrade base`; `vision` и `planswift_gt`; сборка обоих приложений. Playwright в CI не запускается.
