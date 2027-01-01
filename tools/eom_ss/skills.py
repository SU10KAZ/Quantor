"""Сборка скиллов и агентов разделов ЭОМ и СС из свода docs/eom-ss/pravila.

build — записать файлы, check — сравнить с диском, rule <номер> — напечатать правило.
"""

import argparse
import json
import posixpath
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

PRAVILA = "docs/eom-ss/pravila"
GROUNDS_HEADING = "## Основания и проверка"
IGNORE_START = "<!-- prettier-ignore-start -->"
IGNORE_END = "<!-- prettier-ignore-end -->"
RULE_START = re.compile(r"^\*\*([А-Я]+-\d+)\.")
GROUNDS_START = re.compile(r"^\*\*([А-Я]+-\d+)\*\*")
HEADING = re.compile(r"^#{1,6} ")
LINK = re.compile(r"\]\(([^)\s]+)\)")
TOPIC_FILE = re.compile(r"^\d\d-.+\.md$")


class SvodError(Exception):
    """Свод, разделы или проверки противоречат друг другу."""


@dataclass(frozen=True)
class Section:
    id: str
    name: str
    title: str
    topic: str
    common: list[str]
    review: list[str]
    description: str
    takes: list[str]
    gives: list[str]
    tools: list[str]
    packages: list[str]


@dataclass(frozen=True)
class Check:
    id: str
    title: str
    rules: list[str]
    sections: list[str]


@dataclass(frozen=True)
class Svod:
    rules: dict[str, str]
    grounds: dict[str, str]
    working: dict[str, str]
    by_file: dict[str, list[str]]


def _read_json(path: Path) -> object:
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SvodError(f"Не прочитан {path.name}: {error}") from error
    return data


def _mapping(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise SvodError(f"{where}: ожидался объект")
    return {str(key): item for key, item in value.items()}


def _items(value: object, where: str) -> list[object]:
    if not isinstance(value, list):
        raise SvodError(f"{where}: ожидался список")
    return list(value)


def _text(data: dict[str, object], field: str, where: str) -> str:
    value = data.get(field)
    if not isinstance(value, str):
        raise SvodError(f"{where}: нет строки «{field}»")
    return value


def _texts(data: dict[str, object], field: str, where: str) -> list[str]:
    result: list[str] = []
    for item in _items(data.get(field), f"{where}, поле «{field}»"):
        if not isinstance(item, str):
            raise SvodError(f"{where}, поле «{field}»: ожидались строки")
        result.append(item)
    return result


def load_sections(root: Path) -> list[Section]:
    sections: list[Section] = []
    for item in _items(_read_json(root / "tools/eom_ss/sections.json"), "sections.json"):
        data = _mapping(item, "sections.json")
        where = f"sections.json, раздел {data.get('id')}"
        sections.append(
            Section(
                id=_text(data, "id", where),
                name=_text(data, "name", where),
                title=_text(data, "title", where),
                topic=_text(data, "topic", where),
                common=_texts(data, "common", where),
                review=_texts(data, "review", where),
                description=_text(data, "description", where),
                takes=_texts(data, "takes", where),
                gives=_texts(data, "gives", where),
                tools=_texts(data, "tools", where),
                packages=_texts(data, "packages", where),
            )
        )
    return sections


def load_checks(root: Path) -> list[Check]:
    checks: list[Check] = []
    for item in _items(_read_json(root / "tools/eom_ss/checks.json"), "checks.json"):
        data = _mapping(item, "checks.json")
        where = f"checks.json, проверка {data.get('id')}"
        checks.append(
            Check(
                id=_text(data, "id", where),
                title=_text(data, "title", where),
                rules=_texts(data, "rules", where),
                sections=_texts(data, "sections", where),
            )
        )
    return checks


def load_handoff_titles(root: Path) -> dict[str, str]:
    data = _mapping(_read_json(root / "tools/eom_ss/handoffs.json"), "handoffs.json")
    return {
        kind: _text(_mapping(spec, f"handoffs.json, {kind}"), "title", f"handoffs.json, {kind}")
        for kind, spec in data.items()
    }


def _blocks(lines: Sequence[str], start: re.Pattern[str]) -> list[tuple[str, str]]:
    """Блоки от строки-начала до следующего начала, заголовка или конца."""
    found: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    for line in lines:
        match = start.match(line)
        if match:
            current = [line]
            found.append((match.group(1), current))
        elif HEADING.match(line):
            current = None
        elif current is not None:
            current.append(line)
    result: list[tuple[str, str]] = []
    for number, block in found:
        while block and block[-1].strip() in ("", IGNORE_START):
            block.pop()
        result.append((number, "\n".join(block)))
    return result


def load_svod(root: Path) -> Svod:
    rules: dict[str, str] = {}
    grounds: dict[str, str] = {}
    working: dict[str, str] = {}
    by_file: dict[str, list[str]] = {}
    paths = sorted((root / PRAVILA).glob("*.md"))
    if not paths:
        raise SvodError(f"Свод не найден: {root / PRAVILA}")
    for path in paths:
        lines = path.read_text(encoding="utf-8").splitlines()
        stripped = [line.rstrip() for line in lines]
        if GROUNDS_HEADING in stripped:
            cut = stripped.index(GROUNDS_HEADING)
        elif TOPIC_FILE.match(path.name):
            raise SvodError(f"{path.name}: нет раздела «Основания и проверка»")
        else:
            cut = len(lines)
        working[path.name] = "\n".join(lines[:cut]).rstrip()
        by_file[path.name] = []
        for number, block in _blocks(lines[:cut], RULE_START):
            if number in rules:
                raise SvodError(f"Правило {number} записано в своде дважды")
            rules[number] = block
            by_file[path.name].append(number)
        grounds.update(_blocks(lines[cut + 1 :], GROUNDS_START))
    return Svod(rules=rules, grounds=grounds, working=working, by_file=by_file)


def validate(svod: Svod, sections: Sequence[Section], checks: Sequence[Check]) -> None:
    used: list[tuple[str, str]] = []
    for section in sections:
        where = f"sections.json, раздел {section.id}"
        if section.topic not in svod.working:
            raise SvodError(f"{where}: нет файла темы {section.topic}")
        used.extend((number, where) for number in [*section.common, *section.review])
    for check in checks:
        used.extend((number, f"checks.json, проверка {check.id}") for number in check.rules)
    missing = [f"Правила нет в своде: {n} ({where})" for n, where in used if n not in svod.rules]
    if missing:
        raise SvodError("\n".join(missing))


def rewrite_links(text: str, skill_dir: str) -> str:
    """Переносит относительные ссылки свода в папку скилла."""

    def move(match: re.Match[str]) -> str:
        target = match.group(1)
        if target.startswith(("#", "/")) or re.match(r"^[a-z][a-z0-9+.-]*:", target):
            return match.group(0)
        path, mark, anchor = target.partition("#")
        full = posixpath.normpath(posixpath.join(PRAVILA, path))
        return f"]({posixpath.relpath(full, skill_dir)}{mark}{anchor})"

    return LINK.sub(move, text)


def lower_headings(text: str) -> str:
    """Убирает заголовок первого уровня и понижает остальные на один уровень."""
    result: list[str] = []
    fenced = False
    for line in text.split("\n"):
        if line.startswith("```"):
            fenced = not fenced
        if not fenced and HEADING.match(line):
            if line.startswith("# "):
                continue
            line = "#" + line
        result.append(line)
    return "\n".join(result).strip("\n")


def _rule_key(number: str) -> tuple[str, int]:
    prefix, _, digits = number.partition("-")
    return prefix, int(digits)


def fold_rules(numbers: Iterable[str]) -> str:
    """«КВ-1 … КВ-3, КВ-5»: префиксы в порядке появления, номера по возрастанию."""
    groups: dict[str, set[int]] = {}
    for number in numbers:
        prefix, value = _rule_key(number)
        groups.setdefault(prefix, set()).add(value)
    parts: list[str] = []
    for prefix, values in groups.items():
        runs: list[list[int]] = []
        for value in sorted(values):
            if runs and value == runs[-1][-1] + 1:
                runs[-1].append(value)
            else:
                runs.append([value])
        for run in runs:
            if len(run) > 2:
                parts.append(f"{prefix}-{run[0]} … {prefix}-{run[-1]}")
            else:
                parts.extend(f"{prefix}-{value}" for value in run)
    return ", ".join(parts)


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    def line(cells: Sequence[str]) -> str:
        return "| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |"

    body = [line(header), line(["---"] * len(header)), *(line(row) for row in rows)]
    return "\n".join([IGNORE_START, *body, IGNORE_END])


def _division(svod: Svod, section: Section) -> str:
    """Строки таблицы ОБ-15, где упомянута тема раздела."""
    block = svod.rules.get("ОБ-15")
    if block is None:
        raise SvodError("Правила нет в своде: ОБ-15 (таблица «Что считает раздел»)")
    table: list[str] = []
    for line in block.split("\n"):
        if line.startswith("|"):
            table.append(line)
        elif table:
            break
    if len(table) < 2:
        raise SvodError("ОБ-15: нет таблицы")
    patterns = [rf"(?<![\d-]){re.escape(section.id)}(?![\d-])", re.escape(section.topic)]
    prefixes = {_rule_key(number)[0] for number in svod.by_file[section.topic]}
    patterns.extend(rf"(?<![А-Я]){prefix}-" for prefix in sorted(prefixes))
    wanted = re.compile("|".join(patterns))
    rows = [line for line in table[2:] if wanted.search(line)]
    around = [q for q in block.split("\n") if q not in table and not q.startswith("<!--")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(around)).strip()
    if not rows:
        return f"{text}\n\nВ таблице ОБ-15 этот раздел не упомянут."
    return "\n\n".join([text, "\n".join([IGNORE_START, *table[:2], *rows, IGNORE_END])])


def _handoff_part(section: Section, titles: dict[str, str]) -> str:
    rows: list[list[str]] = []
    for direction, kinds in (("получить", section.takes), ("отдать", section.gives)):
        for kind in kinds:
            if kind not in titles:
                raise SvodError(f"Раздел {section.id}: вида «{kind}» нет в handoffs.json")
            place = "private/<объект>/peredacha/"
            path = f"`{place}*-{kind}.json`, от всех разделов"
            if direction == "отдать":
                path = f"`{place}{section.id}-{kind}.json`"
            rows.append([direction, f"`{kind}`", titles[kind], path])
    parts = [_table(["Направление", "Вид", "Название", "Файл"], rows)]
    if not section.takes:
        parts.append("Получать нечего: раздел начинает работу по листам П.")
    parts.append("Проверка файла: `python3 tools/eom_ss/handoff.py <файл>`.")
    return "\n\n".join(parts)


def _tools_part(section: Section) -> str:
    lines = [f"- {tool}" for tool in section.tools]
    if section.packages:
        lines.append("- Пакеты расчётов: " + ", ".join(f"`{p}`" for p in section.packages) + ".")
    lines.append(
        "- Общие скрипты сборки объекта не менять — вернуть ошибку оркестратору,"
        " их правит `quantor-eom-ss-sborshchik`."
    )
    return "\n".join(lines)


def _checks_part(section: Section, checks: Sequence[Check], numbers: Sequence[str]) -> str:
    own = [check for check in checks if section.id in check.sections]
    checked = {number for check in own for number in check.rules}
    program = fold_rules(n for n in numbers if n in checked) or "ничего"
    manual = fold_rules(n for n in numbers if n not in checked) or "ничего"
    if own:
        rows = [[check.id, check.title, ", ".join(check.rules)] for check in own]
        head = _table(["Проверка", "Что сверяет", "Правила"], rows)
    else:
        head = "Программных проверок для раздела в `checks.json` нет."
    return "\n\n".join(
        [
            head,
            f"Программа проверяет в части, названной в таблице: {program}.",
            f"Проверяет человек или независимый агент: {manual}.",
        ]
    )


ORDER = """\
1. Прочитай ТЗ и файлы передачи. Нет нужного файла и ТЗ не называет замену — `BLOCKED`.
2. Выпиши номера правил, которые относятся к задаче.
3. Построй скриптом в новую папку внутри `private/`. Число — только из листа, схемы или программы.
4. {control}
5. Две неудачные попытки исправить одно и то же — стоп, верни оркестратору описание препятствия.
6. Запиши файлы передачи и проверь каждый: `python3 tools/eom_ss/handoff.py <файл>`."""

CONTROL = """\
Запусти контролёр `python3 tools/eom_ss/control.py --section {id} --packages <папка>`\
 и исправляй причину ошибки, а не строку ведомости. В папке нужны все пакеты раздела.\
 Он печатает, сколько строк сверил с моделью: про остальные его молчание ничего не значит,\
 проверь их сам."""

NO_CONTROL = """\
Своих пакетов у раздела нет, контролёр его не видит. Сверь результат сам по правилам ниже и отдай\
 оркестратору для независимой проверки."""

RESULT = """\
- Что построено и где лежит.
- Номера применённых правил и отступления от них.
- Журнал «было — стало — почему».
- Допущения и всё сверх П — отдельно.
- Вопросы с номерами.
- Вывод контролёра как есть.
- Чего не сделано.

Данные объекта — только в `private/`."""


def _yaml(value: str) -> str:
    """Строка frontmatter в тех кавычках, которые оставляет prettier проекта."""
    return json.dumps(value, ensure_ascii=False) if "'" in value else f"'{value}'"


def render_skill(
    svod: Svod, section: Section, checks: Sequence[Check], titles: dict[str, str]
) -> str:
    skill_dir = f".claude/skills/{section.name}"
    description = (
        f"Раздел {section.id} электрики и слаботочки Quantor: {section.description}. "
        f"Загружается агенту quantor-{section.name}; главной сессии нужен eom-ss-orkestrator."
    )
    shared = [*section.common, *section.review]
    numbers = list(dict.fromkeys([*shared, *svod.by_file[section.topic]]))
    common = "\n\n".join(svod.rules[number] for number in shared)
    parts = [
        f"---\nname: {section.name}\ndescription: {_yaml(description)}\n---",
        "<!-- Собрано tools/eom_ss/skills.py из docs/eom-ss/pravila. Руками не править. -->",
        f"# {section.title}",
        "Правила ниже — полный набор для раздела; другие файлы свода читать не нужно. Чужое"
        " правило по ссылке — `python3 tools/eom_ss/skills.py rule <номер>`. Инженер правила"
        " ещё не утверждал.",
        "## Порядок",
        ORDER.format(control=(CONTROL if section.packages else NO_CONTROL).format(id=section.id)),
        "## Что получить и что отдать",
        _handoff_part(section, titles),
        "## Чем строить",
        _tools_part(section),
        "## Общие правила",
        rewrite_links(common, skill_dir),
        "## Что считает этот раздел, а что другие",
        rewrite_links(_division(svod, section), skill_dir),
        "## Правила раздела",
        rewrite_links(lower_headings(svod.working[section.topic]), skill_dir),
        "## Кто проверяет",
        _checks_part(section, checks, numbers),
        "## Что вернуть",
        RESULT,
    ]
    return "\n\n".join(part for part in parts if part) + "\n"


def render_agent(section: Section) -> str:
    description = (
        f"Строит и исправляет раздел {section.id}: {section.description}. "
        "Не для кода портала и не для приёмки своей работы."
    )
    head = f"""\
---
name: quantor-{section.name}
description: {_yaml(description)}
tools: Read, Edit, Write, Grep, Glob, Bash
model: opus
effort: high
skills:
  - {section.name}
hooks:
  PreToolUse:
    - matcher: Read|Grep|Glob|Bash|Write|Edit
      hooks:
        - type: command
          command: python3 "$CLAUDE_PROJECT_DIR/tools/eom_ss/clean_room.py"
          timeout: 20
  Stop:
    - hooks:
        - type: command
          command: python3 "$CLAUDE_PROJECT_DIR/tools/eom_ss/stop_gate.py" --section {section.id}
          timeout: 300
---"""
    body = [
        f"Ты строишь только раздел «{section.title}». Скилл `{section.name}` уже загружен:"
        " порядок, правила и проверки — в нём.",
        "- Меняй только файлы из ТЗ.\n"
        "- Общие скрипты сборки, свод правил, `checks.json`, `control.py` и список принятых"
        " отклонений не менять.\n"
        "- На портал не загружать.\n"
        "- Запрещены git-команды, меняющие индекс или дерево, деплой и изменения `.env`.",
        "Когда заканчиваешь, контролёр запустится сам и вернёт ошибки. Слово «принято» не пиши."
        " Невыполнимое — `BLOCKED`.",
    ]
    return "\n\n".join([head, *body]) + "\n"


def render_all(root: Path) -> tuple[int, dict[str, str]]:
    """Число разделов и содержимое всех файлов по путям от корня репозитория."""
    svod = load_svod(root)
    sections = load_sections(root)
    checks = load_checks(root)
    titles = load_handoff_titles(root)
    validate(svod, sections, checks)
    files: dict[str, str] = {}
    for section in sections:
        files[f".claude/skills/{section.name}/SKILL.md"] = render_skill(
            svod, section, checks, titles
        )
        files[f".claude/agents/quantor-{section.name}.md"] = render_agent(section)
    return len(sections), files


def build(root: Path) -> int:
    count, files = render_all(root)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    print(f"Собрано скиллов и агентов: по {count}")
    return 0


def check(root: Path) -> int:
    count, files = render_all(root)
    problems: list[str] = []
    for name, text in files.items():
        path = root / name
        if not path.is_file():
            problems.append(f"нет файла: {name}")
        elif path.read_bytes() != text.encode("utf-8"):
            problems.append(f"отличается: {name}")
    if problems:
        print("\n".join(problems))
        return 1
    print(f"Скиллы совпадают со сводом: {count}")
    return 0


def show_rule(root: Path, number: str) -> int:
    svod = load_svod(root)
    if number not in svod.rules:
        print(f"Правила нет в своде: {number}", file=sys.stderr)
        return 1
    print(svod.rules[number])
    if number in svod.grounds:
        print()
        print(svod.grounds[number])
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Скиллы разделов ЭОМ и СС из свода правил")
    parser.add_argument("command", choices=["build", "check", "rule"])
    parser.add_argument("number", nargs="?", help="номер правила для rule")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    command: str = args.command
    number: str | None = args.number
    root: Path = args.root
    if (command == "rule") != (number is not None):
        parser.error("номер правила нужен команде rule и только ей")
    try:
        if number is not None:
            return show_rule(root, number)
        return build(root) if command == "build" else check(root)
    except SvodError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
