"""Шлюз остановки строителя (хук Stop): пока контролёр находит новое, агент не заканчивает.

Работает, только если оркестратор завёл задание private/<объект>/kontrol/zadanie-<раздел>.json:
{"packages": "папка с пакетами", "config": "object.json", "attempts": 0, "expected": []}.
Папки — от файла задания. Возвратов не больше двух, дальше агент останавливается, а в задании
остаётся state "не сошлось". Счётчик затем обнуляется: следующий запуск снова под контролем.
Код 0 — можно закончить, 2 — вернуться к работе (причина в stderr). Негодное задание агента не
держит: чинить его должен оркестратор, он и увидит файл zadanie-<раздел>.oshibka.txt.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import control

LIMIT = 2


def gate(task: Path, section: str) -> tuple[int, str]:
    data = control.load_json(task)
    if not control.text(data, "packages"):
        raise control.ControlError("в задании нет packages")
    argv = [
        "--config",
        str(task.parent / (control.text(data, "config") or "object.json")),
        "--packages",
        str((task.parent / control.text(data, "packages")).resolve()),
        "--task",
        str(task),
    ]
    if section != "all":
        argv += ["--section", section]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = control.main(argv)
    attempts = int(control.number(data, "attempts") or 0)
    back = code != 0 and attempts < LIMIT
    data["state"] = "сошлось" if code == 0 else "возврат" if back else "не сошлось"
    data["attempts"] = attempts + 1 if back else 0
    task.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    head = f"Контролёр не принял: возврат {attempts + 1} из {LIMIT}. Исправь причину, не строку.\n"
    return (2, head + out.getvalue()[-6000:]) if back else (0, "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Шлюз остановки строителя ЭОМ и СС")
    parser.add_argument("--section", required=True)
    parser.add_argument("--root", type=Path, default=control.ROOT)
    args = parser.parse_args(argv)
    for task in sorted((args.root / "private").glob(f"*/kontrol/zadanie-{args.section}.json")):
        try:
            code, report = gate(task, args.section)
        except (control.ControlError, OSError, ValueError, TypeError) as error:
            task.with_suffix(".oshibka.txt").write_text(f"{error}\n", encoding="utf-8")
            continue
        if code:
            print(report, file=sys.stderr)
            return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
