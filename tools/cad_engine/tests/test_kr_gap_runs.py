"""Синтетические зазоры вертикалей КР, координаты в мм."""

import json
from copy import deepcopy
from itertools import permutations

import pytest
from kr_gap_runs import runs


def gap(key: str, z: int = 0, x: float = 0.0, **changes: object) -> dict[str, object]:
    return {
        "id": key,
        "group": "A",
        "gid": f"g-{key}",
        "view": "walls",
        "side": "bottom",
        "z0": z,
        "z1": z + 2700,
        "gap": 100,
        "neighbors": [f"slab-{z}"],
        "views": ["slabs"],
        "x": x,
        "y": 12.5,
        **changes,
    }


def test_exact_face_sets_and_order() -> None:
    items = [
        gap("b", -25, views=["R", "L", "L"], neighbors=["n2", "n1", "n1"]),
        gap("a", -25, 20, views=["L", "R"], neighbors=["n1"], z1=2000),
        gap("c", -25, 40, views=["L"]),
        gap("d", -25, 60, views=["L", "R"], gap=101),
    ]
    before = deepcopy(items)
    expected = runs(items)
    assert [r["ids"] for r in expected] == [["a", "b"], ["c"], ["d"]]
    assert expected[0] == {
        "ids": ["a", "b"],
        "accepted": False,
        "code": "repeated_gap",
        "group": "A",
        "view": "walls",
        "views": ["L", "R"],
        "side": "bottom",
        "z_mm": -25,
        "gap_mm": 100,
        "neighbor_z_mm": -125,
        "gids": ["g-a", "g-b"],
        "neighbors": ["n1", "n2"],
        "regularity": None,
    }
    assert all(r["accepted"] is False for r in expected)
    assert json.loads(json.dumps(expected, allow_nan=False)) == expected
    for order in permutations(items):
        assert runs(list(order)) == expected
    assert items == before
    assert runs([]) == []


@pytest.mark.parametrize(
    "change",
    [
        {"group": "B"},
        {"view": "other"},
        {"views": ["slabs", "other"]},
        {"side": "top", "z0": -2700, "z1": 0},
        {"z0": 1},
        {"gap": 101},
    ],
)
def test_never_merge_different_gaps(change: dict[str, object]) -> None:
    rows = runs([gap("a"), gap("b", x=1) | change])
    assert len(rows) == 2
    assert all(r["code"] == "single_gap" and r["regularity"] is None for r in rows)


def test_top_uses_only_upper_face() -> None:
    a = gap("a", side="top")
    b = gap("b", side="top", z0=1, y=0)
    c = gap("c", side="top", z1=2701, y=1)
    first, second = runs([a, b, c])
    assert first["ids"] == ["a", "b"] and first["neighbor_z_mm"] == 2800
    assert second["ids"] == ["c"] and second["z_mm"] == 2701


@pytest.mark.parametrize("centers", [(0,), (0, 500)])
def test_regular_levels_stay_separate(centers: tuple[int, ...]) -> None:
    items = [gap(f"{z}/{x}", z, x) for z in (3000, -3000, 0, 6000) for x in centers]
    rows = runs(items)
    assert rows == runs(items[::-1])
    assert [r["z_mm"] for r in rows] == [-3000, 0, 3000, 6000]
    assert sorted(i for r in rows for i in r["ids"]) == sorted(
        str(f["id"]) for f in items
    )
    for row in rows:
        assert len(row["ids"]) == len(centers)
        assert row["accepted"] is False
        assert row["regularity"] == {
            "first_mm": -3000,
            "last_mm": 6000,
            "step_mm": 3000,
            "level_count": 4,
            "centers_per_level": len(centers),
        }


@pytest.mark.parametrize(
    "items",
    [
        [gap("a"), gap("b", 3000)],
        [gap("a"), gap("b", 3000), gap("c", 6000), gap("d", 9001)],
        [gap("a"), gap("b", 3000), gap("c", 6000, x=0.01)],
        [gap("a"), gap("b", 3000), gap("c", 6000, z1=8701)],
        [gap("a"), gap("b", 3000), gap("c", 6000, neighbors=["slab-0"])],
        [gap("a"), gap("b", 3000), gap("c", 6000, view="other")],
        [gap("a"), gap("b", 3000), gap("c", 6000, views=["other"])],
        [gap("a"), gap("b", 3000), gap("c", 6000, group="B")],
        [gap("a"), gap("b", 3000), gap("c", 6000, gap=99)],
        [gap("a"), gap("b", 2700), gap("c", 5400)],
        [gap("a"), gap("b", 3000), gap("c", 6000), gap("d", 3000, 50)],
        [gap("a"), gap("b", 3000), gap("c", 6000), gap("d", 3000)],
    ],
)
def test_insufficient_or_inconsistent_evidence(items: list[dict[str, object]]) -> None:
    rows = runs(items)
    assert all(r["regularity"] is None for r in rows)
    assert sorted(i for r in rows for i in r["ids"]) == sorted(
        str(f["id"]) for f in items
    )


def test_duplicate_observations_never_vote() -> None:
    a = gap("a")
    assert runs([a, gap("a", views=["slabs", "slabs"])]) == runs([a])
    with pytest.raises(ValueError, match="id"):
        runs([a, gap("a", gap=1)])
    items = [a, gap("b", x=1, gid="g-a"), gap("c", x=2), gap("d", x=2), gap("e", x=3)]
    rows = runs(items)
    assert [r["ids"] for r in rows] == [[key] for key in "abcde"]
    assert [r["code"] for r in rows] == ["ambiguous_face"] * 4 + ["single_gap"]


@pytest.mark.parametrize(
    "change", [{"views": []}, {"neighbors": []}, {"neighbors": ["g-a"]}]
)
def test_missing_or_self_reference(change: dict[str, object]) -> None:
    a, b = runs([gap("a") | change, gap("b", x=20)])
    assert a["code"] == "unverified_neighbors"
    assert b["code"] == "single_gap"


@pytest.mark.parametrize(
    "change",
    [
        {"gap": 0},
        {"gap": True},
        {"z0": 2700},
        {"z1": 2700.0},
        {"side": "left"},
        {"view": " "},
        {"views": "slabs"},
        {"neighbors": [1]},
        {"x": float("nan")},
        {"y": float("inf")},
    ],
)
def test_invalid_input(change: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        runs([gap("a") | change])
