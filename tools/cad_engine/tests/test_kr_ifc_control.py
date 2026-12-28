from copy import deepcopy

import pytest
from kr_ifc_control import reconcile
from shapely import box


def _sample():
    records = [
        {
            "gid": k,
            "view": "3",
            "tag": k,
            "kind": "vertical",
            "z0": 0,
            "z1": 1000,
            "volume": 1.0,
            "shape_sha256": "a" * 64,
        }
        for k in ("a", "b")
    ]
    shapes = {"a": box(0, 0, 1000, 1000), "b": box(500, 0, 1500, 1000)}
    report = {
        "source_sha256": "1" * 64,
        "group": "set",
        "clashes": [{"pair": ["b", "a"], "m3": 0.5}],
        "accepted": False,
        "engineer_accepted": False,
        "faces": [],
        "source_views": {"3": {}},
        "occupied": {"union_m3": 1.5},
        "body_sum_m3": 2.0,
    }
    return report, records, shapes


def test_both_owners_and_no_repeated_credit():
    result = reconcile(*_sample())
    assert result["union_m3"] == 1.5 and result["shared"] == [
        {"gids": ["a", "b"], "volume_m3": 0.5}
    ]
    assert [r["exclusive_m3"] for r in result["elements"]] == [0.5, 0.5]
    assert not result["accepted"]


@pytest.mark.parametrize(
    "reason",
    ["pair_volume", "missing_pair", "unknown_view", "extra_pair", "quantity_mismatch"],
)
def test_disagreement_with_registry(reason):
    report, records, shapes = _sample()
    if reason == "pair_volume":
        report["clashes"][0]["m3"] = 0.25
    if reason == "missing_pair":
        report["clashes"] = []
    if reason == "unknown_view":
        records[0]["view"] = "77"
    if reason == "extra_pair":
        report["clashes"] += deepcopy(report["clashes"])
    if reason == "quantity_mismatch":
        report["occupied"]["union_m3"] = 2.0
    with pytest.raises(ValueError, match=reason):
        reconcile(report, records, shapes)


def test_recheck_gap():
    report, records, shapes = _sample()
    report.update(
        clashes=[],
        faces=[
            {
                "gid": "a",
                "neighbors": ["b"],
                "side": "top",
                "code": "clearance",
                "gap_mm": 150,
            }
        ],
    )
    records[1].update(z0=1150, z1=2150)
    report["occupied"]["union_m3"] = 2
    assert reconcile(report, records, shapes)["issues"][0]["gap_mm"] == 150
    report["faces"][0]["gap_mm"] = 125
    with pytest.raises(ValueError, match="gap_mismatch"):
        reconcile(report, records, shapes)
