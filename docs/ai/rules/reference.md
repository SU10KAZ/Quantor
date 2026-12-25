# Команды, карта кода и документации

## Команды

```bash
pnpm install && pnpm run setup   # node- и python-зависимости
pnpm infra:up                    # postgres + minio
pnpm dev                         # api :8000 + worker + web :3000 + admin :3001 (без cad-worker)
pnpm lint                        # ruff + eslint
pnpm typecheck                   # mypy + tsc
pnpm test                        # pytest + vitest; по частям — test:api, test:web
pnpm test:e2e                    # Playwright web и admin, в CI не запускается
pnpm ai <команда>                # общая база нейронок: resume, check, exp add/report/list
pnpm test:ai                     # тесты scripts/ai.mjs
pnpm build                       # генерация клиента + сборка web
pnpm db:migrate                  # alembic upgrade head; после git pull, если /health/ready пишет outdated
pnpm db:revision "<имя>"         # alembic revision --autogenerate
pnpm api-client:generate         # FastAPI -> openapi.json -> TS
pnpm api-client:check            # клиент не отстал от API (проверка CI)
pnpm benchmark:measurement       # замер точности и стоимости измерительного ядра
pnpm benchmark:geometry          # замер валидатора многоугольника и area_with_holes.v1 (ADR-0026)
pnpm planswift <команда>         # офлайн PlanSwift: inspect/convert/validate/stats/qa/card/build (вне git)
pnpm test:planswift              # ruff, mypy, pytest импортёра на синтетике
pnpm vision <команда>            # ML-контур vision/: dataset verify, environment, train… (BLOCKED без GPU)
pnpm test:vision                 # ruff, mypy, pytest каркаса vision и лицензионный гейт
pnpm lint:licenses               # гейт лицензий моделей по всем манифестам (vision/licenses)
pnpm benchmark:viewer            # замер просмотрщика: холсты, память, отрисовка, панорама (ADR-0024)
```

Боевая выкладка — `deploy.md` (обычный деплой) и `deploy/README.md` (первичная установка, ADR-0032):
образы собирает `publish.yml` в GHCR, сервер **`suvpn`** (SSH-алиас `suvpn`) обновляется
`deploy/update.sh <git-sha>`. С 2026-11-13 Quantor живёт только на suvpn ([ADR-0046](../../adr/0046-pereezd-boevogo-stenda-na-suvpn.md));
прежний сервер `quantor` (Selectel) выведен из выкладки — на него не деплоить. Вход в бою — `AUTH_MODE=local` с одобрением заявок в админке (ADR-0031);
первый администратор — `python -m app.cli create-admin`.

## Карта кода

Процессы (в бою — сервисы `deploy/docker-compose.yml`):

- **API** — `apps/api/app/main.py`. Роутеры `api/v1/` → логика `services/` → таблицы `models/`; схемы обмена — `contracts/`
  и `schemas.py`, миграции — `apps/api/alembic/`.
- **worker** — `python -m app.worker`: импорт пакета, геометрия PDF, паспорта и реестры листов. Тип задания → обработчик —
  `worker/registry.py`; тела обработчиков лежат в `services/`.
- **cad-worker** — `python -m app.cad_worker`, образ `deploy/Dockerfile.cad-worker`. Тот же цикл `worker/runner.py`, но свой
  реестр в `cad_worker/__init__.py`. Движок и генераторы запускает подпроцессами и не импортирует; без настроенного
  движка (`CAD_ENGINE_*`) не стартует.
- **web** и **admin** — два приложения Next.js: `apps/web` (портал) и `apps/admin` (админ-консоль). Общие компоненты —
  `packages/ui`, клиент API — `packages/api-client`.

Путь задания: роутер → запись `Job` → исполнитель, в реестре которого есть этот `JobType`. Новый тип регистрируется ровно в
одном из двух реестров.

| Контур          | Сервер (`apps/api/app/`)                                      | Интерфейс (`apps/web/src/`)                                                               |
| --------------- | ------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| Обмер           | `services/takeoff.py`, `quantity.py`, `scale.py`, `geometry/` | `components/viewer`, `components/workspace`                                               |
| Конструкции CAD | `services/cad_*.py`, `cad_worker/`                            | `components/cad`, `lib/cad`                                                               |
| Расчёт стадии П | `services/calc/` (`facts`, `rules`, `engine`, `systems/vk`)   | экрана в `apps/web` пока нет                                                              |
| Тендер и модель | `services/tender_*.py`, `building_models.py`, `model_*.py`    | `components/tender`, `versions`, `lib/model`; маршрут `calcs` — расчёты TENDER, не `calc` |
| MEP-эксперимент | `services/mep/`                                               | `components/mep`, маршрут `experiments/mep`                                               |

Вне портала: `tools/cad_engine` — обвязка движка из `../CAD_engine` по `pins.json`; `vision/` — ML-контур;
`tools/quantor_agent` — клиент API портала для скриптов и агентов; остальное в `tools/` — офлайн-утилиты (`planswift_gt`,
`building_model`, `model_bench` и другие).

## Документация

- `docs/ai/` — общая база нейронок: состояние треков, правила треков, журнал опытов
- `docs/adr/` — архитектурные решения
- `docs/architecture/` — аудит и целевая архитектура
- `docs/stage1/`, `docs/stage1_5/`, `docs/stage2a/` — отчёты и ограничения закрытых этапов
- `docs/stage2b/` — отчёты текущего этапа
- `docs/mep/` — отчёты MEP-эксперимента
- `docs/calc/` — отчёты расчётного контура стадии П и каталоги правил старого портала;
  `docs/calc/fire/` — отчёты пакета пожаротушения
- `_prompts/stage2b_ai_geometry_qwen/` — действующий пакет промтов и reference-документы
- `_prompts/mep_p_to_rd_v3/` — действующий пакет MEP-эксперимента; `_prompts/mep_hypothesis_v1/` — история
- `_prompts/calc_portal_stage_p/` — действующий пакет расчётного контура стадии П
- `_prompts/calc_fire_stage_p/` — действующий пакет пожаротушения в контуре calc (F00–F13)
- `_prompts/faststart_manual_pilot/` — ручной пилот: P00–P02 закрыты, P03–P08 на паузе
- `_prompts/stage1/`, `_prompts/stage1_5_admin/`, `_prompts/stage2a_measurement_core/` — пакеты
  закрытых этапов
