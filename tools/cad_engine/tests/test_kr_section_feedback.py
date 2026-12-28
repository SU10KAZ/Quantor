import pytest
from kr_section_feedback import examples


def run(**kwargs):
    meta = {"source_sha256": "p", "masks_sha256": "m", "revision_id": "r"}
    row = {
        "tag": "tag",
        "gid": "id",
        "kind": "vertical",
        "view": "2",
        "z0": 0,
        "z1": 3100,
    }
    item = {
        **row,
        "group": "g",
        "sha": "p",
        "masks": "m",
        "revision": "r",
        "accepted": False,
        "decision": {"result": "same", "note": "Лист 3"},
        **kwargs,
    }
    return examples(
        {"schema": "quantor.review.sections.v1", "items": [item]},
        {"g": (meta, [row], {}, {"id": row})},
    )


def test_draft():
    assert run()[0]["accepted"] is False
    assert run(decision=None) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"sha": "wrong"},
        {"masks": ""},
        {"revision": "old"},
        {"z1": 3150},
        {"gid": "x"},
        {"accepted": True},
        {"decision": {"result": "same", "note": " "}},
        {"decision": {"result": "change", "mm": -1, "note": "План"}},
    ],
)
def test_bad_entry(bad):
    with pytest.raises(ValueError):
        run(**bad)
