"""Сборка маршрутов /api/v1.

Здесь проходит граница запрета по умолчанию. Защищённые маршрутизаторы включаются не
напрямую, а через общий, на котором висит требование аутентификации: забыть добавить
проверку к новому маршруту невозможно, потому что добавлять нечего — достаточно включить
его в нужную группу.

Публичных маршрутов ровно два вида и оба осознанные:

- `/auth/*` — вход и вопрос «я вошёл?». Отвечать на него отказом 401 значит не отличать
  «не вошёл» от «сеанс протух»;
- `/meta` — версии и набор возможностей. Страница входа должна узнать состояние API
  до того, как появится сеанс;
- `/auth/oauth/*` — метаданные, регистрация и выдача доступа ИИ-чатам (ADR-0054): их зовёт
  сервер чата, у которого сеанса портала нет и не будет.

Права на конкретные операции объявлены в самих обработчиках (`dependencies=[require(...)]`).
Тест `test_routes_deny_by_default` перебирает операции и не даёт появиться маршруту без
объявленного права или без места в списке публичных.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.v1 import (
    ai_prompts,
    api_tokens,
    auth,
    calc,
    calc_inputs,
    calc_rules,
    calc_runs,
    calc_synthesis,
    calc_vk,
    documents,
    integrations,
    jobs,
    mcp,
    mep,
    meta,
    oauth,
    project_ai_pipeline,
    projects,
    rebar_audit,
    scale,
    takeoff,
    tender_exchange,
    tender_imports,
    tender_versions,
    uploads,
)
from app.api.v1.admin import admin_router
from app.auth.resolver import require_authenticated

api_v1_router = APIRouter(prefix="/api/v1")

# --- публичное ---
api_v1_router.include_router(auth.router)
api_v1_router.include_router(meta.router)
api_v1_router.include_router(oauth.public_router)

# --- всё остальное только после опознания ---
protected_router = APIRouter(dependencies=[Depends(require_authenticated)])
protected_router.include_router(projects.router)
protected_router.include_router(rebar_audit.router)
protected_router.include_router(project_ai_pipeline.router)
protected_router.include_router(ai_prompts.router)
protected_router.include_router(mcp.router)
protected_router.include_router(oauth.router)
protected_router.include_router(uploads.router)
protected_router.include_router(documents.router)
protected_router.include_router(scale.router)
protected_router.include_router(takeoff.router)
protected_router.include_router(jobs.router)
protected_router.include_router(integrations.router)
# MEP-эксперимент: только синтетика, закрыт флагом (ADR-0027).
protected_router.include_router(mep.router)
# Расчётный контур стадии П: объявлен и закрыт флагом до инженерного гейта (ADR-0030).
protected_router.include_router(calc.router)
protected_router.include_router(calc_inputs.router)
protected_router.include_router(calc_rules.router)
protected_router.include_router(calc_runs.router)
protected_router.include_router(calc_synthesis.router)
protected_router.include_router(calc_vk.router)
# Версии тендера: замороженные комплекты ревизий, закрыты флагом tender.versions (ADR-0035).
protected_router.include_router(tender_versions.router)
# Обмен расчётами с TENDER и персональные токены: закрыты флагом tender.exchange (ADR-0051).
protected_router.include_router(tender_exchange.router)
protected_router.include_router(api_tokens.router)
# Пакетный импорт тендерной документации: перечень и статус; файлы - обычная загрузка в проект.
protected_router.include_router(tender_imports.router)

api_v1_router.include_router(protected_router)

# Контур управления платформой. Отдельной группой, со своим требованием прав на входе.
api_v1_router.include_router(admin_router)
