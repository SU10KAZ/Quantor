import pytest
from kr_success import score


def measure(ids=("x", "y"), open_ids=("y",), now=2, lost=False, kind="clearance"):
    rows = [{"id": k, "gid": k, "group": "A-1", "type": kind} for k in ("x", "y")]
    queue = {"cases": [{"ids": open_ids}], "fixed": {"x": {"reason": "contact"}}}
    status = {
        "x": {"now": now, "opposite": 1, "parts": ["p"]},
        "y": {"now": 2, "opposite": 2, "parts": ["m"]},
    }
    audit = [
        {
            "group": "A-1",
            "lost": lost,
            "degraded": [],
            "extra": [],
            "clashes": [],
            "err": 0,
        }
    ]
    return score(rows, queue, status, audit, {}, baseline_ids=ids)


def test_open_and_partial():
    assert measure()["percent"] == 50
    assert measure()["one_sided"] == 1
    assert measure(now=1)["verified"] == 0
    assert measure(lost=True)["failed"] == ["x"]
    assert measure(kind="scale")["verified"] == 0


@pytest.mark.parametrize(
    "ids,opened",
    [
        (("x",), ("y",)),
        (("x", "y"), ("y", "y")),
        (("x", "y"), ()),
        (("x", "y"), ("x", "y")),
    ],
)
def test_bad_partition(ids, opened):
    with pytest.raises(ValueError):
        measure(ids, opened)
