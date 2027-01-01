"""Проверка файла передачи между разделами ЭОМ и СС по handoffs.json."""

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

SPEC_PATH = Path(__file__).resolve().parent / "handoffs.json"


@dataclass(frozen=True)
class Kind:
    title: str
    key: list[str]
    required: list[str]
    named: list[str] = field(default_factory=list)  # как ещё подписан вид внутри файла


@dataclass(frozen=True)
class Report:
    errors: list[str]
    rows: int = 0
    explained: int = 0


def _strings(value: object) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("handoffs.json: ожидался список строк")
    return [str(item) for item in value]


def load_kinds(path: Path = SPEC_PATH) -> dict[str, Kind]:
    data: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("handoffs.json: ожидался объект")
    kinds: dict[str, Kind] = {}
    for name, spec in data.items():
        if not isinstance(spec, dict):
            raise ValueError(f"handoffs.json, {name}: ожидался объект")
        kinds[str(name)] = Kind(
            title=str(spec.get("title")),
            key=_strings(spec.get("key")),
            required=_strings(spec.get("required")),
            named=_strings(spec.get("named", [])),
        )
    return kinds


def _is_empty(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _check_row(number: int, row: dict[object, object], kind: Kind) -> tuple[list[str], int]:
    errors: list[str] = []
    explained = 0
    missing = row.get("missing")
    reasons: dict[object, object] = missing if isinstance(missing, dict) else {}
    if missing is not None and not isinstance(missing, dict):
        errors.append(f"строка {number}: «missing» должно быть объектом «поле: почему»")
    for name in kind.required:
        if name not in row:
            errors.append(f"строка {number}: нет поля «{name}»")
        elif _is_empty(row[name]):
            reason = reasons.get(name)
            if isinstance(reason, str) and reason.strip():
                explained += 1
            else:
                errors.append(f"строка {number}: поле «{name}» пустое, причины в «missing» нет")
    return errors, explained


def check(data: object, kinds: dict[str, Kind], expected: str) -> Report:
    """Проверяет разобранный файл передачи вида expected."""
    kind = kinds.get(expected)
    if kind is None:
        return Report([f"неизвестный вид «{expected}»; есть: {', '.join(kinds)}"])
    if not isinstance(data, dict):
        return Report(["в файле должен быть объект с полями kind, section, object, rows"])
    errors: list[str] = []
    if data.get("kind") not in (expected, *kind.named):
        errors.append(f"kind в файле «{data.get('kind')}», а ожидался «{expected}»")
    for name in ("section", "object"):
        value = data.get(name)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"нет поля «{name}»")
    rows = data.get("rows")
    if not isinstance(rows, list) or not rows:
        return Report([*errors, "rows пуст или не список"])
    explained = 0
    seen: dict[str, int] = {}
    for number, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            errors.append(f"строка {number}: не объект")
            continue
        row_errors, row_explained = _check_row(number, row, kind)
        errors.extend(row_errors)
        explained += row_explained
        values = [row.get(name) for name in kind.key]
        if any(_is_empty(value) for value in values):
            continue
        key = json.dumps(values, ensure_ascii=False, sort_keys=True)
        if key in seen:
            shown = ", ".join(f"{f}={v}" for f, v in zip(kind.key, values, strict=True))
            errors.append(f"строка {number}: повтор ключа {shown} (уже в строке {seen[key]})")
        else:
            seen[key] = number
    return Report(errors, len(rows), explained)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Проверка файла передачи ЭОМ и СС")
    parser.add_argument("file", type=Path)
    parser.add_argument(
        "--kind", help="вид; по умолчанию — имя файла без номера раздела: 03-places.json"
    )
    args = parser.parse_args(argv)
    path: Path = args.file
    chosen: str | None = args.kind
    expected = chosen or re.sub(r"^\d\d-", "", path.stem)
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
        kinds = load_kinds()
    except (OSError, ValueError) as error:
        print(f"{path}: не прочитан: {error}", file=sys.stderr)
        return 1
    report = check(data, kinds, expected)
    if report.errors:
        print("\n".join(report.errors), file=sys.stderr)
        return 1
    title = kinds[expected].title
    print(f"{title}: строк {report.rows}, пропусков с причиной {report.explained}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
