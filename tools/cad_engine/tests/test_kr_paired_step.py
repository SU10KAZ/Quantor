import pytest
from kr_paired_step import matched_stems, paired_step
from shapely import box


def test_recess():
    d = {
        "label_pt": [1, 1, 2, 2],
        "closed_share": 1,
        "top_mm": -500,
        "plate_top_mm": 0,
        "mm": 200,
        "plate_mm": 200,
    }
    a = box(0, 0, 5000, 5000)
    b = box(0, 0, 2000, 2000)
    c = box(100, 100, 900, 900)

    def build(head):
        return paired_step(a, b, d, -700, -500, -200, 0, [], [c], [head])

    assert build(c).equals(b)
    assert build(box(200, 100, 3000, 900)) is None
    assert build(box(1200, 100, 1900, 900)) is None


def test_unpaired():
    p = box(0, 0, 500, 500)
    r = {"view": "a", "kind": "vertical", "z0": 0}
    step = {"view": "a", "tag": "t", "storey": 0, "z1": -500, "shape": p}
    stem = dict(
        r,
        basis="stem",
        step="t",
        mate="i",
        storey=0,
        z0=-500,
        z1=0,
        accepted=False,
        shape=p,
    )

    def match(stems):
        return matched_stems(step, stems, {"i": r}, {"i": p})

    assert match([stem]) == {"i"}
    for ss in [
        [stem, stem],
        [dict(stem, accepted=True)],
        [dict(stem, z0=-400)],
        [dict(stem, shape=p.buffer(-1))],
    ]:
        with pytest.raises(ValueError):
            match(ss)
