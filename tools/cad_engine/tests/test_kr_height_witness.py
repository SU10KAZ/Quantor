"""Проверки закрытия только доказанно неприменимой подрезки."""

import pytest
from kr_height_witness import witness
from shapely import box

P = box(0, 0, 500, 500)
FULL = box(-50, -50, 600, 600)
ITEM = {
    "type": "change",
    "code": "ok",
    "gid": "a",
    "group": "group",
    "tag": "t",
    "z0": 0,
    "z1": 3000,
    "target": 2700,
    "profile": P,
    "revision": "r",
    "sha": "s",
    "masks": "m",
}
BASE = ("b", -300, 0, FULL)
ROOF = ("c", 3000, 3200, FULL)
OWN = [(0, 3000, P)]


def audit(*modes):
    proof = {}
    for mode in modes:
        proof.setdefault(mode, []).append(
            {
                "code": "section_geometry",
                "accepted": False,
                "base_mm": 0,
                "top_mm": 3000 if mode == "original" else 2700,
                "measured_mm": 3000 if mode == "original" else 2700,
            }
        )
    pages = [{"page": 3, "cuts": [{"name": "A", "proof": proof}]}]
    return {
        "schema": "quantor.section.audit.v2",
        "accepted": False,
        "revision": "r",
        "source_sha256": "s",
        "masks_sha256": "m",
        "items": {
            "a": {
                "accepted": False,
                "kind": "vertical",
                "group": "group",
                "tag": "t",
                "bottom": 0,
                "original": 3000,
                "trial": 2700,
                "pages": pages,
            }
        },
    }


def test_confirmed_soffit():
    result = witness(ITEM, OWN, [BASE, ROOF], {"b", "c"}, audit("original"))
    assert result["resolved"] and result["accepted"] is False
    assert result["mate"] == "c"
    assert result["target_slabs"] == []
    assert result["plate_share"] == 0


@pytest.mark.parametrize(
    "modes", [(), ("trial",), ("trial", "original"), ("original", "original")]
)
def test_section_required(modes):
    assert not witness(ITEM, OWN, [BASE, ROOF], {"b", "c"}, audit(*modes))["resolved"]


def test_bad_revision():
    with pytest.raises(ValueError, match="different_revision"):
        witness(ITEM, OWN, [BASE, ROOF], {"b", "c"}, dict(audit(), revision="old"))


def test_incomplete_contact_even_when_rounded_share_is_one():
    roof = ("c", 3000, 3200, box(0, 0, 499.99999, 500))
    result = witness(ITEM, OWN, [BASE, roof], {"b", "c"}, audit("original"))
    assert not result["resolved"]
    assert result["chain"]["top_share"] == 1
    assert result["top_gap"]["area_mm2"] == pytest.approx(0.005)
    assert result["top_gap"]["bounds_mm"] == [499.99999, 0, 500, 500]


def test_vertical_is_not_a_slab():
    result = witness(ITEM, OWN, [BASE, ROOF], {"b"}, audit())
    assert result["reason"] == "vertical_joint" and not result["resolved"]
    assert not witness(ITEM, OWN, [BASE, ROOF], {"b"}, audit("original"))["resolved"]


@pytest.mark.parametrize(
    "neighbors",
    [
        [BASE],
        [ROOF],
        [BASE, ROOF, ("extra", 2700, 2720, P)],
        [BASE, ROOF, ("extra", 1700, 1800, P)],
    ],
)
def test_missing_or_clashing_contact(neighbors):
    result = witness(ITEM, OWN, neighbors, {"b", "c", "extra"}, audit("original"))
    assert not result["resolved"]


def test_blocked_and_conflict_stay_open():
    for kind in ("blocked", "conflict"):
        item = dict(ITEM, type=kind, code="base_incomplete")
        assert not witness(item, OWN, [BASE, ROOF], {"b", "c"}, audit("original"))[
            "resolved"
        ]


def test_unreliable_measurement():
    report = audit("original")
    report["items"]["a"]["pages"][0]["cuts"][0]["proof"]["original"][0][
        "measured_mm"
    ] = 2700
    with pytest.raises(ValueError, match="invalid_proof"):
        witness(ITEM, OWN, [BASE, ROOF], {"b", "c"}, report)


def test_select_incomplete_base_before_roof():
    partial = ("b", -300, 0, box(0, 0, 450, 500))
    result = witness(ITEM, OWN, [partial, ROOF], {"b", "c"}, audit())
    assert result["mate"] == "b"
    assert result["base_gap"]["area_mm2"] == 25000
    assert result["reason"] == "open_base"
