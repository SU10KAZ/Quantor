"""Parallel multi-module scout & audit workflow for Quantor (`run_workflow`).

Args:
  targets: list[str]   - repo-relative directories or files to inspect in parallel
  question: str        - audit/discovery question applied to every target
  scout_type: str      - subagent type_name (default: "self"; pass "quantor-scout" in sessions where plugin agents are loaded)
  model: str           - model tier for scouts (default: "flash_lite")
"""

import json

targets = args.get("targets") or [
    "apps/api/app/services/ai_loop.py",
    "apps/api/app/services/mcp_server.py",
]
question = str(
    args.get("question")
    or "Кратко опиши назначение, ключевые точки входа, зависимости и потенциальные риски относительно AGENTS.md."
)
scout_type = str(args.get("scout_type") or "self")
scout_model = str(args.get("model") or "flash_lite")

scout_schema = {
    "type": "object",
    "properties": {
        "target": {"type": "string"},
        "summary": {"type": "string"},
        "key_locations": {
            "type": "array",
            "items": {"type": "string"},
        },
        "risks": {
            "type": "array",
            "items": {"type": "string"},
        },
        "unknowns": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": ["target", "summary", "key_locations", "risks", "unknowns"],
}

phase("Parallel scout fan-out")
log(f"Auditing {len(targets)} target(s) using {scout_type} ({scout_model}).")


def _inspect(target):
    prompt = (
        f"Объект разведки: `{target}`.\n"
        f"Вопрос: {question}\n"
        "Работай только на чтение. Верни сжатый структурированный ответ: "
        "summary (2–4 предложения), key_locations в формате `путь:строка — что там`, "
        "risks (если есть реальные риски по AGENTS.md), unknowns (чего не удалось проверить)."
    )
    return agent(
        prompt=prompt,
        schema=scout_schema,
        role=f"Scout: {target}",
        type_name=scout_type,
        workspace="inherit",
        model=scout_model,
    )


results = await parallel(targets, _inspect)

phase("Aggregate report")
for item in results:
    log(f"[{item['target']}] {item['summary']} (risks={len(item['risks'])})")

print(
    json.dumps(
        {
            "question": question,
            "count": len(results),
            "results": results,
        },
        ensure_ascii=False,
        indent=2,
    )
)
