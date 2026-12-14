# PDF → CAD в Quantor

## Оси по видам в CAD-worker

Для `cad_monolith` pin считывает литералы `SUPPORTS_AXES_ONLY` и
`SUPPORTS_PLAN_REGIONS` из `version.py` без исполнения кода. Без первого
признака действует прежний полный CLI, без второго — только проход по листам.
При двух признаках `true` в задании `axes_only` после прохода по листам
выполняется отдельный `--axes-only --plan-regions` только для страниц с
ROI. Номера с единицы, рамки в долях визуальной страницы, без `--scale`
и профиля. При несовпадении номера, порядка или границ вида публикация
прерывается. JSON независимых сеток хранится в `monolith_region_axes.json`,
отдельно от `monolith_pages.json`. В результате задания — SHA-256, число
видов и списки страниц `region_axis_pages`, `region_supported_pages`,
`region_multi_grid_pages`. Последний список требует независимой проверки
масштабов: одна калибровка страницы не открывает сверку нескольких сеток.
Обновление pin — после фиксации версии движка и проверки сборки.

## Локальная проверка масок КР

`plan_review.py` — отдельная офлайн-команда для изолированного CAD-worker
с доступным пакетом `cad_monolith` из версии CAD_engine с `plan_evidence`.
Зависимости CAD не устанавливать в API. Явно передать проверенные входы
только для чтения и новый путь результата вне git:

```text
python -I -B plan_review.py source.pdf masks-dir alignment.json regions.json evidence.json --section 1 50 --section 2 51
```

Числа после `--section` — идентификатор корпуса и страница разреза с единицы
(пример). Без сопоставления разрезов отметки остаются вне контрольного
реестра. Для изолированного Python пакет должен быть установлен в окружении
worker либо подключён доверенным загрузчиком. Вход `regions.json` содержит
`pages` с `plan_regions_norm` и `exclude_regions_norm` по номеру страницы.
`masks-dir` — локальный проверенный срез `mask_review.v2`: `index.json`,
`qa.json`, `projection.json`, `<страница>.<область>.json`. Координаты —
визуальные pt. При несовпадении хешей или неоднозначном повторе номера
этажа в одном корпусе сборка прерывается. Выход `quantor.plan_review.v1`
содержит только кандидатов, диагностические признаки, источники и отметки.
Команда не входит в штатный запуск `monolith_handler`.

В образе `quantor-cad-worker` адаптеры находятся в `/opt/cad-engine/runner/`.
Запускать через `/opt/cad-engine/venv/bin/python -I -B`, с доверенным
манифестом и только в изолированном окружении. Для заливок после
`plan_review.py` выполнить `slab_inputs.py PDF RUN ALIGNMENT EVIDENCE OUT`.
Затем для обоих профилей выполнить `mask_inputs.py MANIFEST PDF OUT`.
Для линейных планов адаптер сам выделяет общие части зон в отдельные
неразмеченные маски, проверяет остатки по концам выносок или центрам
подписей и объединяет спорные части с одинаковым набором исходных зон.
Форматы манифеста и публикация в Quantor — [методика, §14–15](../../docs/cad-outline/project-mask-playbook.md#14-публикация-тома-и-повторная-проверка-в-quantor).

В режиме офлайн-проверки набор `index.records` должен точно соответствовать
всем `plan_regions_norm` снимка. Каждая область без сетки перечисляется
в `alignment.empty`, остальные — в `projection.records`. Сверяются все
корпуса с `alignment.views` и `index.scales`, номера страниц и областей,
границы в визуальных pt, поворот, размеры листа и положительный подтверждённый
масштаб каждой сетки. Неполный срез или чужой идентификатор корпуса разреза
отклоняются до создания файла. При обновлении адаптера сравнивать записи и
реестр отметок с прошлым выпуском; хеш самого адаптера меняется.

## Рабочий запуск

CAD-контур (пилот за флагом `cad.export`, ADR-0036; в бою — образ `deploy/Dockerfile.cad-worker`) использует исходный PDF ревизии, очередь Quantor и отдельный процесс CAD.
Зафиксированный вход — архив `Quantor_CAD_source_2026.11.12_19579f0cd4c5.zip` с SHA256
`2741596422a03dafdae063071f3bf1cda29954747155bf1fcce850ae4ff58e58`.
Путь к архиву задаётся окружением. Раннер 0.1.0 проверяет версии библиотек, архив, манифест
и хеши извлечённых файлов.

## Воспроизведение на Linux x86-64 с CPython 3.12

В корне checkout задайте `CAD_PYTHON` как абсолютный путь к Python отдельного окружения и
`CAD_ARCHIVE` как абсолютный путь к архиву. Установите колёса из lock-файла и проверьте пакет.

```sh
uv pip install --python "$CAD_PYTHON" --require-hashes --only-binary :all: \
  -r tools/cad_engine/requirements.linux-cp312.lock.txt
"$CAD_PYTHON" -I -B tools/cad_engine/quantor_cad_runner.py verify --archive "$CAD_ARCHIVE"
```

Для исполнителя задайте `CAD_ENGINE_PYTHON=$CAD_PYTHON`, `CAD_ENGINE_ARCHIVE=$CAD_ARCHIVE`
и `CAD_ENGINE_RUNNER` с абсолютным путём к `tools/cad_engine/quantor_cad_runner.py`.
Из `apps/api` запустите CAD-исполнитель командой `python -m app.cad_worker` в окружении API.
Для тестов установите dev-зависимости API в отдельное окружение, используйте одноразовый
PostgreSQL и задайте `QUANTOR_CAD_ENGINE_PYTHON` и `QUANTOR_CAD_ENGINE_ARCHIVE`.

```sh
python -B -m pytest -ra tests/test_cad_qa.py tests/test_jobs_service.py \
  tests/test_worker_claiming.py tests/test_openapi.py
```

Параметры задания — `quantor.cad_engine.params.v2`: `pages` (лист выбирает человек) и `scales`
(`mm_per_pt` и `calibration_id` на страницу из действующей калибровки листа, ADR-0018); без калибровки
API отвечает 409 `CAD_CALIBRATION_REQUIRED`.

Маршрут `POST /api/v1/projects/{project_id}/revisions/{revision_id}/cad` ставит
`cad_pdf_convert`. Статус доступен по `GET …/cad/{job_id}`, файлы по
`GET …/cad/{job_id}/artifacts/{name}`. Индексы страниц в API начинаются с нуля.
Скачиваемый DXF имеет отдельный SHA256 и статус `completed_requires_review`. При
недостаточных размерных подтверждениях доступна диагностика `no_cad_review_required`.
На входе с одними заливками текущий PDFContext может вернуть ошибку, даже если масштаб
подтверждён. Артефакты каждой попытки имеют собственный префикс.

Боевое включение — флаг пространства `cad.export` (ADR-0036); лицензии PyMuPDF/Shapely допущены только
в образе CAD-исполнителя. `CAD_QA_ENABLED` — только QA-режим в локальном и тестовом окружении.

## Генераторы CAD (`cad_mep`, `cad_walls`)

Код генераторов трасс, зон, конструкций и 3D DXF в Quantor не хранится: он лежит в репозитории
движка (`generators/cad_mep`, `generators/cad_walls`, `generators/cad_eom` — ЭОМ и СС этажа,
ADR-0047, `generators/cad_facades` — виды фасадов, ADR-0048) и берётся по пину. В `pins.json` раздел
`generators` фиксирует версии генераторов (`cad_mep.vN`, `cad_walls.vN.M`, `cad_floor3d_dxf.vN`,
`cad_eom.vN.M`, `cad_facades.vN.M`, `cad_model.vN`)
и sha256 файлов параметров: `params_sha256` — байты файла (по нему CI сверяет файл движка),
`params_canonical_sha256` — канонический JSON (так считают API и генератор, он идёт в ключи заданий).
API читает из pins только это (`CAD_ENGINE_PINS`, по умолчанию `tools/cad_engine/pins.json`);
исполнитель берёт скрипты из `CAD_GENERATORS_ROOT` (в образе `/opt/cad-engine/generators`) и при
`CAD_MEP_PARAMS` / `CAD_WALLS_PARAMS` / `CAD_EOM_PARAMS` / `CAD_FACADES_PARAMS` / `CAD_MODEL_PARAMS` сверяет параметры с пином. Нет `CAD_GENERATORS_ROOT` и явных
`CAD_MEP_RUNNER` / `CAD_WALLS_RUNNER` / `CAD_EOM_RUNNER` / `CAD_FACADES_RUNNER` / `CAD_MODEL_RUNNER` — генератор не настроен, задание отказывает.

`cad_model` (модель здания из IFC, ADR-0053) запускается не интерпретатором движка, а своим
(`CAD_MODEL_PYTHON`, в образе `/opt/cad-model/venv`): ifcopenshell и trimesh стоят отдельно, по lock-файлу
`tools/cad_model/requirements.linux-cp312.lock.txt`; закреплённые пакеты движка не меняются. Память процесса —
`CAD_MODEL_MAX_MEMORY_MB`.

### Обновление пина

1. Правки генераторов коммитятся и пушатся в репозиторий движка (CAD_engine), не в Quantor.
2. В чистом checkout CAD_engine на запушенном коммите:
   `python tools/cad_engine/pin_engine.py --engine <путь к checkout CAD_engine>`
   — скрипт пишет `engine.repo_ref` и раздел `generators` (версии из исходников, sha256 параметров).
   Архив движка только сверяется: при расхождении обновите поля `engine.archive_*` вручную по
   `engine/dist/<имя>.json`.
3. `python tools/cad_engine/pin_engine.py --engine <путь> --check` — сверка без записи, код выхода 1
   при расхождении (грязный checkout тоже ошибка).
4. Коммит `tools/cad_engine/pins.json` в Quantor. Образ `quantor-cad-worker` собирает `publish.yml`:
   берёт движок и `generators/` по `repo_ref` и сверяет sha256 параметров с pins.

Локальная сборка образа: скопируйте `generators/cad_mep` и `generators/cad_walls` из checkout движка
в `deploy/cad-engine/generators/` (без `tests/`) — см. шапку `deploy/Dockerfile.cad-worker`.
Тесты API, которым нужен настоящий исходник движка, ищут его в `CAD_ENGINE_SRC` (по умолчанию
`../CAD_engine` рядом с Quantor) и без него пропускаются.
