"""Сравнение ревизий реестра: строго по gid, с балансом объёма."""

import json
from copy import deepcopy

import pytest
from kr_revision_diff import compare


def body(gid="a", **changes):
    return {
        "gid": gid,
        "tag": f"1:{gid}:1",
        "view": "1",
        "kind": "wall",
        "z0": 0,
        "z1": 3000,
        "volume": 3.0,
        "shape_sha256": "a" * 64,
        **changes,
    }


def test_unchanged_ignores_order_hash_case_and_other_fields():
    before = [body("a"), body("b")]
    after = [body("b", shape_sha256="A" * 64), body("a", ambiguous=True)]
    result = compare(before, after)
    assert [(r["gid"], r["code"]) for r in result["rows"]] == [
        ("a", "unchanged"),
        ("b", "unchanged"),
    ]
    assert result["delta_m3"] == 0
    assert result["summary"]["unchanged"] == sum(result["summary"].values()) == 2


@pytest.mark.parametrize(
    ("change", "code", "changes"),
    [
        ({"z0": 100, "z1": 3100}, "moved_z", ["moved_z"]),
        ({"z0": -100, "z1": 2900}, "moved_z", ["moved_z"]),
        ({"z1": 3300, "volume": 3.3}, "height", ["height", "quantity"]),
        ({"z0": 300, "volume": 2.7}, "height", ["height", "quantity"]),
        ({"z0": 100, "z1": 2900, "volume": 2.8}, "height", ["height", "quantity"]),
        (
            {"z0": 100, "z1": 3400, "volume": 3.3},
            "height",
            ["height", "moved_z", "quantity"],
        ),
        ({"shape_sha256": "b" * 64}, "shape", ["shape"]),
        ({"shape_sha256": "b" * 64, "volume": 4}, "shape", ["shape", "quantity"]),
        ({"kind": "column"}, "kind", ["kind"]),
        ({"view": "2"}, "source", ["source"]),
        ({"tag": "1:a:2"}, "source", ["source"]),
        ({"volume": 3.1}, "quantity", ["quantity"]),
        (
            {
                "kind": "column",
                "shape_sha256": "b" * 64,
                "z0": 1,
                "z1": 3002,
                "view": "2",
                "volume": 5,
            },
            "kind",
            ["kind", "shape", "height", "moved_z", "source", "quantity"],
        ),
    ],
)
def test_change(change, code, changes):
    after = body(**change)
    result = compare([body()], [after])
    (row,) = result["rows"]
    assert row["code"] == code
    assert row["changes"] == changes
    assert row["delta_m3"] == pytest.approx(after["volume"] - 3)
    assert row["dz0_mm"] == after["z0"]
    assert row["dz1_mm"] == after["z1"] - 3000
    assert row["height_delta_mm"] == after["z1"] - after["z0"] - 3000
    assert result["summary"][code] == 1
    assert {k for k, n in result["changes"].items() if n} == set(changes)


def test_same_body_with_new_gid_is_not_matched():
    result = compare([body("a")], [body("b", tag="1:a:1")])
    assert [(r["gid"], r["code"], r["delta_m3"]) for r in result["rows"]] == [
        ("a", "removed", -3),
        ("b", "added", 3),
    ]
    assert result["rows"][0]["after"] is None
    assert result["rows"][1]["before"] is None
    assert result["delta_m3"] == 0


def test_balance_order_and_direction():
    before = [body("a"), body("b", volume=0.1), body("c", volume=0.2)]
    after = [body("c", volume=0.3), body("d", volume=7.7), body("a")]
    source = deepcopy((before, after))
    result = compare(before, after)
    assert result == compare(before[::-1], after[::-1])
    assert (before, after) == source
    assert result["before_m3"] == pytest.approx(3.3)
    assert result["after_m3"] == pytest.approx(11)
    assert result["delta_m3"] == pytest.approx(7.7)
    assert result["delta_m3"] == pytest.approx(
        sum(r["delta_m3"] for r in result["rows"])
    )
    assert compare(after, before)["delta_m3"] == pytest.approx(-7.7)
    json.dumps(result, allow_nan=False)


def test_empty_sides():
    assert compare([], [])["rows"] == []
    assert compare([], [body()])["summary"]["added"] == 1
    assert compare([body()], [])["delta_m3"] == -3


def test_acceptance_is_not_carried():
    accepted = body(engineer_accepted=True, accepted=True)
    result = compare([accepted], [accepted])
    assert result["engineer_accepted"] is False
    assert "accepted" not in json.dumps(result["rows"])


def test_volume_noise_is_not_a_change():
    (row,) = compare([body(volume=0.3)], [body(volume=0.1 + 0.2)])["rows"]
    assert row["code"] == "unchanged"


def test_duplicate_gid():
    for sides in (([body(), body()], []), ([], [body(), body(view="2")])):
        with pytest.raises(ValueError, match="duplicate_gid"):
            compare(*sides)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("gid", ""),
        ("gid", None),
        ("gid", " a"),
        ("tag", 1),
        ("view", " "),
        ("kind", None),
        ("z0", None),
        ("z0", True),
        ("z1", "3000"),
        ("z1", 0),
        ("z1", -1),
        ("z1", float("inf")),
        ("volume", float("nan")),
        ("volume", 0),
        ("volume", -1),
        ("volume", 10**400),
        ("shape_sha256", None),
        ("shape_sha256", "a" * 63),
        ("shape_sha256", "g" * 64),
        ("shape_sha256", "a" * 64 + "\n"),
    ],
)
def test_bad_value(key, value):
    for sides in (([body(**{key: value})], []), ([], [body(**{key: value})])):
        with pytest.raises(ValueError, match="bad_"):
            compare(*sides)


@pytest.mark.parametrize("key", list(body()))
def test_missing_field(key):
    row = body()
    del row[key]
    with pytest.raises(ValueError, match=f"bad_value .* {key}"):
        compare([row], [])


def test_bad_record():
    with pytest.raises(TypeError, match="bad_record"):
        compare(["a"], [])
