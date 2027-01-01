import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import handoff

KINDS = {"floors": handoff.Kind("Этажи", ["building", "floor"], ["building", "floor", "rooms"])}


def payload(*rows: dict[str, object], kind: str = "floors") -> dict[str, object]:
    return {"kind": kind, "section": "01", "object": "проба", "rows": list(rows)}


def row(**changes: object) -> dict[str, object]:
    return {"building": "1", "floor": 2, "rooms": 3, **changes}


def test_zero_and_empty_list_are_values() -> None:
    report = handoff.check(payload(row(rooms=0), row(floor=3, rooms=[])), KINDS, "floors")
    assert report == handoff.Report([], 2, 0)


def test_missing_with_reason() -> None:
    rows = row(rooms=None, missing={"rooms": "нет плана"})
    assert handoff.check(payload(rows), KINDS, "floors") == handoff.Report([], 1, 1)


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ({"building": "1", "floor": 4}, "строка 2: нет поля «rooms»"),
        (row(floor=4, rooms=None), "строка 2: поле «rooms» пустое"),
        (row(floor=4, rooms=" ", missing={"rooms": ""}), "строка 2: поле «rooms» пустое"),
        (row(), "строка 2: повтор ключа building=1, floor=2"),
    ],
)
def test_row_errors(bad: dict[str, object], message: str) -> None:
    errors = handoff.check(payload(row(), bad), KINDS, "floors").errors
    assert len(errors) == 1
    assert message in errors[0]


def test_file_errors() -> None:
    assert "неизвестный вид" in handoff.check(payload(row()), KINDS, "other").errors[0]
    assert "ожидался" in handoff.check(payload(row(), kind="lines"), KINDS, "floors").errors[0]
    assert "rows пуст" in handoff.check(payload(), KINDS, "floors").errors[0]


def test_main(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    conditions = dict.fromkeys(handoff.load_kinds()["conditions"].required, "x")
    path = tmp_path / "conditions.json"
    path.write_text(json.dumps(payload(dict(conditions), kind="conditions")), encoding="utf-8")
    assert handoff.main([str(path)]) == 0
    out = capsys.readouterr().out
    assert out == "Лист условий корпуса: строк 1, пропусков с причиной 0\n"
    other = tmp_path / "draft.json"
    other.write_bytes(path.read_bytes())
    assert handoff.main([str(other)]) == 1
    assert handoff.main([str(other), "--kind", "conditions"]) == 0
    other.write_text("{", encoding="utf-8")
    assert handoff.main([str(other)]) == 1


def test_file_may_name_the_kind_its_own_way() -> None:
    kinds = {"nishi": handoff.Kind("Ниши", ["building"], ["building"], ["niches"])}
    assert handoff.check(payload(row(), kind="niches"), kinds, "nishi").errors == []
    assert handoff.check(payload(row(), kind="floors"), kinds, "nishi").errors


def test_base_kinds_are_described() -> None:
    kinds = handoff.load_kinds()
    assert {"osnova", "nishi", "otvetstvennye"} <= set(kinds)
    assert kinds["otvetstvennye"].key == ["building", "line_id"]
