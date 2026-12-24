"""Команды: new — новое сравнение, run — прогоны, report — вывод, selfcheck — проверка стенда."""

import argparse
import json
import random
import secrets
import shutil
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from statistics import mean
from typing import Any

from tools.model_bench.families import FAMILIES
from tools.model_bench.families.base import Truth, read_answer
from tools.model_bench.runner import run_model
from tools.model_bench.stats import Scores, compare

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "private/quantor-ops/model-bench"


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def new(args: argparse.Namespace) -> None:
    """Задачи общие для обеих моделей; зерно случайное, заранее его никто не знает."""
    base = STORE / args.name
    if base.exists():
        raise SystemExit(f"сравнение {args.name} уже есть: {base}")
    levels = dict(pair.split("=") for pair in args.levels.split(","))
    tasks = []
    for family, level in levels.items():
        for _ in range(args.tasks):
            seed = secrets.randbelow(10**6)
            name = f"{family}-L{level}-{seed}"
            folder = base / "tasks" / name
            folder.mkdir(parents=True)
            _save(
                base / "truth" / f"{name}.json", FAMILIES[family].generate(folder, seed, int(level))
            )
            tasks.append({"name": name, "family": family})
    config = {"old": args.old, "new": args.new, "effort": args.effort, "timeout_min": args.timeout}
    _save(base / "config.json", {**config, "repeats": args.repeats, "tasks": tasks})
    print(f"{base}: задач {len(tasks)}, прогонов {len(tasks) * args.repeats * 2}")


def run(args: argparse.Namespace) -> None:
    """Продолжает с места остановки: повторяются только сорванные прогоны."""
    base = STORE / args.name
    config = _load(base / "config.json")
    models = args.models.split(",") if args.models else [config["old"], config["new"]]
    jobs = []
    for repeat in range(1, config["repeats"] + 1):
        for task in config["tasks"]:
            # Обе модели решают задачу рядом по времени: нагрузка сервиса влияет на них одинаково.
            for model in models:
                out = base / "runs" / model / f"{task['name']}-r{repeat}"
                done = out / "result.json"
                if not done.exists() or _load(done)["status"] in ("blocked", "error"):
                    jobs.append((model, task, out))
    jobs = jobs[: args.limit] if args.limit else jobs
    stop: set[str] = set()

    def one(job: tuple[str, dict[str, str], Path]) -> None:
        model, task, out = job
        if model in stop:
            return
        shutil.rmtree(out, ignore_errors=True)
        shutil.copytree(base / "tasks" / task["name"], out / "work")
        result = run_model(
            model,
            config["effort"],
            out / "work",
            out / "log.txt",
            config["timeout_min"] * 60,
            FAMILIES[task["family"]].code,
        )
        if result["status"] in ("ok", "timeout"):
            truth: Truth = _load(base / "truth" / f"{task['name']}.json")
            answer = read_answer(out / "work")
            result["answered"] = answer is not None
            result["score"] = round(FAMILIES[task["family"]].score(answer, truth), 4)
        elif result["status"] == "blocked":
            stop.add(model)  # лимит или нет доступа: дальше эту модель не дёргаем
        _save(out / "result.json", result)
        print(
            model,
            out.name,
            result["status"],
            result.get("score"),
            f"{result['minutes']} мин",
            flush=True,
        )

    with ThreadPoolExecutor(args.parallel) as pool:
        list(pool.map(one, jobs))
    for model in stop:
        print(f"BLOCKED {model}: лимит или нет доступа, повторите run позже")


def _results(base: Path, config: dict[str, Any], model: str) -> list[dict[str, Any]]:
    rows = []
    for task in config["tasks"]:
        for repeat in range(1, config["repeats"] + 1):
            path = base / "runs" / model / f"{task['name']}-r{repeat}" / "result.json"
            if path.exists():
                rows.append({**_load(path), "task": task["name"], "family": task["family"]})
    return rows


def _scores(rows: list[dict[str, Any]], family: str) -> Scores:
    result: Scores = {}
    for row in rows:
        if row["family"] == family and "score" in row:
            result.setdefault(row["task"], []).append(row["score"])
    return result


def _average(rows: list[dict[str, Any]], key: str) -> str:
    values = [row[key] for row in rows if row.get(key) is not None]
    return f"{mean(values):.2f}" if values else "—"


def report(args: argparse.Namespace) -> None:
    base = STORE / args.name
    config = _load(base / "config.json")
    old, new_ = (_results(base, config, config[k]) for k in ("old", "new"))
    lines = [
        f"# {config['old']} → {config['new']}, усилие {config['effort']}\n",
        "| Семейство | Задач | Старая | Новая | Разница | 95 % интервал | Вывод |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for family, spec in FAMILIES.items():
        a, b = _scores(old, family), _scores(new_, family)
        if result := compare(a, b):
            verdict = result.verdict
            if family != "route" and min(result.old, result.new) > 0.95:
                verdict = "обе у потолка — поднять уровень"
            elif family != "route" and max(result.old, result.new) < 0.05:
                verdict = "обе у нуля — снизить уровень"
            lines.append(
                f"| {spec.title} | {result.tasks} | {result.old:.3f} | {result.new:.3f} | "
                f"{result.diff:+.3f} | {result.low:+.3f} … {result.high:+.3f} | {verdict} |"
            )
        elif a or b:
            lines.append(f"| {spec.title} | 0 | — | — | — | — | прогнана только одна модель |")
    lines += [
        "\n| Модель | Прогонов | Минут | $ | Выходных токенов | Итоги |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for key, rows in (("old", old), ("new", new_)):
        cells = [_average(rows, name) for name in ("minutes", "cost_usd", "output_tokens")]
        statuses = ", ".join(f"{k} {v}" for k, v in Counter(r["status"] for r in rows).items())
        lines.append(f"| {config[key]} | {len(rows)} | {' | '.join(cells)} | {statuses or '—'} |")
    text = "\n".join(lines) + "\n"
    (base / "report.md").write_text(text, encoding="utf-8")
    print(text)


def _reference(family: str, truth: Truth) -> Any:
    return truth[{"docs": "quantities", "plan": "terminals", "route": "greedy"}[family]]


def _check_family(family: str) -> list[str]:
    """Эталон получает 1, пустой ответ — меньше всех, половина ответа — между ними."""
    failures = []
    spec = FAMILIES[family]
    for level in (1, 2, 3, 6):
        for seed in range(4):
            with tempfile.TemporaryDirectory() as folder:
                truth = json.loads(json.dumps(spec.generate(Path(folder), seed, level)))
            right = _reference(family, truth)
            half = dict(list(right.items())[: len(right) // 2])
            full, part, empty = (spec.score(a, truth) for a in (right, half, None))
            if abs(full - 1) > 1e-9 or not empty < part < full:
                failures.append(
                    f"{family} L{level} зерно {seed}: {full:.3f} {part:.3f} {empty:.3f}"
                )
    return failures


def _check_stats(shift: float) -> float:
    """Как часто сравнение говорит «новая лучше», если настоящий рост равен shift."""
    rng, trials, found = random.Random(f"stats-{shift}"), 4000, 0  # noqa: S311 — моделирование

    def sample(add: float, level: list[float]) -> Scores:
        return {str(i): [v + add + rng.gauss(0, 0.08)] for i, v in enumerate(level)}

    for _ in range(trials):
        level = [rng.uniform(0.3, 0.8) for _ in range(12)]
        result = compare(sample(0, level), sample(shift, level))
        found += result is not None and result.verdict == "новая лучше"
    return found / trials


def selfcheck(_: argparse.Namespace) -> None:
    """Оценка различает верное и неверное, статистика не видит разницы там, где её нет."""
    with ProcessPoolExecutor() as pool:
        families = [pool.submit(_check_family, name) for name in FAMILIES]
        same, better = pool.submit(_check_stats, 0.0), pool.submit(_check_stats, 0.1)
        failures = [line for job in families for line in job.result()]
        print(
            f"12 задач по одному прогону, шум 0,08: ложное «лучше» {same.result():.0%}, "
            f"рост на 0,1 замечен в {better.result():.0%}"
        )
        if same.result() > 0.035 or better.result() < 0.75:
            failures.append("статистика: ложные срабатывания или слабая чувствительность")
    print("\n".join(failures) if failures else "Самопроверка пройдена")
    raise SystemExit(bool(failures))


def main() -> None:
    parser = argparse.ArgumentParser(prog="model_bench", description=__doc__)
    commands = parser.add_subparsers(required=True)
    p = commands.add_parser("new")
    p.add_argument("name")
    p.add_argument("--old", required=True)
    p.add_argument("--new", required=True)
    p.add_argument("--effort", default="high")
    p.add_argument("--levels", default="plan=2,route=2")
    p.add_argument("--tasks", type=int, default=12, help="задач на семейство")
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--timeout", type=float, default=15, help="минут на прогон")
    p.set_defaults(call=new)
    p = commands.add_parser("run")
    p.add_argument("name")
    p.add_argument("--models", help="только эти модели, через запятую")
    p.add_argument("--limit", type=int, help="не больше стольких прогонов за раз")
    p.add_argument("--parallel", type=int, default=4)
    p.set_defaults(call=run)
    p = commands.add_parser("report")
    p.add_argument("name")
    p.set_defaults(call=report)
    commands.add_parser("selfcheck").set_defaults(call=selfcheck)
    args = parser.parse_args()
    args.call(args)
