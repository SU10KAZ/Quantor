import pytest
from kr_inclined_trial import loft
from shapely import box


def test_loft():
    a = box(0, 0, 1000, 1000)
    assert loft(a, box(500, 0, 1500, 1000), 3000) == 3
    assert loft(a, box(500, 0, 2500, 2000), 3000) == 7
    for p, h in [(a, 0), (a.buffer(1), 100)]:
        with pytest.raises(ValueError):
            loft(a, p, h)
