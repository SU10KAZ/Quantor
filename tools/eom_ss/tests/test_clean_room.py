"""Чистая комната: прежняя работа закрыта, вход и правила открыты."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import clean_room

ALLOW, DENY = ["private/eom-nul", "private/ntd"], ["eom-p", "отчеты", "docs/ai/state"]


@pytest.mark.parametrize(
    ("text", "closed"),
    [
        ("cat private/eom-p/k4/cfg.json", True),
        ("cd private/eom-nul && cat ../eom-p/README.md", True),
        ("grep -r ВРУ private", True),
        ("ls private/quantor-ops", True),
        ("cat отчеты/2026-12-30.md", True),
        ("cat docs/ai/state/eom-p.md", True),
        ("python3 private/eom-nul/vru.py", False),
        ("cat private/ntd/novye/a.txt", False),
        ("sed -n 1,5p docs/eom-ss/pravila/02-feeders-panels.md", False),
        ("python3 tools/eom_ss/skills.py rule ОБ-1", False),
    ],
)
def test_refusal(text: str, closed: bool) -> None:
    assert (clean_room.refusal([text], ALLOW, DENY) is not None) is closed


def run(root: Path, call: object, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(call)))
    return clean_room.main(root)


def test_acts_only_when_room_is_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    call = {"tool_name": "Read", "tool_input": {"file_path": "/x/private/eom-p/a.json"}}
    assert run(tmp_path, call, monkeypatch) == 0
    room = tmp_path / "private/eom-nul"
    room.mkdir(parents=True)
    (room / "CHISTO.json").write_text(json.dumps({"allow": ALLOW, "deny": DENY}), encoding="utf-8")
    assert run(tmp_path, call, monkeypatch) == 2
    note = {"file_path": "/x/private/eom-nul/a.md", "content": "не брать из eom-p"}
    assert run(tmp_path, {"tool_name": "Write", "tool_input": note}, monkeypatch) == 0
    assert run(tmp_path, {"tool_name": "Read"}, monkeypatch) == 2
