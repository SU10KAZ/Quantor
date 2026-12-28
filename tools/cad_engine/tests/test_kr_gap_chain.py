"""Синтетические проверки восстановления вертикали в отдельном варианте."""

import pytest
from kr_gap_chain import trials
from shapely import box


def _scene():
    meta = {
        "accepted": False,
        "group": "g",
        "revision_id": "r",
        "source_sha256": "a",
        "masks_sha256": "b",
    }
    rows = {}
    shapes = {}
    masks = {}

    def add(key, view, start, end, shape, kind="vertical"):
        rows[key] = {
            "gid": key,
            "view": view,
            "tag": f"{view}:{key}:1",
            "kind": kind,
            "z0": start,
            "z1": end,
        }
        shapes[key] = shape
        masks.setdefault(view, {})[key] = {"key": key, "kind": kind, "shape": shape}

    p = box(0, 0, 500, 500)
    add("under", "A", -3000, -200, p)
    add("base", "B", -200, 0, box(-1000, -1000, 2500, 1000), "floor_slab")
    add("one", "B", 0, 3000, box(1000, 0, 1300, 300))
    add("two", "B", 0, 3000, box(1500, 0, 1800, 300))
    add("deck", "C", 3000, 3200, box(-1000, 498, 2500, 2000), "floor_slab")
    add("top", "C", 3200, 6200, box(0, -2, 500, 498))
    masks["B"]["pillar"] = {"key": "pillar", "kind": "vertical", "shape": p}
    item = {
        **rows["top"],
        "id": "case",
        "linked": "base",
        "type": "clearance",
        "side": "bottom",
        "group": "g",
        "revision": "r",
        "sha": "a",
        "masks": "b",
    }
    return meta, rows, shapes, masks, {"A": 0.0, "B": 0.0, "C": 1.0}, [item]


def test_exact_lower_mask_partial_contact():
    scene = _scene()
    patches, facts = trials(*scene)
    stand, cap = patches
    assert facts["case"]["tags"] == [p["tag"] for p in patches]
    assert facts["case"]["reason"] == "trial"
    assert facts["case"]["accepted"] is False
    assert all(p["accepted"] is False for p in patches)
    assert stand["shape"].equals(scene[2]["under"])
    assert cap["shape"].union(scene[2]["deck"]).covers(stand["shape"])
    assert not cap["shape"].covers(scene[2]["top"])
    assert stand["z1"] == cap["z0"] == 3000
    assert cap["storey"] == stand["z0"] == 0


def test_repeated_profile_closes_external_edge():
    scene = _scene()
    scene[2]["base"] = box(1, -1000, 2500, 1000)
    patches, _ = trials(*scene)
    edge, stand, _ = patches
    assert edge["shape"].equals(box(0, 0, 1, 500))
    assert edge["z1"] == stand["z0"]
    assert edge["shape"].union(scene[2]["base"]).covers(stand["shape"])


@pytest.mark.parametrize(
    ("key", "shape", "reason"),
    [
        ("under", box(0, 0, 499, 500), "no_repeat"),
        ("base", box(20, -1000, 2500, 1000), "open_base"),
        ("deck", box(1000, 1000, 1500, 1600), "ambiguous_level"),
        ("deck", box(0, 100, 1000, 600), "bad_cap"),
        ("one", box(250, 250, 450, 450), "clash"),
    ],
)
def test_fail_as_a_whole(key, shape, reason):
    scene = _scene()
    scene[2][key] = shape
    patches, facts = trials(*scene)
    assert patches == []
    assert facts["case"]["reason"] == reason
    assert facts["case"]["tags"] == []


def test_missing_or_ambiguous_evidence():
    scene = _scene()
    masks = scene[3]["B"]
    masks["duplicate"] = masks["pillar"]
    assert trials(*scene)[1]["case"]["reason"] == "multiple_masks"
    masks.clear()
    assert trials(*scene)[1]["case"]["reason"] == "no_mask"
    scene[-1][0].update(linked="", type="no_projection")
    assert trials(*scene)[1]["case"]["reason"] == "no_projection"


def test_reject_accepted_or_different_sources():
    scene = _scene()
    scene[0]["accepted"] = True
    with pytest.raises(ValueError, match="draft_required"):
        trials(*scene)
    scene[0].update(accepted=False, masks_sha256="changed")
    with pytest.raises(ValueError, match="different_revision"):
        trials(*scene)


def test_refuse_duplicate_trials():
    scene = _scene()
    scene[-1].append(scene[-1][0])
    with pytest.raises(ValueError, match="conflicting_trials"):
        trials(*scene)
