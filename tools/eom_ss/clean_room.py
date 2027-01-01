"""Чистая комната (хук PreToolUse строителей): построение с нуля не видит прежней работы по объекту.

Действует, пока есть файл private/<папка>/CHISTO.json: {"allow": ["private/eom-nul", "private/ntd"],
"deny": ["eom-p", "отчеты", "docs/ai/state"]}. Любое обращение к private/ вне allow и любое слово
из deny в пути или команде отклоняются. Это защита от случайной подсказки, а не от обхода:
после прогона оркестратор проверяет журналы. Код 0 — можно, 2 — нельзя (причина в stderr).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return []


def refusal(texts: list[str], allow: list[str], deny: list[str]) -> str | None:
    """Что именно закрыто: слово из deny или путь private/ вне разрешённых."""
    for text in texts:
        for word in deny:
            if re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text):
                return word
        for found in re.finditer(r"(?<![\w-])private(?![\w-])[\w./-]*", text):
            path = found.group().rstrip("/")
            if not any(path == a or path.startswith(f"{a}/") for a in allow):
                return path
    return None


def main(root: Path = ROOT) -> int:
    rooms = sorted((root / "private").glob("*/CHISTO.json"))
    if not rooms:
        return 0
    try:
        call = json.loads(sys.stdin.read())
        settings = json.loads(rooms[0].read_text(encoding="utf-8"))
        allow, deny = strings(settings["allow"]), strings(settings["deny"])
        target = dict(call["tool_input"])
    except (ValueError, KeyError, TypeError, OSError) as error:
        print(f"Чистая комната: настройка негодна ({error})", file=sys.stderr)
        return 2
    if call.get("tool_name") in ("Write", "Edit"):  # текст файла может называть что угодно
        target = {"file_path": target.get("file_path", "")}
    closed = refusal(strings(target), allow, deny)
    if closed is None:
        return 0
    print(
        f"Закрыто: {closed}. Построение идёт с нуля: вход — листы и тома из {', '.join(allow)}, "
        "свод, нормы и свой скилл. Не хватает данных — вопрос или BLOCKED, не поиск ответа.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
