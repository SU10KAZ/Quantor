import pytest
from kr_scale_regions import regions


def test_regions():
    a = [
        (100, 0, 0, 1, 0),
        (200, 0, 1, 2, 1),
        (300, 0, 2, 3, 2),
        (100, 0, 0, 0, 1),
        (200, 1, 0, 1, 2),
    ]
    b = [(v * 2, x + 10, y, u + 10, w) for v, x, y, u, w in a]
    r = regions(a + b + [(100, 1, 0, 0, 0)])
    assert r == regions(reversed(b + a))
    assert len(r) == 2 and all(
        g["separate"] and g["supported"] and not g["accepted"] and g["count"] == 5
        for g in r
    )
    assert not regions(a[:3])[0]["supported"]
    with pytest.raises(ValueError):
        regions([(1, 1, 1, 1, 1)])
