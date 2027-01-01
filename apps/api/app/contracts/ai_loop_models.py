"""Модели петли ИИ: набор допустимых и модель одного прогона в нагрузке задания.

Модуль без зависимостей приложения: его импортируют сервисы `cad`, `cad_walls` и контракты, не
создавая циклов импорта.
"""

from collections.abc import Mapping
from typing import Any

# Допустимые модели петли ИИ: только список, без ветвлений по имени (ADR-0006).
AI_LOOP_MODELS = ("claude-opus-5-5", "claude-fable-5-2", "claude-opus-5-6")
# Ключ полезной нагрузки преобразования и конструкций: модель одного прогона петли.
AI_MODEL_KEY = "ai_model"


def check_ai_model(value: str) -> str:
    """Модель из набора допустимых; иначе `ValueError`."""
    if value not in AI_LOOP_MODELS:
        raise ValueError(f"Модель ИИ-петли: одна из {', '.join(AI_LOOP_MODELS)}")
    return value


def payload_ai_model(payload: Mapping[str, Any] | None) -> str | None:
    """Модель прогона петли из полезной нагрузки задания; нет или недопустима - None."""
    chosen = payload.get(AI_MODEL_KEY) if payload is not None else None
    return chosen if isinstance(chosen, str) and chosen in AI_LOOP_MODELS else None
