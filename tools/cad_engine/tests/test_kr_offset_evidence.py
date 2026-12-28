import pytest
from kr_offset_evidence import classify
from shapely import box


def p(x):
    return box(x, 0, x + 400, 400)


@pytest.mark.parametrize(
    "x,mode",
    [
        (0, "return"),
        (200, "persistent"),
        (400, "progressive"),
        (250, "continued"),
        (1200, "unknown"),
        (100, "unknown"),
    ],
)
def test_follow(x, mode):
    r = classify(p(0), p(200), {"a": p(x)}, residual_mm=1)
    assert r["mode"] == mode and r["accepted"] is False


def test_fail_closed():
    assert (
        classify(p(0), p(200), {"a": p(200), "b": p(200)}, residual_mm=0)["mode"]
        == "ambiguous"
    )
    for q, r in [(box(200, 20, 600, 420), 1), (box(210, 10, 590, 390), 0), (p(200), 6)]:
        assert classify(p(0), p(200), {"x": q}, residual_mm=r)["mode"] == "unknown"
