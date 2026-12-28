from app.services.model_ifc import ModelSolid
from kr_precise_voids import damaged, recover_part
from kr_review_profiles import prepare

SHELL = [(0, 0), (100, 0), (100, 100), (0, 100)]
TINY = [(10, 10), (10.4, 10), (10.4, 10.4), (10, 10.4)]


def _rounded(rings):
    return [[(round(x) / 1000, round(y) / 1000) for x, y in ring] for ring in rings]


def test_no_change_to_sound_rings():
    data = [SHELL, TINY, [(20, 20), (31.1, 20), (30.9, 30), (20, 30)]]
    coarse = _rounded(data)
    assert damaged(coarse)
    fixed, proof = recover_part(coarse, data)
    assert not damaged(fixed)
    assert fixed[0] == coarse[0] and fixed[2] == coarse[2]
    assert proof["rings"] == [1] and not proof["accepted"]
    assert recover_part(fixed, data) is None


def test_no_guessing_from_another_frame_or_bad_mask():
    data = [SHELL, TINY]
    assert recover_part(_rounded(data), [SHELL, [(x + 3, y) for x, y in TINY]]) is None
    assert recover_part(_rounded(data), [SHELL, TINY[::-1][:2] + TINY[:2]]) is None


def test_micro_pore_retained_only_for_validated_source():
    solid = ModelSolid("unit", "floor_slab", SHELL, 0, 500, [TINY], precise_voids=True)
    ready, shape = prepare(solid, "group")
    assert len(ready.holes) == len(shape.interiors) == 1 and ready.precise_voids


def test_hairline_cannot_be_rounded_away_or_widened():
    data = [SHELL, [(10, 10), (10.0001, 10), (10.0001, 70), (10, 70)]]
    assert recover_part(_rounded(data), data) is None


def test_overlapping_holes_are_never_combined():
    data = [SHELL, TINY, [(9, 9), (12, 9), (12, 13), (9, 13)]]
    assert recover_part(_rounded(data), data) is None


def test_shared_tip_restored_with_neighbor_but_not_unrelated_hole():
    a = [(10.2, 10.2), (10.4, 10.2), (10.4, 10.4)]
    b = [(10.4, 10.4), (20, 10), (20, 20)]
    c = [(40.4, 35), (45, 35), (45, 45)]
    original = [SHELL, a, b, c]
    coarse = _rounded(original)
    restored, proof = recover_part(coarse, original)
    assert proof["rings"] == [1, 2]
    assert restored[1][-1] == restored[2][0]
    assert restored[3] == coarse[3]
    assert not proof["accepted"]
