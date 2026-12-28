"""Сохранение GlobalId: перенумерация рамок, перестановки, отказы при неоднозначности."""

import json
from copy import deepcopy
from hashlib import sha256
from itertools import permutations

import pytest
from kr_guid_lock import match


def body(gid, shape, *, view="4.1", **changes):
    return {
        "gid": gid,
        "view": view,
        "tag": f"{view}:{gid}",
        "kind": "monolith_wall",
        "z0": 0,
        "z1": 3000,
        "volume": 1.5,
        "shape_sha256": sha256(shape.encode()).hexdigest(),
        "scope": "axes-1",
        **changes,
    }


OLD = [body("A", "a"), body("B", "b"), body("C", "c")]


def check(before, after, code, mapping=None, lost=(), added=()):
    source = deepcopy((before, after))
    result = match(before, after)
    assert result == {
        "ok": code in {"matched", "partial"},
        "code": code,
        "mapping": mapping or {},
        "unmatched_before": list(lost),
        "unmatched_after": list(added),
        "accepted": False,
    }
    json.dumps(result, allow_nan=False)
    assert (before, after) == source


def test_same_file():
    check(OLD, OLD[::-1], "matched", {"A": "A", "B": "B", "C": "C"})


def test_new_frame_number_tag_and_gid():
    after = [body("N", "a", view="4.7"), body("M", "b", view="4"), OLD[2]]
    check(OLD, after, "matched", {"N": "A", "M": "B", "C": "C"})


@pytest.mark.parametrize("gids", list(permutations("ABC")))
def test_permutation(gids):
    after = [body(g, s, view="4.2") for g, s in zip(gids, "abc", strict=True)]
    check(OLD, after, "matched", dict(zip(gids, "ABC", strict=True)))


def test_added_and_lost():
    after = [body("X", "a"), body("Z", "new"), body("C", "c")]
    check(OLD, after, "partial", {"X": "A", "C": "C"}, ["B"], ["Z"])


def test_first_import():
    check([], OLD, "partial", added=["A", "B", "C"])
    check([], [], "matched")


@pytest.mark.parametrize(
    "change",
    [
        {"scope": "axes-2"},
        {"view": "5.1"},
        {"view": "41"},
        {"kind": "column"},
        {"z0": -1},
        {"z1": 3001},
        {"shape_sha256": "f" * 64},
    ],
)
def test_other_body(change):
    check(OLD[:1], [body("N", "a", **change)], "partial", lost=["A"], added=["N"])


def test_number_type_hash_case_and_volume_noise():
    new = body("N", "a", z0=-0.0, z1=3000.0, volume=1.5 + 1e-12)
    new["shape_sha256"] = new["shape_sha256"].upper()
    check(OLD[:1], [new], "matched", {"N": "A"})


def test_collision_with_new_body():
    # Новое тело получило gid A, а прежнее тело A прочитано под номером N.
    after = [body("A", "new"), body("N", "a")]
    check(OLD[:1], after, "collision", added=["A"])
    # После выдачи новому телу свободного gid повторный вызов проходит.
    after[0] = body("Z", "new")
    check(OLD[:1], after, "partial", {"N": "A"}, added=["Z"])


def test_changed_body_keeps_own_gid():
    after = [body("A", "a2"), *OLD[1:]]
    check(OLD, after, "partial", {"B": "B", "C": "C"}, ["A"], ["A"])


@pytest.mark.parametrize("volume", [1.5, 2.0])
def test_duplicate_bodies(volume):
    twin = body("T", "a", view="4.2", volume=volume)
    check([*OLD, twin], OLD, "ambiguous", lost=["A", "T"], added=["A"])
    check(OLD, [*OLD, twin], "ambiguous", lost=["A"], added=["A", "T"])
    check(OLD, [*OLD, body("X", "n"), body("Y", "n")], "ambiguous", added=["X", "Y"])


def test_same_shape_in_other_place_is_not_duplicate():
    before = [
        body("A", "a"),
        body("B", "a", view="5.1"),
        body("C", "a", scope="axes-2"),
        body("D", "a", z0=3000, z1=6000),
    ]
    after = [row | {"gid": new} for row, new in zip(before, "BCDA", strict=True)]
    check(before, after, "matched", {"A": "D", "B": "A", "C": "B", "D": "C"})


def test_volume_conflict():
    after = [body("N", "a", volume=1.6), *OLD[1:]]
    check(OLD, after, "volume_conflict", lost=["A"], added=["N"])


def test_duplicate_gid():
    rows = [body("A", "a"), body("A", "b")]
    check(rows, OLD, "duplicate_gid")
    check(OLD, rows, "duplicate_gid")


@pytest.mark.parametrize(
    "change",
    [
        {"gid": ""},
        {"gid": " A"},
        {"view": ".1"},
        {"view": 4},
        {"kind": None},
        {"scope": ""},
        {"z0": True},
        {"z0": 3000},
        {"z1": float("nan")},
        {"z1": float("inf")},
        {"volume": 0},
        {"volume": "1.5"},
        {"shape_sha256": "abc"},
    ],
)
def test_bad_row(change):
    bad = [OLD[0] | change]
    assert match(bad, OLD)["code"] == match(OLD, bad)["code"] == "bad_row"
    assert match(OLD, bad)["mapping"] == {}


def test_missing_field_and_bad_container():
    row = {key: value for key, value in OLD[0].items() if key != "scope"}
    check(OLD, [row], "bad_row")
    check(OLD, [None], "bad_row")
    check(None, OLD, "bad_row")
