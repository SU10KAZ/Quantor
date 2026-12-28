import pytest
from kr_review_cases import cases


def test_retain_raw_identifiers_and_guard_against_wrong_level():
    a = {
        "type": "clearance",
        "id": "g",
        "gid": "wall",
        "tag": "1:v1:1",
        "key": "plan",
        "sha": "a",
        "masks": "b",
        "group": "frame",
        "view": "1",
        "side": "top",
        "z0": 0,
        "z1": 5,
        "gap": "2",
    }
    b = {**a, "type": "change", "target": 7, "code": "ok", "id": "h"}
    run = {
        "ids": ["g"],
        "view": "1",
        "side": "top",
        "group": "frame",
        "z_mm": 5,
        "gap_mm": 2,
    }
    assert cases([a, b], [run], {})[0]["ids"] == ["g", "h"]
    assert len(cases([a, {**b, "target": 8}], [run], {})) == 2
    assert len(cases([a, {**b, "sha": "z"}], [run], {})) == 2
    assert cases([a, b], [run], {"g": True})[0]["ids"] == ["h"]
    for changed in ([], [run, run], [{**run, "z_mm": 6}]):
        with pytest.raises(ValueError):
            cases([a, b], changed, {})
