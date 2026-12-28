import pytest
from kr_export_batch import batches


def test_split():
    sizes = {"d": 1, "a": 10, "c": 4, "b": 5}
    assert batches(sizes, 2) == [["a"], ["b", "c", "d"]]
    assert batches(dict(reversed(list(sizes.items()))), 2) == batches(sizes, 2)
    assert batches({"x": 1}) == [["x"]]
    assert batches({}) == []
    for bad, n in [({"x": -1}, 1), (sizes, 0)]:
        with pytest.raises(ValueError):
            batches(bad, n)
