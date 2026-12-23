# Quantor Orchestrator Plugin

Локальный плагин оркестрации агентов, маршрутизации моделей и предохранителей безопасности для репозитория **Quantor**.

## Состав

- `rules/AGENTS.md` — контракт оркестрации и гибридная матрица моделей (для `invoke_subagent`, `run_workflow` и `/teamwork`).
- `agents/` — 5 ролей с разделением прав на уровне инструментов:
  - `quantor-scout` — разведка (только чтение) → `flash_lite`
  - `quantor-checker` — прогон проверок и сжатый отчёт (без правки кода) → `flash`
  - `quantor-docs` — отчёты в `docs/` и черновики ADR (без shell) → `flash`
  - `quantor-implementer` — код строго по ТЗ в перечисленных файлах → `inherit` (или `flash` для рутины)
  - `quantor-reviewer` — независимое ревью diff на запреты `AGENTS.md` → `pro`
- `skills/quantor-orchestrator/SKILL.md` — протокол оркестратора, шаблон ТЗ, 3 уровня эскалации.
- `skills/quantor-teamwork-bridge/SKILL.md` — подключение оркестратора, ролей, каналов и политики моделей в `/teamwork`.
- `workflows/` — готовые Python-скрипты для `run_workflow`:
  - `review_gate.py` — параллельное 4-осевое ревью diff с итоговым гейтом `PASS / FAIL / BLOCKED`.
  - `module_audit.py` — параллельный аудит нескольких модулей/треков с агрегацией.
- `hooks.json` + `scripts/safety_guard.py` — `PreToolUse`-предохранители (блокировка `git add -A` / `git add .` / `git commit -a`, правки `.env`, деплоя на выведенный сервер `quantor`).

## Оркестрация агентов и `/teamwork`

Система оркестрации для Antigravity оформлена локальным проектным плагином [quantor-orchestrator](plugin.json) (правила, 5 ролевых подагентов, 2 навыка, Python-воркфлоу и `PreToolUse`-предохранители):

- **Роли и гибридная маршрутизация моделей**: `quantor-scout` (`flash_lite`, только чтение), `quantor-checker` (`flash`, прогон проверок), `quantor-docs` (`flash`, только `docs/`), `quantor-implementer` (`inherit`, код по ТЗ; `workspace="share"` при параллельных авторах), `quantor-reviewer` (`pro`, независимое ревью diff в чистом контексте).
- **3 уровня**: подагенты (`invoke_subagent`) → конвейеры `run_workflow` (`review_gate.py`, `module_audit.py`) → `/teamwork` (координатор подключает навык `quantor-teamwork-bridge` с теми же ролями, каналами, `workspace="share"` и гибридной политикой моделей).
- **Предохранители**: `hooks.json` автоматически блокирует `git add -A`/`git add .`/`git commit -a`, правку `.env` и деплой на выведенный сервер `quantor` (Selectel).
