"""Запуск модели в песочнице: чистая папка, без репозитория, памяти, правил и хуков."""

import json
import os
import signal
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

HOME = Path.home()
WORK = "/tmp/work"
PROMPT = (
    "Выполни задачу из файла task.md в текущей папке. Итог — файл answer.json в этой же папке. "
    "Вопросов не задавай."
)
PROMPT_NO_CODE = (
    "Реши задачу сам, без запуска кода. Последнее сообщение — только JSON с ответом, без пояснений."
)
# Сбой доступа, а не ответ модели: такой прогон не оценивается и повторяется позже.
BLOCKED = (
    "usage limit",
    "rate limit",
    "hit your limit",
    "model_not_found",
    "overloaded",
    "authentication",
    "session limit",
    "weekly limit",
)


def _codex() -> str:
    """CLI из PATH отстаёт от моделей, поэтому берём самый свежий из расширения VS Code."""
    if path := os.environ.get("CODEX_BIN"):
        return path
    found = (HOME / ".vscode/extensions").glob("openai.chatgpt-*/bin/linux-x86_64/codex")
    newest = max(found, key=lambda p: p.stat().st_mtime, default=None)
    return str(newest or HOME / ".local/bin/codex")


def _sandbox(work: Path, binds: list[str]) -> list[str]:
    return [
        "bwrap",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--tmpfs",
        "/var/tmp",
        "--tmpfs",
        str(HOME),
        *binds,
        "--bind",
        str(work),
        WORK,
        "--chdir",
        WORK,
        "--unshare-pid",
        "--die-with-parent",
    ]


def _prompt(model: str, work: Path, code: bool) -> str:
    """Без кода документы идут прямо в запрос: читать папку модели нечем."""
    if code:
        return PROMPT
    files = sorted(work.glob("*.md"), key=lambda p: (p.name != "task.md", p.name))
    parts = [PROMPT_NO_CODE, *(f"## {p.name}\n\n{p.read_text(encoding='utf-8')}" for p in files)]
    if model.startswith("claude-") and any(work.glob("*.png")):
        parts.append("Изображения открой инструментом Read из текущей папки.")
    return "\n\n".join(parts)


def command(model: str, effort: str, work: Path, code: bool) -> list[str]:
    prompt = _prompt(model, work, code)
    if model.startswith("claude-"):
        state, cli = HOME / ".claude", (HOME / ".local/bin/claude").resolve()
        binds = ["--bind", str(state), str(state), "--tmpfs", str(state / "projects")]
        binds += [
            "--ro-bind",
            "/dev/null",
            str(state / "CLAUDE.md"),
            "--ro-bind",
            str(cli),
            str(cli),
        ]
        return [
            *_sandbox(work, binds),
            str(cli),
            "-p",
            prompt,
            "--model",
            model,
            "--effort",
            effort,
            "--safe-mode",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--permission-mode",
            "bypassPermissions",
            "--tools",
            "Bash,Read,Write,Edit" if code else "Read",
            "--output-format",
            "json",
        ]
    state, codex = HOME / ".codex", _codex()
    binds = ["--bind", str(state), str(state)]
    for name in ("sessions", "attachments"):
        if (state / name).is_dir():
            binds += ["--tmpfs", str(state / name)]
    binds += ["--ro-bind", codex, codex]
    extra = [] if code else ["--disable", "shell_tool", "--disable", "unified_exec"]
    for image in [] if code else sorted(work.glob("*.png")):
        extra.append(f"--image={image.name}")
    return [
        *_sandbox(work, binds),
        codex,
        "exec",
        "-m",
        model,
        "-c",
        f'model_reasoning_effort="{effort}"',
        "--ignore-user-config",
        "--skip-git-repo-check",
        "--ephemeral",
        "--json",
        "--dangerously-bypass-approvals-and-sandbox",
        *extra,
        prompt,
    ]


def _events(raw: str) -> Iterator[dict[str, Any]]:
    for line in raw.splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        yield from (d for d in (data if isinstance(data, list) else [data]) if isinstance(d, dict))


def _usage(model: str, raw: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "cost_usd": None,
        "turns": None,
        "output_tokens": None,
        "failed": False,
    }
    for event in _events(raw):
        if "total_cost_usd" in event:
            result["cost_usd"] = event["total_cost_usd"]
            result["turns"] = event.get("num_turns")
            result["output_tokens"] = event.get("usage", {}).get("output_tokens")
            served = list(event.get("modelUsage", {}))
            result["failed"] = bool(event.get("is_error"))
            # Подмена модели запасной сделала бы сравнение ложным.
            result["wrong_model"] = not any(name.startswith(model) for name in served)
        elif event.get("type") == "turn.completed":
            result["output_tokens"] = event.get("usage", {}).get("output_tokens")
        elif event.get("type") == "turn.failed":
            result["failed"] = True
    return result


def _save_answer(raw: str, work: Path) -> None:
    """Последнее сообщение модели → answer.json; лишний текст вокруг объекта отбрасывается."""
    text = ""
    for event in _events(raw):
        item = event.get("item") or {}
        if isinstance(event.get("result"), str):
            text = event["result"]
        elif item.get("type") == "agent_message":
            text = item.get("text", "")
    (work / "answer.json").write_text(text[text.find("{") : text.rfind("}") + 1], encoding="utf-8")


def run_model(
    model: str, effort: str, work: Path, log: Path, timeout: float, code: bool
) -> dict[str, Any]:
    """Один прогон. status: ok | timeout | blocked | error; оцениваются первые два."""
    started = time.monotonic()
    with subprocess.Popen(
        command(model, effort, work, code),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    ) as process:
        try:
            raw, _ = process.communicate(timeout=timeout)
            status = "ok"
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            raw, _ = process.communicate()
            status = "timeout"
    log.write_text(raw, encoding="utf-8")
    usage = _usage(model, raw)
    if not code:
        _save_answer(raw, work)
        # Запрет кода обязателен: прогон с запуском команд несравним с остальными.
        ran = any((e.get("item") or {}).get("type") == "command_execution" for e in _events(raw))
        usage["failed"] = usage["failed"] or ran
    if status == "ok" and (process.returncode or usage["failed"] or usage.get("wrong_model")):
        status = "blocked" if any(word in raw.lower() for word in BLOCKED) else "error"
    return {"status": status, "minutes": round((time.monotonic() - started) / 60, 2), **usage}
