"""Общий контракт семейства задач."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

Truth = dict[str, Any]


@dataclass(frozen=True)
class Family:
    title: str
    # (папка задачи, зерно, уровень) -> скрытый ответ
    generate: Callable[[Path, int, int], Truth]
    # (ответ модели, скрытый ответ) -> балл
    score: Callable[[Any, Truth], float]
    # False — код запускать нельзя: иначе ответ даёт написанная программа, и все модели у потолка
    code: bool


def read_answer(work: Path) -> Any:
    """Ответ модели; None — файла нет или это не JSON."""
    try:
        return json.loads((work / "answer.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
