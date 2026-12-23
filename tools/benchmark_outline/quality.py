"""Парное сравнение первого прохода КР на неизменном наборе видов."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from statistics import median

from .jsonx import Json, JsonObject, dump_json

METRIC = "kr.first_pass.v1"
CHECKS = ("axes", "slabs", "verticals", "stairs")
TITLES = {
    "axes": "Оси и масштаб",
    "slabs": "Плиты и вырезы",
    "verticals": "Стены и колонны",
    "stairs": "Лестницы и спорные места",
    "decision": "Решение",
}
VERDICTS = {"pass", "missing", "extra", "wrong", "no_model", "critical", "unknown"}


def _unique(items: list[tuple[str, Json]]) -> JsonObject:
    record = dict(items)
    if len(record) != len(items):
        raise ValueError("Повтор ключа в JSON")
    return record


def _object(value: Json, fields: set[str]) -> JsonObject:
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError(f"Ожидались поля: {', '.join(sorted(fields))}")
    return value


def _label(value: Json) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("Нужна непустая метка")
    if any(c in value for c in "\r\n|"):
        raise ValueError("Недопустимый символ в метке")
    return value


def _sha(value: Json) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("Нужен SHA-256")
    return value


@dataclass(frozen=True)
class Panel:
    digest: str
    scope: str
    projects: dict[str, str]
    checks: tuple[str, ...]

    @classmethod
    def load(cls, path: Path) -> Panel:
        raw = path.read_bytes()
        data = _object(json.loads(raw, object_pairs_hook=_unique), {"metric", "scope", "cases"})
        scope = _label(data["scope"])
        cases = data["cases"]
        if data["metric"] != METRIC or scope not in {"manual", "synthetic"}:
            raise ValueError("Неизвестный протокол")
        if not isinstance(cases, list) or not cases:
            raise ValueError("Пустой набор")
        projects: dict[str, str] = {}
        seen: set[tuple[str, str]] = set()
        for item in cases:
            row = _object(item, {"id", "project", "source_sha256", "view"})
            key = _label(row["id"])
            identity = (_sha(row["source_sha256"]), _label(row["view"]))
            if key in projects or identity in seen:
                raise ValueError(f"Повтор вида: {key}")
            projects[key] = _label(row["project"])
            seen.add(identity)
        checks = CHECKS if scope == "manual" else ("decision",)
        return cls(hashlib.sha256(raw).hexdigest(), scope, projects, checks)

    def template(self) -> dict[str, object]:
        return {
            "panel_sha256": self.digest,
            "version": "",
            "reviewer": "",
            "snapshot_sha256": "",
            "results": {k: dict.fromkeys(self.checks, "unknown") for k in self.projects},
        }


def _points(rate: Fraction) -> float:
    return round(float(100 * rate), 4)


def measure(panel: Panel, paths: list[Path]) -> dict[str, object]:
    """Баллы считаются до округления. Неизвестные решения блокируют весь замер."""
    groups: dict[str, list[str]] = defaultdict(list)
    for key, project in panel.projects.items():
        groups[project].append(key)
    runs: list[dict[str, object]] = []
    versions: set[str] = set()
    previous: dict[str, bool] = {}
    prior_checks: set[tuple[str, str]] = set()
    prior_rate: Fraction | None = None
    for path in paths:
        raw = path.read_bytes()
        run = _object(json.loads(raw, object_pairs_hook=_unique), set(panel.template()))
        if run["panel_sha256"] != panel.digest:
            raise ValueError("Изменился контрольный набор")
        version = _label(run["version"])
        if version in versions:
            raise ValueError(f"Повтор версии: {version}")
        versions.add(version)
        rows = _object(run["results"], set(panel.projects))
        counts: dict[str, Counter[str]] = {k: Counter() for k in panel.checks}
        passed: dict[str, bool] = {}
        good: set[tuple[str, str]] = set()
        unknown: list[str] = []
        critical: list[str] = []
        for key in panel.projects:
            row = _object(rows[key], set(panel.checks))
            for check, value in row.items():
                if not isinstance(value, str) or value not in VERDICTS:
                    raise ValueError(f"Неизвестное решение: {key}/{check}")
                counts[check][value] += 1
                if value == "pass":
                    good.add((key, check))
            if "critical" in row.values():
                critical.append(key)
            if "unknown" in row.values():
                unknown.append(key)
            else:
                passed[key] = all(v == "pass" for v in row.values())
        rates = {
            name: Fraction(sum(passed[k] for k in keys), len(keys))
            for name, keys in groups.items()
            if all(k in passed for k in keys)
        }
        rate = None if unknown else sum(rates.values(), Fraction()) / len(groups)
        by_check = (
            {
                check: _points(
                    sum(
                        (
                            Fraction(sum((k, check) in good for k in keys), len(keys))
                            for keys in groups.values()
                        ),
                        Fraction(),
                    )
                    / len(groups)
                )
                for check in panel.checks
            }
            if not unknown
            else None
        )
        delta = None if rate is None or prior_rate is None else rate - prior_rate
        fixed = [k for k in passed if passed[k] and previous.get(k) is False]
        lost = [k for k in passed if not passed[k] and previous.get(k) is True]
        if unknown:
            trend = "BLOCKED"
        elif critical:
            trend = "CRITICAL"
        elif delta is None:
            trend = "BASE" if not runs else "UNPAIRED"
        elif delta < 0:
            trend = "DOWN"
        elif prior_checks - good:
            trend = "MIXED"
        else:
            trend = "UP" if delta > 0 else "SAME"
        runs.append(
            {
                "version": version,
                "reviewer": _label(run["reviewer"]),
                "snapshot_sha256": _sha(run["snapshot_sha256"]),
                "run_sha256": hashlib.sha256(raw).hexdigest(),
                "score": _points(rate) if rate is not None else None,
                "delta_pp": _points(delta) if delta is not None else None,
                "trend": trend,
                "checked": len(passed),
                "passed": sum(passed.values()),
                "unknown": unknown,
                "critical": critical,
                "fixed": fixed if delta is not None else None,
                "regressed": lost if delta is not None else None,
                "checks_fixed": sorted(good - prior_checks) if delta is not None else None,
                "checks_regressed": sorted(prior_checks - good) if delta is not None else None,
                "scores_by_check": by_check,
                "checks": counts,
                "projects": {
                    name: {
                        "total": len(keys),
                        "checked": sum(k in passed for k in keys),
                        "passed": sum(bool(passed.get(k)) for k in keys),
                        "score": _points(rates[name]) if name in rates else None,
                    }
                    for name, keys in groups.items()
                },
                "median": None if unknown else _points(median(rates.values())),
                "worst": None if unknown else _points(min(rates.values())),
            }
        )
        previous, prior_rate = passed, rate
        prior_checks = good
    return {
        "metric": METRIC,
        "scope": panel.scope,
        "panel_sha256": panel.digest,
        "total": len(panel.projects),
        "runs": runs,
    }


def render(report: dict[str, object]) -> str:
    title = "Ручная проверка видов" if report["scope"] == "manual" else "Синтетика"
    lines = [
        f"# КР · {title} · первый проход",
        "",
        f"Набор `{report['panel_sha256']}` · {report['total']} случаев.",
        "",
        "| Версия | Балл / 100 | Δ, п. п. | Без ошибок / проверено | Худший проект "
        "| Исправлено | Ухудшено | Критич. | Итог |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    runs = report["runs"]
    if not isinstance(runs, list):
        raise ValueError("Ожидались результаты")
    for r in runs:
        cells = [
            r["version"],
            r["score"],
            r["delta_pp"],
            f"{r['passed']} / {r['checked']}",
            r["worst"],
            *(len(r[k]) if r[k] is not None else None for k in ("fixed", "regressed", "critical")),
            r["trend"],
        ]
        lines.append("| " + " | ".join("—" if c is None else str(c) for c in cells) + " |")
    lines.extend(
        [
            "",
            "## Причины по пунктам",
            "",
            "| Версия | Пункт | Балл | Верно | Пропуск | Лишнее | Ошибка | Нет модели "
            "| Критическая | Не проверено |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    outcomes = ("pass", "missing", "extra", "wrong", "no_model", "critical", "unknown")
    for r in runs:
        scores = r["scores_by_check"]
        for key, counts in r["checks"].items():
            score = scores[key] if scores else "—"
            values = " | ".join(str(counts.get(k, 0)) for k in outcomes)
            lines.append(f"| {r['version']} | {TITLES[key]} | {score} | {values} |")
    lines.extend(["", "## Потери ранее верных пунктов", ""])
    for r in runs:
        losses = r["checks_regressed"]
        details = "нет сравнения" if losses is None else str(len(losses))
        lines.append(f"- {r['version']}: {details}")
        if losses:
            for case, check in losses:
                lines.append(f"  - {case} · {TITLES[check]}")
    return "\n".join(lines) + "\n"


def render_form(panel: Panel, template: dict[str, object]) -> str:
    page = Path(__file__).with_name("quality_form.html").read_text(encoding="utf-8")
    data = dump_json({"projects": panel.projects, "run": template})
    return page.replace("__PANEL_JSON__", data.replace("<", "\\u003c"))


def quality_plan(path: Path, paths: list[Path], out: Path) -> None:
    panel = Panel.load(path)
    report = measure(panel, paths)
    template = panel.template()
    out.mkdir(parents=True, exist_ok=False)
    (out / "template.json").write_text(dump_json(template), encoding="utf-8")
    if panel.scope == "manual":
        (out / "review.html").write_text(render_form(panel, template), encoding="utf-8")
    if paths:
        (out / "quality.json").write_text(dump_json(report), encoding="utf-8")
        (out / "quality.md").write_text(render(report), encoding="utf-8")
