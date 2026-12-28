"""Делит файлы тестов бэкенда на равные по времени части для параллельных заданий CI.

Запуск из `apps/api`:
  `python ../../scripts/ci_test_shard.py <номер с 1> <всего>` — печатает файлы части;
  `python ../../scripts/ci_test_shard.py times <junit.xml>` — печатает строки «ВРЕМЯ …» по файлам.

Вес файла — секунды из `ci_test_times.json` (замер CI). Файла в замере нет — оценка по числу тестов:
тест с базой дороже, после него очищаются все таблицы. Каждый файл попадает ровно в одну часть.
Обновить замер, когда части снова разойдутся, из корня репозитория:
  `gh run view <прогон CI> --log | python scripts/ci_test_shard.py update`.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

DB_FIXTURE = re.compile(r"\b(db_session|db_engine|workspace_id|client)\b")
TEST = re.compile(r"^\s*(?:async )?def test_", re.MULTILINE)
# Средние по замеру CI, секунд на тест.
DB_SECONDS = 0.5
PLAIN_SECONDS = 0.1
TIMES_FILE = Path(__file__).with_name("ci_test_times.json")
# Строка отчёта pytest: полный разбор XML ради двух атрибутов не нужен.
CASE = re.compile(r'<testcase classname="([^"]*)" name="[^"]*" time="([\d.]+)"')
TIME_LINE = re.compile(r"ВРЕМЯ (\d+\.\d+) (tests/\S+\.py)")


def estimate(path: Path) -> float:
    source = path.read_text(encoding="utf-8")
    return len(TEST.findall(source)) * (DB_SECONDS if DB_FIXTURE.search(source) else PLAIN_SECONDS)


def weights(files: list[Path]) -> dict[Path, float]:
    times: dict[str, float] = {}
    if TIMES_FILE.exists():
        times = json.loads(TIMES_FILE.read_text(encoding="utf-8"))
    return {p: times[p.as_posix()] if p.as_posix() in times else estimate(p) for p in files}


def split(files: list[Path], total: int) -> list[list[Path]]:
    shards: list[list[Path]] = [[] for _ in range(total)]
    loads = [0.0] * total
    sizes = weights(files)
    for path in sorted(files, key=lambda p: (-sizes[p], str(p))):
        lightest = loads.index(min(loads))
        shards[lightest].append(path)
        loads[lightest] += sizes[path]
    return shards


def measured(report: Path) -> dict[str, float]:
    """Секунды по файлам: `classname` в отчёте — модуль и, если есть, класс теста."""
    result: dict[str, float] = defaultdict(float)
    for classname, seconds in CASE.findall(report.read_text(encoding="utf-8")):
        parts = classname.split(".")
        while parts and not Path(*parts).with_suffix(".py").is_file():
            parts.pop()
        if parts:
            name = Path(*parts).with_suffix(".py").as_posix()
            result[name] += float(seconds)
    return dict(result)


def update(log: str) -> None:
    times = {path: float(seconds) for seconds, path in TIME_LINE.findall(log)}
    if not times:
        raise SystemExit("В журнале нет строк «ВРЕМЯ …»")
    TIMES_FILE.write_text(json.dumps(times, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{TIMES_FILE.name}: файлов {len(times)}, всего {sum(times.values()):.0f} с")


def main() -> None:
    if sys.argv[1:] == ["update"]:
        update(sys.stdin.read())
        return
    if len(sys.argv) == 3 and sys.argv[1] == "times":
        for name, seconds in sorted(measured(Path(sys.argv[2])).items()):
            print(f"ВРЕМЯ {seconds:.2f} {name}")
        return
    number, total = int(sys.argv[1]), int(sys.argv[2])
    if not 1 <= number <= total:
        raise SystemExit(f"Часть {number} из {total} не существует")
    files = sorted(Path("tests").rglob("test_*.py"))
    print("\n".join(str(p) for p in sorted(split(files, total)[number - 1])))


if __name__ == "__main__":
    main()
