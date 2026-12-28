"""Повторный импорт КР: прежние тела неизменны, новые — корректны и не повторяют имеющиеся."""

import json
from copy import deepcopy
from hashlib import sha256

import pytest
from kr_import_delta import audit


def body(gid, kind="monolith_wall", *, area=1.0, z0=0, z1=3000, **changes):
    return {
        "gid": gid,
        "tag": f"1:{gid}:1",
        "view": "1",
        "kind": kind,
        "z0": z0,
        "z1": z1,
        "volume": area * (z1 - z0) / 1000,
        "shape_sha256": sha256(gid.encode()).hexdigest(),
        **changes,
    }


WALL = body("w")
SLAB = body("s", "floor_slab", area=200.0, z0=-200, z1=0)
BEAM = body("b", "beam", area=2.0, z0=-600, z1=-200)
OLD = [WALL, SLAB, BEAM]


def check(before, after, ok, code, **lists):
    source = deepcopy((before, after))
    result = audit(before, after)
    assert (result["ok"], result["code"]) == (ok, code)
    assert result["accepted"] is False
    assert set(result) == {
        "ok",
        "code",
        "kept",
        "added",
        "lost",
        "changed",
        "accepted",
    }
    for name, gids in lists.items():
        assert result[name] == gids
    json.dumps(result, allow_nan=False)
    assert (before, after) == source


def test_returned_plate():
    plate = body("p", "floor_slab", area=150.0, z0=2800, z1=3000)
    check(
        OLD,
        [plate, *reversed(OLD)],
        True,
        "added",
        kept=["b", "s", "w"],
        added=["p"],
        lost=[],
        changed=[],
    )


def test_two_columns_and_wall_after_split():
    new = [
        body("c1", "monolith_column", area=0.16),
        body("c2", "monolith_column", area=0.16),
        body("w2", "monolith_wall", area=0.6),
    ]
    check(OLD, OLD + new, True, "added", added=["c1", "c2", "w2"])
    # Разбитое тело само исчезло: части его не заменяют.
    check(OLD, [SLAB, BEAM, *new], False, "lost", lost=["w"], added=["c1", "c2", "w2"])


def test_same_set():
    check(OLD, deepcopy(OLD), True, "unchanged", kept=["b", "s", "w"], added=[])


@pytest.mark.parametrize("gone", OLD)
def test_loss_is_not_paid_by_volume(gone):
    rest = [r for r in OLD if r is not gone]
    big = body("big", "floor_slab", area=5000.0, z0=5000, z1=5300)
    check(OLD, [*rest, big], False, "lost", lost=[gone["gid"]], added=["big"])


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "monolith_column"},
        {"kind": "beam"},
        {"shape_sha256": "f" * 64},
        {"z0": 10, "z1": 3010},
        {"z1": 3010, "volume": 3.01},
        {"volume": 3.001},
        {"view": "2"},
        {"tag": "1:other:1"},
    ],
)
def test_previous_body_is_frozen(change):
    after = [WALL | change, SLAB, BEAM, body("n")]
    check(OLD, after, False, "changed", changed=["w"], kept=["b", "s"], added=["n"])


def test_loss_reported_with_change():
    after = [WALL | {"volume": 4.0}, SLAB]
    check(OLD, after, False, "lost", lost=["b"], changed=["w"], kept=["s"])


def test_same_body_under_new_gid():
    after = [WALL | {"gid": "n", "tag": "1:n:1"}, SLAB, BEAM]
    check(OLD, after, False, "identity_changed", lost=["w"], added=["n"])
    # Второе тело пропало по-настоящему.
    check(OLD, after[:2], False, "lost", lost=["b", "w"])


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"kind": "beam"},
        {"view": "2", "tag": "2:n:1"},
        {"z0": 2000, "z1": 4000, "volume": 2.0},
    ],
)
def test_duplicate_body(change):
    twin = WALL | {"gid": "n", "tag": "1:n:1"} | change
    check(OLD, [*OLD, twin], False, "duplicate_body", added=["n"], lost=[])


def test_duplicate_among_new_bodies():
    first = body("n1")
    second = first | {"gid": "n2", "tag": "1:n2:1"}
    check(OLD, [*OLD, first, second], False, "duplicate_body", added=["n1", "n2"])


def test_same_mask_on_next_storey():
    upper = WALL | {"gid": "n", "z0": 3000, "z1": 6300, "volume": 3.3}
    check(OLD, [*OLD, upper], True, "added", added=["n"])


def test_same_mask_twice_on_one_height():
    other = body("n", tag=WALL["tag"])
    check(OLD, [*OLD, other], False, "duplicate_source", added=["n"])


def test_inherited_duplicate_is_not_blamed_on_import():
    before = [*OLD, WALL | {"gid": "x", "tag": "2:x:1", "view": "2"}]
    check(before, [*before, body("n")], True, "added", added=["n"])


@pytest.mark.parametrize(
    ("kind", "ok"),
    [
        ("floor_slab", True),
        ("foundation_slab", True),
        ("slab_thickening", True),
        ("capital", True),
        ("beam", True),
        ("monolith_wall", True),
        ("monolith_column", True),
        ("monolith_pylon", True),
        ("vertical", False),
        ("slab", False),
        ("masonry", False),
    ],
)
def test_kind_of_new_body(kind, ok):
    check(OLD, [*OLD, body("n", kind)], ok, "added" if ok else "unknown_kind")


def test_untyped_previous_body_is_kept():
    before = [body("v", "vertical")]
    check(before, [*before, body("n")], True, "added", kept=["v"])


def test_volume_must_follow_profile():
    upper = WALL | {"gid": "n", "z0": 3000, "z1": 6000, "volume": 3.1}
    check(OLD, [*OLD, upper], False, "shape_volume_mismatch")
    check(OLD, [*OLD, body("n", volume=1e-8)], False, "degenerate_body")


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"volume": 0}, "bad_value"),
        ({"volume": -1.0}, "bad_value"),
        ({"volume": float("nan")}, "bad_value"),
        ({"volume": True}, "bad_value"),
        ({"z1": float("inf")}, "bad_value"),
        ({"z1": 0}, "bad_height"),
        ({"shape_sha256": "abc"}, "bad_value"),
        ({"shape_sha256": None}, "bad_value"),
        ({"kind": ""}, "bad_value"),
        ({"view": None}, "bad_value"),
        ({"gid": "w"}, "duplicate_gid"),
    ],
)
def test_bad_row_is_refused_on_both_sides(change, code):
    rows = [*OLD, body("n") | change]
    for before, after in ((OLD, rows), (rows, OLD)):
        result = audit(before, after)
        assert (result["ok"], result["code"]) == (False, code)
        assert not any(result[k] for k in ("kept", "added", "lost", "changed"))
        assert result["accepted"] is False


@pytest.mark.parametrize(
    ("rows", "code"),
    [(None, "bad_rows"), ({}, "bad_rows"), (["w"], "bad_record"), ([{}], "bad_value")],
)
def test_bad_input(rows, code):
    check(OLD, rows, False, code)
    check(rows, OLD, False, code)


def test_empty_sides():
    check([], OLD, True, "added", added=["b", "s", "w"])
    check(OLD, [], False, "lost", lost=["b", "s", "w"])
    check([], [], False, "no_bodies")
