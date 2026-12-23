"""Unit tests for PreToolUse safety_guard.py (stdlib unittest, zero deps)."""

from __future__ import annotations

import io
import json
import unittest
from unittest.mock import patch

from safety_guard import evaluate, main


def _cmd_payload(cmd: str) -> dict[str, object]:
    return {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}


def _proto_cmd_payload(cmd: str) -> dict[str, object]:
    """Simulates Antigravity protojson where string arg values are JSON-encoded."""
    return {"toolCall": {"name": "run_command", "args": {"CommandLine": json.dumps(cmd)}}}


def _file_payload(tool: str, path: str) -> dict[str, object]:
    return {"toolCall": {"name": tool, "args": {"Path": path}}}


def _proto_file_payload(tool: str, path: str) -> dict[str, object]:
    return {"toolCall": {"name": tool, "args": {"Path": json.dumps(path)}}}


class _FakeBinaryStream:
    def __init__(self, data: bytes = b"") -> None:
        self.buffer = io.BytesIO(data)


class SafetyGuardTests(unittest.TestCase):
    def assert_denied(self, payload: dict[str, object]) -> None:
        res = evaluate(payload)
        self.assertEqual(res.get("decision"), "deny", f"Expected deny for {payload}, got {res}")
        self.assertTrue(res.get("reason"), f"Expected non-empty reason for {payload}")

    def assert_allowed(self, payload: dict[str, object]) -> None:
        res = evaluate(payload)
        self.assertEqual(res, {"decision": "allow"}, f"Expected allow for {payload}, got {res}")

    def test_blocks_mass_git_add(self) -> None:
        for cmd in (
            "git add -A",
            "git add --all",
            "git add .",
            "git add ./",
            "git add .\\",
            'git add "."',
            'git add ".\\"',
            'git add "-A"',
            "git add -fA",
            "git add -vA",
            "git -C apps/api add .",
            'git -C "apps\\api\\" add .',
            "echo \"don't\"; git add -A && echo 'ok'",
            "cd 'C:\\repo\\' && git add -A && echo 'ok'",
            'cd "C:\\repo\\"; git add -A',
            'cd "C:\\repo\\" && git add -A',
            "git add -- .",
        ):
            with self.subTest(cmd=cmd):
                self.assert_denied(_cmd_payload(cmd))
                self.assert_denied(_proto_cmd_payload(cmd))

    def test_allows_scoped_git_add_and_other_subcommands(self) -> None:
        for cmd in (
            "git add GEMINI.md",
            "git add ./apps/api/a.py",
            "git add .\\apps\\api\\a.py",
            "git grep add -A 3",
            "git status --short",
            "git diff --stat",
        ):
            with self.subTest(cmd=cmd):
                self.assert_allowed(_cmd_payload(cmd))
                self.assert_allowed(_proto_cmd_payload(cmd))

    def test_blocks_git_commit_all(self) -> None:
        for cmd in (
            'git commit -a -m "test"',
            'git commit -am "test"',
            'git commit --all -m "test"',
            'git commit "-a" -m "test"',
            'git commit -sa -m "test"',
            'git commit -S -a -m "msg"',
            'git commit --gpg-sign -a -m "msg"',
            'git commit --gpg-sign --all -m "msg"',
            'git commit -u -a -m "msg"',
            'git commit --untracked-files -a -m "msg"',
        ):
            with self.subTest(cmd=cmd):
                self.assert_denied(_cmd_payload(cmd))
                self.assert_denied(_proto_cmd_payload(cmd))

    def test_allows_safe_git_commit(self) -> None:
        for cmd in (
            'git commit -m "fix -a bug"; git status',
            'git commit -m "-a"',
            'git commit -m"add -a flag"',
            'git commit -m ">.env"',
            'git commit --allow-empty -m "chore"',
            'git commit --allow-empty-message -m ""',
            'git commit --amend -m "fix"',
            "git grep commit -a",
        ):
            with self.subTest(cmd=cmd):
                self.assert_allowed(_cmd_payload(cmd))
                self.assert_allowed(_proto_cmd_payload(cmd))

    def test_blocks_env_edits_and_writes(self) -> None:
        for payload in (
            _file_payload("edit_file", "C:/repo/.env"),
            _proto_file_payload("edit_file", "C:\\repo\\.env"),
            _file_payload("write_file", "C:/repo/apps/api/.env.local"),
            _proto_file_payload("write_file", "C:\\repo\\scratch\\.env"),
            _cmd_payload("echo SECRET=1 > .env"),
            _cmd_payload("echo SECRET=1 1>> .env"),
            _cmd_payload("echo SECRET=1 2>> .env"),
            _cmd_payload("echo SECRET=1 1>>.env"),
            _cmd_payload('echo SECRET=1 > "c:\\Users\\user\\018 Quantor\\.env"'),
            _cmd_payload('echo "KEY=1" >> "./my dir/.env"'),
            _cmd_payload("Set-Content -Path .env -Value (Get-Content .env.example -Raw)"),
            _cmd_payload('Set-Content "018 Quantor\\.env" "X=1"'),
            _cmd_payload("Out-File -FilePath .env.production -InputObject test"),
        ):
            with self.subTest(payload=payload):
                self.assert_denied(payload)

    def test_allows_safe_env_templates_and_unrelated_writes(self) -> None:
        for payload in (
            _file_payload("edit_file", "C:/repo/example.env"),
            _proto_file_payload("write_file", "C:\\repo\\.env.example"),
            _file_payload("edit_file", "C:/repo/.env.sample"),
            _cmd_payload('Set-Content -Path docs/notes.md -Value "Не правь .env"'),
            _cmd_payload("echo KEY=1 > .env.example"),
            _cmd_payload('rg ">.env" docs/'),
        ):
            with self.subTest(payload=payload):
                self.assert_allowed(payload)

    def test_blocks_legacy_quantor_host(self) -> None:
        for cmd in (
            'ssh quantor "uptime"',
            'ssh -- quantor "uptime"',
            "sftp -- quantor",
            'ssh -i ~/.ssh/id_ed25519 root@quantor "ls"',
            'ssh -vi ~/.ssh/id_ed25519 quantor "ls"',
            "ssh -o BatchMode=yes -o ConnectTimeout=1 quantor true",
            "ssh ssh://quantor",
            "sftp sftp://root@quantor/srv",
            'ssh "quantor" "uptime"',
            "scp app.tar quantor:/tmp",
            'scp -r dist "quantor:/srv"',
            "rsync -avz ./ root@quantor:/srv/app",
            "bash deploy/update.sh quantor",
            'deploy/update.sh "quantor"',
        ):
            with self.subTest(cmd=cmd):
                self.assert_denied(_cmd_payload(cmd))
                self.assert_denied(_proto_cmd_payload(cmd))

    def test_allows_suvpn_and_quantor_args(self) -> None:
        for cmd in (
            'ssh suvpn "uptime"',
            "ssh suvpn docker compose -p quantor ps",
            "ssh suvpn systemctl status quantor",
            "bash deploy/update.sh abc1234",
            'scp app.tar "suvpn:/srv/quantor"',
        ):
            with self.subTest(cmd=cmd):
                self.assert_allowed(_cmd_payload(cmd))
                self.assert_allowed(_proto_cmd_payload(cmd))

    def test_malformed_payloads_fail_safe_to_allow(self) -> None:
        cases: list[dict[str, object]] = [
            {},
            {"toolCall": "not-a-dict"},
            {"toolCall": ["list"]},
            {"toolCall": {"name": "run_command", "args": "not-a-dict"}},
            {"toolCall": {"name": "read_file", "args": {"Path": ".env"}}},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                self.assert_allowed(payload)

    def test_cli_utf8_and_ascii_output(self) -> None:
        raw_in = json.dumps(_proto_cmd_payload("git add -A"), ensure_ascii=False).encode("utf-8")
        fake_in = _FakeBinaryStream(raw_in)
        fake_out = _FakeBinaryStream()
        with patch("sys.stdin", fake_in), patch("sys.stdout", fake_out):
            rc = main()
        self.assertEqual(rc, 0)
        decoded_ascii = fake_out.buffer.getvalue().decode("ascii")
        parsed = json.loads(decoded_ascii)
        self.assertEqual(parsed["decision"], "deny")
        self.assertIn("AGENTS.md", parsed["reason"])

        bad_in = _FakeBinaryStream(b"{invalid json")
        bad_out = _FakeBinaryStream()
        with patch("sys.stdin", bad_in), patch("sys.stdout", bad_out):
            rc_bad = main()
        self.assertEqual(rc_bad, 0)
        self.assertEqual(
            json.loads(bad_out.buffer.getvalue().decode("ascii")),
            {"decision": "allow"},
        )


if __name__ == "__main__":
    unittest.main()
