import pytest
from kr_review_decisions import decisions


def test_decisions():
    r = {"id": "q", "type": "scale", "sha": "a", "key": "A/1"}
    p = {"A/1": {"sha": "a"}}
    d = {"result": "same", "note": "test", "sheet": "A/1"}
    row = {**r, "decision": d, "accepted": False}
    j = {"schema": "quantor.review.sections.v1", "items": [], "issues": [row]}
    assert decisions([r], j, p)[0]["accepted"] is False
    for changes in (
        {"sha": "x"},
        {"accepted": True},
        {"decision": {**d, "sheet": "A/2"}},
        {"decision": {**d, "extent": [1, 2, -1, 2]}},
    ):
        with pytest.raises(ValueError):
            decisions([r], {**j, "issues": [{**row, **changes}]}, p)
    for issues in ([], [row, row]):
        with pytest.raises(ValueError):
            decisions([r], {**j, "issues": issues}, p)
