"""Локальная сверка не подтверждает высоту и не заполняет вырез."""

import pytest
from site_contacts_check import Part, Patch, Scene, check


def _strip(a: float, b: float) -> Part:
    return [[(a, 0), (b, 0), (b, 1), (a, 1), (a, 0)]]


def _patch(a: float, b: float, z: int, depth: int) -> Patch:
    return {"parts_m": [_strip(a, b)], "top_mm": z, "thickness_mm": depth, "source": "fill"}


def _scene() -> Scene:
    return {
        "accepted": False,
        "views": {
            "a": {"slabs_m": [_strip(0, 4)], "verticals_m": [_strip(0, 4)]},
            "b": {"slabs_m": [_strip(0, 3)], "verticals_m": []},
        },
        "levels": [
            {
                "slab_view": "a",
                "vertical_view": "a",
                "top_mm": 0,
                "thickness_mm": 200,
                "vertical_top_mm": 2800,
            },
            {
                "slab_view": "b",
                "vertical_view": None,
                "top_mm": 3000,
                "thickness_mm": 200,
                "vertical_top_mm": None,
            },
        ],
    }


def test_joint_partition_with_capital_and_lower_step() -> None:
    scene = _scene()
    scene["trial"] = {
        "accepted": False,
        "views": {
            "a": {"patches": [_patch(0, 1, -100, 200), _patch(1, 4, 0, 200)]},
            "b": {"patches": [_patch(0, 2, 3000, 400), _patch(2, 4, 3000, 200)]},
        },
    }
    contacts = check(scene)["contacts"]
    assert isinstance(contacts, list)
    contact = contacts[0]
    assert contact["both_share"] == 0.75
    assert [p["share"] for p in contact["pieces"]] == [0.25] * 3
    spans = contact["intervals"][0]["pieces"]
    assert [p["clear_mm"] for p in spans] == [2700, 2600, 2800]
    assert all(not p["included"] and p["status"] == "candidate" for p in spans)


def test_disjoint_contacts_and_unresolved_remainder() -> None:
    scene = _scene()
    scene["views"]["a"]["slabs_m"] = [_strip(3, 4)]
    contacts = check(scene)["contacts"]
    assert isinstance(contacts, list)
    assert contacts[0]["both_share"] == 0 and not contacts[0]["pieces"]
    scene = _scene()
    scene["trial"] = {"accepted": False, "views": {"b": {"patches": [_patch(0, 1, 3000, 200)]}}}
    contacts = check(scene)["contacts"]
    assert isinstance(contacts, list)
    first, rest = contacts[0]["intervals"][0]["pieces"]
    assert first["status"] == "conditional" and not first["included"]
    assert rest["status"] == "unknown" and rest["clear_mm"] is None


def test_overlap_and_foreign_grid_are_not_resolved_by_order() -> None:
    scene = _scene()
    scene["levels"][0]["grid"] = "1"
    scene["levels"][1]["grid"] = "2"
    with pytest.raises(ValueError, match="different_scope"):
        check(scene)
    scene = _scene()
    scene["trial"] = {
        "accepted": False,
        "views": {"b": {"patches": [_patch(0, 2, 3000, 200), _patch(1, 3, 3000, 400)]}},
    }
    with pytest.raises(ValueError, match="overlapping_patches"):
        check(scene)
