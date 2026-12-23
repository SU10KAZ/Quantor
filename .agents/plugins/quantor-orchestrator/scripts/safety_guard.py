"""PreToolUse safety guardrail for Quantor (AGENTS.md & ADR-0046 invariants).

Blocks:
1. Mass git staging/committing (`git add -A`, `git add --all`, `git add .` / `./` / `.\\`,
   `git commit -a` / `-am` / `--all`).
2. Direct edits or shell writes targeting `.env` files (allows example/sample/template files).
3. SSH/SFTP/SCP/RSYNC/deploy calls targeting the decommissioned Selectel `quantor` host (ADR-0046).

Reads UTF-8 hook payload JSON from stdin and writes ASCII-safe JSON to stdout.
Always returns `{"decision": "allow"}` when safe and `{"decision": "deny", "reason": "..."}`
on violations.
"""

from __future__ import annotations

import json
import os
import re
import sys
from urllib.parse import urlsplit

SAFE_ENV_NAMES = frozenset(
    {
        "example.env",
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.local.example",
    }
)

_GIT_GLOBAL_VALUE_FLAGS = frozenset(
    {
        "-c",
        "-C",
        "--exec-path",
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--super-prefix",
        "--config-env",
    }
)

_GIT_COMMIT_VALUE_LONG_FLAGS = frozenset(
    {
        "--message",
        "--file",
        "--author",
        "--date",
        "--fixup",
        "--squash",
        "--reuse-message",
        "--reedit-message",
        "--template",
        "--cleanup",
        "--trailer",
    }
)
_GIT_COMMIT_VALUE_SHORT_CHARS = frozenset({"m", "F", "C", "c", "t"})

_SSH_VALUE_SHORT_CHARS = frozenset(
    {
        "b",
        "B",
        "c",
        "D",
        "E",
        "e",
        "F",
        "I",
        "i",
        "J",
        "L",
        "l",
        "m",
        "O",
        "o",
        "p",
        "P",
        "Q",
        "R",
        "S",
        "W",
        "w",
    }
)

_PS_WRITE_CMDLETS = frozenset({"set-content", "out-file", "add-content", "sc", "ac"})
_PS_PATH_FLAGS = frozenset({"-path", "-literalpath", "-filepath"})
_PS_NON_PATH_VALUE_FLAGS = frozenset(
    {
        "-value",
        "-inputobject",
        "-encoding",
        "-filter",
        "-include",
        "-exclude",
        "-stream",
        "-delimiter",
        "-width",
        "-credential",
    }
)

_REDIRECT_OP_RE = re.compile(r"^\d?>>?$")
_REMOTE_HOST_RE = re.compile(r"^(?:[^@:\s/\\]+@)?quantor:", re.I)

_REASON_ENV = (
    "Заблокировано предохранителем Quantor (AGENTS.md): "
    "файл .env изменять запрещено — ключи и адреса задаёт пользователь."
)
_REASON_GIT_ADD = (
    "Заблокировано предохранителем Quantor (AGENTS.md): "
    "`git add -A` / `git add --all` / `git add .` запрещены из-за параллельных сессий. "
    "Индексируй только свои файлы поимённо: `git add <пути>`."
)
_REASON_GIT_COMMIT = (
    "Заблокировано предохранителем Quantor (AGENTS.md): "
    "`git commit -a` / `--all` запрещены из-за параллельных сессий. "
    "Используй поимённый `git add <пути>` и затем `git commit`."
)
_REASON_LEGACY_HOST = (
    "Заблокировано предохранителем Quantor (ADR-0046): "
    "сервер `quantor` (Selectel) выведен из эксплуатации. "
    "Боевой стенд Quantor живёт только на `suvpn`."
)


def _allow() -> dict[str, str]:
    return {"decision": "allow"}


def _deny(reason: str) -> dict[str, str]:
    return {"decision": "deny", "reason": reason}


def _unwrap_arg_str(value: object) -> str:
    """Decode Antigravity protojson string-encoded toolCall.args values."""
    if not isinstance(value, str):
        return ""
    stripped = value.strip()
    if len(stripped) >= 2 and stripped[0] == '"' and stripped[-1] == '"':
        try:
            decoded: object = json.loads(stripped)
            if isinstance(decoded, str):
                return decoded
        except json.JSONDecodeError:
            pass
    return value


def _is_protected_env_path(path_value: str) -> bool:
    normalized = path_value.replace("\\", "/").strip().strip("\"'")
    if not normalized:
        return False
    basename = os.path.basename(normalized).lower()
    if basename in SAFE_ENV_NAMES:
        return False
    return basename == ".env" or basename.startswith(".env.")


def _parse_command_segments(cmd: str) -> list[list[tuple[str, bool]]]:
    """Split a shell/PowerShell command line into segments of `(token, is_unquoted_redirect)`.

    Preserves quoted arguments (including paths with spaces) while splitting on
    unquoted separators (`;`, `&&`, `||`, `|`, `&`, newlines) and isolating unquoted
    `>` / `>>` redirections. Treats backslashes literally inside quotes so Windows
    paths like `"C:\\repo\\"` close properly in PowerShell.
    """
    segments: list[list[tuple[str, bool]]] = []
    current_seg: list[tuple[str, bool]] = []
    buf: list[str] = []
    in_token = False
    quote: str | None = None
    n = len(cmd)
    i = 0

    def flush_token() -> None:
        nonlocal in_token
        if in_token:
            current_seg.append(("".join(buf), False))
            buf.clear()
            in_token = False

    def flush_segment() -> None:
        flush_token()
        if current_seg:
            segments.append(list(current_seg))
            current_seg.clear()

    while i < n:
        ch = cmd[i]

        if quote == "'":
            if ch == "'":
                if i + 1 < n and cmd[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                quote = None
            else:
                buf.append(ch)
            i += 1
            continue

        if quote == '"':
            if ch == '"':
                quote = None
                i += 1
                continue
            if ch == "`" and i + 1 < n and cmd[i + 1] in ('"', "`"):
                buf.append(cmd[i + 1])
                i += 2
                continue
            buf.append(ch)
            i += 1
            continue

        # Outside quotes
        if ch in ("'", '"'):
            quote = ch
            in_token = True
            i += 1
            continue

        if ch in ("\n", "\r", ";"):
            flush_segment()
            i += 1
            continue

        if ch in ("&", "|"):
            flush_segment()
            if i + 1 < n and cmd[i + 1] == ch:
                i += 2
            else:
                i += 1
            continue

        if ch == ">":
            if in_token and len(buf) == 1 and buf[0].isdigit():
                fd = buf.pop()
                in_token = False
            else:
                flush_token()
                fd = ""
            if i + 1 < n and cmd[i + 1] == ">":
                current_seg.append((f"{fd}>>", True))
                i += 2
            else:
                current_seg.append((f"{fd}>", True))
                i += 1
            continue

        if ch.isspace():
            flush_token()
            i += 1
            continue

        buf.append(ch)
        in_token = True
        i += 1

    flush_segment()
    return segments


def _cmd_name(token: str) -> str:
    base = os.path.basename(token.replace("\\", "/")).lower()
    if base.endswith(".exe"):
        return base[:-4]
    return base


def _check_redirects(seg: list[tuple[str, bool]]) -> str | None:
    i = 0
    while i < len(seg):
        tok, is_redirect = seg[i]
        if is_redirect and _REDIRECT_OP_RE.match(tok):
            if i + 1 < len(seg) and _is_protected_env_path(seg[i + 1][0]):
                return _REASON_ENV
            i += 2
            continue
        i += 1
    return None


def _check_ps_env_write(tokens: list[str]) -> str | None:
    if not tokens or _cmd_name(tokens[0]) not in _PS_WRITE_CMDLETS:
        return None
    positional: list[str] = []
    i = 1
    while i < len(tokens):
        low = tokens[i].lower()
        if low in _PS_PATH_FLAGS:
            if i + 1 < len(tokens) and _is_protected_env_path(tokens[i + 1]):
                return _REASON_ENV
            i += 2
            continue
        if ":" in low and low.split(":", 1)[0] in _PS_PATH_FLAGS:
            if _is_protected_env_path(tokens[i].split(":", 1)[1]):
                return _REASON_ENV
            i += 1
            continue
        if low in _PS_NON_PATH_VALUE_FLAGS:
            i += 2
            continue
        if low.startswith("-"):
            i += 1
            continue
        positional.append(tokens[i])
        i += 1
    if positional and _is_protected_env_path(positional[0]):
        return _REASON_ENV
    return None


def _check_git_segment(tokens: list[str]) -> str | None:
    if not tokens or _cmd_name(tokens[0]) != "git":
        return None
    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in _GIT_GLOBAL_VALUE_FLAGS:
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        break
    if idx >= len(tokens):
        return None

    subcmd = tokens[idx].lower()
    subargs = tokens[idx + 1 :]

    if subcmd == "add":
        after_dd = False
        for arg in subargs:
            if not after_dd and arg == "--":
                after_dd = True
                continue
            if not after_dd and arg.startswith("-"):
                if arg == "--all":
                    return _REASON_GIT_ADD
                if not arg.startswith("--") and "A" in arg[1:]:
                    return _REASON_GIT_ADD
                continue
            cleaned = arg.rstrip("/\\")
            if cleaned == ".":
                return _REASON_GIT_ADD
        return None

    if subcmd == "commit":
        i = 0
        while i < len(subargs):
            arg = subargs[i]
            if arg == "--":
                break
            if arg == "--all":
                return _REASON_GIT_COMMIT
            if arg in _GIT_COMMIT_VALUE_LONG_FLAGS:
                i += 2
                continue
            if arg.startswith("--"):
                i += 1
                continue
            if arg.startswith("-") and len(arg) > 1:
                consumed_next = False
                for pos, flag_ch in enumerate(arg[1:]):
                    if flag_ch == "a":
                        return _REASON_GIT_COMMIT
                    if flag_ch in _GIT_COMMIT_VALUE_SHORT_CHARS:
                        if pos == len(arg) - 2:
                            consumed_next = True
                        break
                i += 2 if consumed_next else 1
                continue
            i += 1
        return None

    return None


def _extract_ssh_host(destination: str) -> str:
    if "://" in destination:
        parsed = urlsplit(destination)
        return (parsed.hostname or "").lower()
    return destination.rsplit("@", 1)[-1].split(":", 1)[0].lower()


def _check_legacy_host(tokens: list[str]) -> str | None:
    if not tokens:
        return None
    cmd = _cmd_name(tokens[0])

    if cmd in ("ssh", "sftp"):
        i = 1
        after_dd = False
        while i < len(tokens):
            arg = tokens[i]
            if not after_dd and arg == "--":
                after_dd = True
                i += 1
                continue
            if not after_dd and arg.startswith("-") and len(arg) > 1:
                if arg.startswith("--"):
                    i += 1
                    continue
                consumed_next = False
                for pos, flag_ch in enumerate(arg[1:]):
                    if flag_ch in _SSH_VALUE_SHORT_CHARS:
                        if pos == len(arg) - 2:
                            consumed_next = True
                        break
                i += 2 if consumed_next else 1
                continue
            if _extract_ssh_host(arg) == "quantor":
                return _REASON_LEGACY_HOST
            break
        return None

    if cmd in ("scp", "rsync"):
        for arg in tokens[1:]:
            if _REMOTE_HOST_RE.match(arg):
                return _REASON_LEGACY_HOST
            if "://" in arg and _extract_ssh_host(arg) == "quantor":
                return _REASON_LEGACY_HOST
        return None

    has_update_sh = any(
        tok.replace("\\", "/").lower().endswith("deploy/update.sh") for tok in tokens
    )
    if has_update_sh and any(tok.lower() == "quantor" for tok in tokens):
        return _REASON_LEGACY_HOST

    return None


def _check_command(cmd: str) -> str | None:
    if not cmd or not cmd.strip():
        return None
    for seg in _parse_command_segments(cmd):
        reason = _check_redirects(seg)
        if reason:
            return reason
        tokens = [tok for tok, is_redirect in seg if not is_redirect]
        for check in (
            _check_ps_env_write,
            _check_git_segment,
            _check_legacy_host,
        ):
            reason = check(tokens)
            if reason:
                return reason
    return None


def evaluate(payload: dict[str, object]) -> dict[str, str]:
    raw_tool_call = payload.get("toolCall")
    if not isinstance(raw_tool_call, dict):
        return _allow()
    name = str(raw_tool_call.get("name") or "").lower()
    raw_args = raw_tool_call.get("args")
    if not isinstance(raw_args, dict):
        return _allow()

    if name in ("edit_file", "write_file"):
        path_val = _unwrap_arg_str(raw_args.get("Path") or raw_args.get("path"))
        if _is_protected_env_path(path_val):
            return _deny(_REASON_ENV)
        return _allow()

    if name == "run_command":
        cmd = _unwrap_arg_str(raw_args.get("CommandLine") or raw_args.get("commandLine"))
        reason = _check_command(cmd)
        if reason:
            return _deny(reason)
        return _allow()

    return _allow()


def _write_json(obj: dict[str, str]) -> None:
    data = (json.dumps(obj, ensure_ascii=True) + "\n").encode("ascii")
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def main() -> int:
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace").strip()
    if not raw:
        _write_json(_allow())
        return 0
    try:
        parsed: object = json.loads(raw)
    except json.JSONDecodeError:
        _write_json(_allow())
        return 0
    if not isinstance(parsed, dict):
        _write_json(_allow())
        return 0
    _write_json(evaluate(parsed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
