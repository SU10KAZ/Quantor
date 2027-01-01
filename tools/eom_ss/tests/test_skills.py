import json
import posixpath
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import skills

REPO = Path(__file__).resolve().parents[3]

README = """\
# Свод

**ОБ-1. Запас.** Кабель с запасом, см. [тему](01-input.md#правила).

**ОБ-15. Одно изделие считает одна тема.** Таблица.

<!-- prettier-ignore-start -->
| Что | Считает | Не считает |
| --- | --- | --- |
| Ввод | 01: [ВХ-1](01-input.md) | 02 |
| Лоток | 02 | 03 |
<!-- prettier-ignore-end -->

## Дальше

Хвост.
"""

TOPIC = """\
# 01. Вход

Введение, [решения](../../ai/rules/eom-ss.md), [сайт](https://example.com), [тут](#порядок).

## Правила

**ВХ-1.** Первое.

- исключение

**ВХ-2.** Второе, [ОБ-1](README.md).

**ВХ-3.** Третье.

**ВХ-5.** Пятое.

## Основания и проверка

**ВХ-1**

- Основание: практика.

**ВХ-2**

- Основание: норма.
"""


def make_root(root: Path, topic: str = TOPIC, check_rule: str = "ВХ-2") -> Path:
    pravila = root / skills.PRAVILA
    pravila.mkdir(parents=True)
    (pravila / "README.md").write_text(README, encoding="utf-8")
    (pravila / "01-input.md").write_text(topic, encoding="utf-8")
    tools = root / "tools/eom_ss"
    tools.mkdir(parents=True)
    section = {
        "id": "01",
        "name": "eom-ss-01-vhod",
        "title": "Вход",
        "topic": "01-input.md",
        "common": ["ОБ-1"],
        "review": [],
        "description": "листы: проба",
        "takes": [],
        "gives": ["floors"],
        "tools": ["Скрипт `a.py`."],
        "packages": ["K?_A"],
    }
    check = {"id": "L1", "title": "Длины", "rules": [check_rule], "sections": ["01"]}
    handoffs = {"floors": {"title": "Этажи", "key": ["floor"], "required": ["floor"]}}
    for name, data in (("sections", [section]), ("checks", [check]), ("handoffs", handoffs)):
        (tools / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    return root


def test_build_then_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = make_root(tmp_path)
    assert skills.main(["check", "--root", str(root)]) == 1
    assert "нет файла" in capsys.readouterr().out
    assert skills.main(["build", "--root", str(root)]) == 0
    assert skills.main(["check", "--root", str(root)]) == 0
    assert "Скиллы совпадают со сводом: 1" in capsys.readouterr().out
    path = root / ".claude/skills/eom-ss-01-vhod/SKILL.md"
    path.write_text(path.read_text(encoding="utf-8") + "правка\n", encoding="utf-8")
    assert skills.main(["check", "--root", str(root)]) == 1
    assert "отличается" in capsys.readouterr().out


def test_skill_content(tmp_path: Path) -> None:
    _, files = skills.render_all(make_root(tmp_path))
    text = files[".claude/skills/eom-ss-01-vhod/SKILL.md"]
    assert "### Правила" in text
    assert "# 01. Вход" not in text
    assert "](../../../docs/ai/rules/eom-ss.md)" in text
    assert "](../../../docs/eom-ss/pravila/01-input.md#правила)" in text
    assert "](../../../docs/eom-ss/pravila/README.md)" in text
    assert "](https://example.com)" in text
    assert "](#порядок)" in text
    assert "| Ввод |" in text
    assert "| Лоток |" not in text
    assert "Основание: практика" not in text
    assert "Программа проверяет в части, названной в таблице: ВХ-2." in text
    assert "Проверяет человек или независимый агент: ОБ-1, ВХ-1, ВХ-3, ВХ-5." in text
    agent = files[".claude/agents/quantor-eom-ss-01-vhod.md"]
    assert "name: quantor-eom-ss-01-vhod\n" in agent
    assert 'stop_gate.py" --section 01\n' in agent


def test_fold_rules() -> None:
    numbers = ["КВ-5", "КВ-1", "КВ-2", "КВ-3", "ПР-7", "ПР-8"]
    assert skills.fold_rules(numbers) == "КВ-1 … КВ-3, КВ-5, ПР-7, ПР-8"


def test_rule_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = make_root(tmp_path)
    assert skills.main(["rule", "ВХ-1", "--root", str(root)]) == 0
    out = capsys.readouterr().out
    assert "- исключение" in out
    assert "Основание: практика" in out
    assert "ВХ-2" not in out
    assert skills.main(["rule", "ВХ-99", "--root", str(root)]) == 1


def test_unknown_rule_in_checks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = make_root(tmp_path, check_rule="ВХ-77")
    assert skills.main(["build", "--root", str(root)]) == 1
    assert "ВХ-77" in capsys.readouterr().err
    assert not (root / ".claude").exists()


def test_topic_without_grounds(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = make_root(tmp_path, topic=TOPIC.split("## Основания")[0])
    assert skills.main(["build", "--root", str(root)]) == 1
    assert "Основания и проверка" in capsys.readouterr().err


def test_real_svod() -> None:
    count, files = skills.render_all(REPO)
    assert count == 9
    svod = skills.load_svod(REPO)
    for section in skills.load_sections(REPO):
        name = f".claude/skills/{section.name}/SKILL.md"
        text = files[name]
        for number in svod.by_file[section.topic]:
            assert f"\n**{number}." in text, (section.id, number)
        for target in skills.LINK.findall(text):
            if target.startswith(("#", "http:", "https:", "mailto:")):
                continue
            path = posixpath.normpath(
                posixpath.join(posixpath.dirname(name), target.partition("#")[0])
            )
            assert (REPO / path).exists(), (section.id, target)
