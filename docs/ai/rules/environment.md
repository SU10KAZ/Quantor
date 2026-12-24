# Окружение: чем запускать и проверять

Linux-машина, команды — из корня репозитория. «Проверено» — короткий запуск 2026-12-23, не полный прогон. Заметка
расходится с деревом — верить дереву. Список скриптов — [reference.md](reference.md) и `package.json`.

## Node и pnpm

`pnpm` в PATH нет: вместо `pnpm …` из других документов — `npx --yes pnpm@11.10.0 …` (версия из `packageManager`).

```bash
npx --yes pnpm@11.10.0 ai help                                      # проверено, Node 24.14.1, из кеша npx без сети
npx --yes pnpm@11.10.0 --filter @quantor/web exec vitest --version  # проверено
node scripts/ai.mjs check                                           # проверено: pnpm не нужен
./node_modules/.bin/prettier --check <файлы>                        # проверен только --version
```

Один тест web или admin, пути — от каталога приложения (проверено 2026-12-24):

```bash
npx --yes pnpm@11.10.0 --filter @quantor/web exec vitest run src/store/workspace.test.ts
npx --yes pnpm@11.10.0 --filter @quantor/web exec vitest run src/store/workspace.test.ts -t "<часть имени>"
npx --yes pnpm@11.10.0 --filter @quantor/admin exec vitest run src/lib/password.test.ts
```

Вложенный `pnpm` внутри скриптов `package.json` при таком запуске виден (проверено).

## Python и .venv-linux

API: `apps/api/.venv-linux` (Python 3.12). `scripts/py.mjs` находит его сам, если нет `.venv`, и запускает из `apps/api`,
поэтому пути в аргументах — от `apps/api`.

```bash
node scripts/py.mjs -m pytest tests/<файл>.py -o addopts="" -q   # проверено через --collect-only
node scripts/py.mjs -m pytest "tests/<файл>.py::<тест>" -o addopts="" -q   # то же; берёт все параметры теста
node scripts/py.mjs -m ruff check .                              # ruff 0.16.6, проверена версия
node scripts/py.mjs -m ruff format --check .
node scripts/py.mjs -m mypy app benchmarks                       # mypy 2.3.1, проверена версия
```

В `pyproject` уже `addopts = "-q"`: без `-o addopts=""` второй `-q` прячет строку итога pytest.

`tools/cad_engine` и генераторы: в `.venv-linux` нет PyMuPDF, Shapely, numpy. Используется готовое чужое окружение
(только запускать, ничего не ставить) плюс pytest из `.venv-linux`. Проверено через `--collect-only`. Если его нет: нужен
Python 3.12 с `tools/cad_engine/requirements.linux-cp312.lock.txt` (сборка — `../CAD_engine/README.md`, не проверено).

```bash
export PYTHONDONTWRITEBYTECODE=1
PY=~/codex-work/quantor-cad-packaging-20261109-080722z/qa-venv/bin/python
SITE=$PWD/apps/api/.venv-linux/lib/python3.12/site-packages
GEN=$PWD/../CAD_engine/generators
# tools/cad_engine
PYTHONPATH=$PWD/tools/cad_engine:$PWD/apps/api:$SITE:$(ls -d $GEN/* | tr '\n' ':') \
  $PY -m pytest tools/cad_engine/tests -q -p no:cacheprovider -o addopts=""
# один генератор: cad_walls, cad_mep, cad_facades, cad_monolith
(cd $GEN/cad_walls && PYTHONPATH=$PWD:$SITE $PY -m pytest -q -p no:cacheprovider -o addopts="")
```

Скриптов ruff и mypy для `tools/cad_engine` в `package.json` нет. Тесты API с настоящим движком — `tools/cad_engine/README.md`.

## Генерация api-client

Нужна при изменении API: `npx --yes pnpm@11.10.0 api-client:generate`. Не проверено (пишет в дерево); по коду
`.venv-linux` находится сам. Запасной путь по заметке от 2026-09-28: `.venv-linux/bin/python -m app.openapi_export` из
`apps/api`, затем `npx --yes pnpm@11.10.0 exec openapi-ts` из `packages/api-client`.
Дифф `openapi.json` смотреть с `git diff --stat --diff-algorithm=histogram`: по той же заметке обычный врёт об удалениях.

## Тестовая база и параллельные сессии

- Рабочее дерево общее: чужие правки в `git status` не трогать.
- pytest пересоздаёт и чистит базу `{POSTGRES_DB}_test`; параллельные прогоны ломают друг друга. Свой прогон —
  с `POSTGRES_DB=quantor_<задача>` в окружении (проверено: переменная меняет имя базы в настройках).
- По заметке от 2026-09-28, не проверено: базу `quantor_<задача>` заранее создать пустой, иначе падают тесты health/meta:
  `docker exec quantor-postgres sh -c 'psql -q -U "$POSTGRES_USER" -d postgres -c "create database quantor_<задача>"'`
- Памяти 31 ГБ (проверено). `heap out of memory` или крах воркера web — сначала смотреть `free -h`, а не чинить код.
- По заметке от 2026-09-28, не проверено: `NODE_OPTIONS=--max-old-space-size=4096`, `vitest --no-file-parallelism --pool=forks`,
  `playwright --workers=2`, по одному приложению; после прогона гасить свои `next start`.

## Движок CAD и пин

- Движок и генераторы — отдельный репозиторий `CAD_engine`, клон `../CAD_engine` со своим `CLAUDE.md`. Правки движка
  коммитить там, правки портала — здесь. Связь — только `tools/cad_engine/pins.json`.
- Обновление пина после пуша движка, нужен чистый checkout (проверен только `--help`):
  `python3 tools/cad_engine/pin_engine.py --engine <checkout>`; `--check` — сверка без записи.
- Новый архив движка: ещё вручную раздел `engine` в `pins.json` (из `engine/dist/<имя>.json`) и константы
  `ENGINE_VERSION`, `ENGINE_ARCHIVE_SHA256` в `apps/api/app/services/cad.py`.
- `apps/api/tests/test_cad_pins.py` читает `../CAD_engine` (или `CAD_ENGINE_SRC`): там нужен коммит из `repo_ref`.

## Частные файлы

Всё по проекту — внутри репозитория в `private/` (вне git): `quantor-ops` (бенчмарки, скрипты), `quantor-ai`, архив.
Символьные ссылки на них в `~/` не удалять — на них смотрят скрипты. Новые выгрузки, прогоны и данные Заказчика класть
в `private/`; в git и внешние сервисы они не уходят.

## Выкатка — только по слову владельца

1. Коммит в `origin/main`; опрос активных сессий по `AGENTS.md`: выкатывается всё, что в ветке.
2. Обычный путь: образы собирает `publish.yml`, затем `update.sh <git-sha>` на сервере (SSH-алиас `suvpn`).
   Если Actions не стартуют — `deploy/ship-local.sh [<ref>]`.
3. Команды, проверка, откат и запреты — [deploy.md](../../../deploy.md). `pnpm prod` тоже ходит на боевой сервер.
