"""Multi-axis parallel diff review gate for Quantor (`run_workflow`).

Args (optional):
  files: list[str]   - specific repo-relative paths to review (defaults to current git diff)
  diff_ref: str      - git ref for diff comparison (default: "HEAD"; use "staged" for --cached)
  goal: str          - short description of intended change
  reviewer_type: str - subagent type_name (default: "self"; pass "quantor-reviewer" in sessions where plugin agents are loaded)
  max_chars: int     - max diff snippet characters embedded in prompts (default: 40000)
"""

import json
import subprocess
from pathlib import Path

files = args.get("files") or []
diff_ref = str(args.get("diff_ref") or "HEAD")
goal = str(args.get("goal") or "Независимый аудит изменений Quantor")
reviewer_type = str(args.get("reviewer_type") or "self")
max_chars = int(args.get("max_chars") or 40000)


def _git(cmd_args):
    proc = subprocess.run(
        ["git", *cmd_args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout, proc.stderr


phase("Collect diff")
if diff_ref == "staged":
    diff_cmd = ["diff", "--cached", "--unified=3"]
else:
    diff_cmd = ["diff", diff_ref, "--unified=3"]

if files:
    diff_cmd.extend(["--", *files])

rc, diff_text, diff_err = _git(diff_cmd)

# If tracked diff is empty for explicit files (e.g. brand-new untracked files), load file snippets.
untracked_snippets = []
if not diff_text.strip() and files:
    for rel in files:
        p = Path(rel)
        if p.is_file():
            content = p.read_text(encoding="utf-8", errors="replace")
            untracked_snippets.append(f"=== NEW FILE: {rel} ===\n{content}")
    diff_text = "\n\n".join(untracked_snippets)

if not diff_text.strip():
    log("No diff found for the specified scope.")
    print(
        json.dumps(
            {
                "verdict": "APPROVE",
                "summary": "Изменений для ревью не найдено.",
                "axes": [],
                "findings": [],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
else:
    truncated = False
    if len(diff_text) > max_chars:
        diff_text = diff_text[:max_chars] + "\n\n... [DIFF TRUNCATED] ..."
        truncated = True
    log(f"Collected {len(diff_text)} chars of diff (truncated={truncated}).")

    finding_schema = {
        "type": "object",
        "properties": {
            "axis": {"type": "string"},
            "status": {"type": "string", "enum": ["APPROVE", "CHANGES_REQUESTED", "BLOCKED"]},
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "severity": {"type": "string", "enum": ["CRITICAL", "HIGH", "MEDIUM"]},
                        "location": {"type": "string"},
                        "issue": {"type": "string"},
                        "failure_scenario": {"type": "string"},
                        "confidence": {"type": "string", "enum": ["confirmed", "likely"]},
                    },
                    "required": [
                        "severity",
                        "location",
                        "issue",
                        "failure_scenario",
                        "confidence",
                    ],
                },
            },
            "summary": {"type": "string"},
        },
        "required": ["axis", "status", "findings", "summary"],
    }

    axes = [
        {
            "name": "invariants",
            "title": "Review: AGENTS.md invariants",
            "model": "pro",
            "focus": (
                "Проверь соблюдение инвариантов AGENTS.md: "
                "детерминированный расчёт величин (без чисел от моделей), запрет автоопределения "
                "масштаба (кроме ADR-0045), запрет данных ВОР как входа calc, разделение сущностей "
                "(Region/PredictionCandidate/Measurement/Quantity/ProjectFact/ExpectedQuantity), "
                "отсутствие тяжёлых ML/CV/PDF зависимостей в apps/api, отсутствие цен/ставок/валюты."
            ),
        },
        {
            "name": "contracts_types",
            "title": "Review: Types & OpenAPI contracts",
            "model": "flash",
            "focus": (
                "Проверь строгую типизацию (отсутствие any, # type: ignore, отключений линтера), "
                "согласованность контрактов API/Pydantic/OpenAPI и отсутствие ручных TS-DTO в обход "
                "packages/api-client."
            ),
        },
        {
            "name": "security_migrations",
            "title": "Review: Flags, Auth & Migrations",
            "model": "pro",
            "focus": (
                "Проверь фичефлаги (ADR-0023 — защита и на сервере, и в UI), изоляцию workspace_id, "
                "потоковую загрузку без base64/OOM и защиту архивов, хранение бинарников только в MinIO/S3, "
                "а также обратимость и один head у миграций Alembic."
            ),
        },
        {
            "name": "correctness_edges",
            "title": "Review: Correctness & Edge cases",
            "model": "inherit",
            "focus": (
                "Проверь логическую корректность, граничные случаи (None vs 0, пустые коллекции), "
                "гонки и транзакции БД, обработку исключений и достаточность тестов."
            ),
        },
    ]

    phase("Parallel 4-axis review")

    def _run_axis(ax):
        prompt = (
            f"Ось ревью: {ax['name']}.\n"
            f"Цель изменения: {goal}\n"
            f"Фокус проверки: {ax['focus']}\n"
            "Оценивай только реальные дефекты и нарушения правил (без вкусовых правок стиля). "
            "Если нарушений по твоей оси нет — верни status='APPROVE' и пустой список findings.\n\n"
            f"DIFF:\n```diff\n{diff_text}\n```"
        )
        return agent(
            prompt=prompt,
            schema=finding_schema,
            role=ax["title"],
            type_name=reviewer_type,
            workspace="inherit",
            model=ax["model"],
        )

    axis_results = await parallel(axes, _run_axis)

    phase("Aggregate gate")
    all_findings = []
    statuses = []
    for res in axis_results:
        statuses.append(res["status"])
        for item in res["findings"]:
            all_findings.append({"axis": res["axis"], **item})

    has_critical_or_high = any(f["severity"] in ("CRITICAL", "HIGH") for f in all_findings)
    if "BLOCKED" in statuses:
        verdict = "BLOCKED"
    elif "CHANGES_REQUESTED" in statuses or has_critical_or_high:
        verdict = "CHANGES_REQUESTED"
    else:
        verdict = "APPROVE"

    report = {
        "verdict": verdict,
        "goal": goal,
        "truncated": truncated,
        "axes": [
            {"axis": r["axis"], "status": r["status"], "count": len(r["findings"]), "summary": r["summary"]}
            for r in axis_results
        ],
        "findings": all_findings,
    }
    log(f"Gate verdict: {verdict} ({len(all_findings)} total findings across {len(axis_results)} axes)")
    print(json.dumps(report, ensure_ascii=False, indent=2))
