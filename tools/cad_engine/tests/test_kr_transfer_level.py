"""Синтетические планы. Слабый контакт не становится принятым."""

import json

import pytest
from kr_transfer_level import propose
from shapely import box
from shapely.affinity import rotate, translate


def plans():
    lo, hi = "ground", "attic"
    z, h = -700, 2900
    base = box(-200, -200, 8800, 6900)
    lower = {"sl": {"kind": "slab", "shape": base}}
    upper = {}
    rows = {"sl": {"kind": "floor_slab", "view": lo, "z0": z - 180, "z1": z}}
    sh = {"sl": base}
    for i, (x, y) in enumerate([(800, 2200), (3700, 4500), (6500, 2300)]):
        key = f"fixed{i}"
        shape = box(x, y, x + 500, y + 500)
        lower[key] = {"kind": "vertical", "shape": shape}
        upper[key] = {"kind": "vertical", "shape": translate(shape, 1, -1)}
        rows[key] = {"kind": "vertical", "view": lo, "z0": z, "z1": h}
        sh[key] = shape
    ids = []
    for i, x in enumerate([400, 3200, 7100]):
        p = box(x, 0, x + 450, 500)
        q = translate(p, 0, 300 + i)
        lower[f"p{i}"] = {"kind": "vertical", "shape": p}
        upper[f"q{i}"] = {"kind": "vertical", "shape": q}
        gid = f"target{i}"
        rows[gid] = {"kind": "vertical", "view": hi, "z0": h, "z1": h + 960}
        sh[gid] = q
        ids.append(gid)
    return {lo: lower, hi: upper}, rows, sh, lo, hi, z, h, ids


def test_repeated_row_is_evidence_for_lower_profile_only():
    maps, rows, sh, lo, hi, z, h, ids = plans()
    result = propose(maps, rows, sh, lo, hi, z, h, ids[::-1] + ids)
    assert len(result) == 3
    assert len({r["tag"] for r in result}) == 3
    for i, r in enumerate(result):
        assert (r["view"], r["kind"], r["z0"], r["z1"]) == (lo, "vertical", z, h)
        assert r["shape"] is maps[lo][f"p{i}"]["shape"]
        assert not r["shape"].equals(sh[ids[i]])
        assert r["accepted"] is False
        assert r["basis"] == "repeated_offset_row"
        proof = r["evidence"]
        assert isinstance(proof, dict)
        json.dumps(proof, allow_nan=False)
        assert proof["gid"] == ids[i]
        assert proof["row"] == ids
        assert proof["offset_mm"] == [0, 300 + i]
        assert proof["slabs"] == ["sl"]
        assert proof["anchors"] == ["fixed0", "fixed1", "fixed2"]
        assert proof["contact"] == {
            "code": "weak_contact",
            "coverage": pytest.approx((200 - i) / 500),
            "ids": [],
            "accepted": False,
            "full": False,
        }
    assert propose(maps, rows, sh, lo, hi, z, h, ids[:1]) == result[:1]
    for index, r in enumerate(result):
        rows[r["tag"]] = r
        sh[r["tag"]] = r["shape"]
        assert propose(maps, rows, sh, lo, hi, z, h, ids) == result[index + 1 :]


def test_other_direction_and_different_levels():
    args = plans()
    maps, rows, sh, lo, hi, z, h, ids = args
    for plan in maps.values():
        for item in plan.values():
            item["shape"] = rotate(item["shape"], 90, origin=(0, 0))
    for gid, shape in sh.items():
        sh[gid] = rotate(shape, 90, origin=(0, 0))
        if rows[gid]["z0"] == h:
            rows[gid]["z0"] += 350
        if rows[gid]["z1"] == h:
            rows[gid]["z1"] += 350
    result = propose(maps, rows, sh, lo, hi, z, h + 350, ids)
    assert len(result) == 3
    proof = result[0]["evidence"]
    assert isinstance(proof, dict)
    assert proof["offset_mm"] == [-300, 0]


@pytest.mark.parametrize(
    "problem",
    [
        "two_columns",
        "wrong_shift",
        "diagonal",
        "no_overlap",
        "size",
        "duplicate_lower",
        "duplicate_upper",
        "missing_geometry",
        "other_view",
        "other_height",
        "other_shape",
        "two_anchors",
        "registration",
        "no_height",
        "opening_map",
        "opening_review",
        "intermediate",
        "occupied",
        "slab_above",
        "foreign_head",
        "mixed_map",
        "collinear",
    ],
)
def test_refuse_ambiguous_or_unsafe_row(problem):
    args = plans()
    maps, rows, sh, lo, hi, z, h, ids = args
    a, b = maps[lo], maps[hi]
    if problem == "two_columns":
        del a["p0"]
    elif problem in {"wrong_shift", "diagonal", "no_overlap", "size"}:
        q = sh[ids[0]]
        change = {
            "wrong_shift": translate(q, 0, 40),
            "diagonal": translate(q, -50, 0),
            "no_overlap": translate(q, 0, 500),
            "size": box(400, 300, 910, 800),
        }
        b["q0"]["shape"] = sh[ids[0]] = change[problem]
    elif problem == "duplicate_lower":
        a["extra"] = a["p0"]
    elif problem == "duplicate_upper":
        b["extra"] = b["q0"]
    elif problem == "missing_geometry":
        del sh[ids[0]]
    elif problem == "other_view":
        rows[ids[0]]["view"] = "different"
    elif problem == "other_height":
        rows[ids[0]]["z0"] += 10
    elif problem == "other_shape":
        sh[ids[0]] = translate(sh[ids[0]], 0, 1)
    elif problem == "two_anchors":
        del b["fixed1"]
    elif problem == "registration":
        for key in b:
            if key.startswith("fixed"):
                b[key]["shape"] = translate(b[key]["shape"], 0, 300)
    elif problem == "no_height":
        rows["fixed1"]["z1"] -= 20
    elif problem in {"opening_map", "opening_review"}:
        hole = sh["sl"].difference(box(450, 120, 500, 150))
        if problem == "opening_map":
            a["sl"]["shape"] = hole
        else:
            sh["sl"] = hole
    elif problem in {"intermediate", "occupied"}:
        rows["block"] = {"kind": "floor_slab", "view": "mid", "z0": z + 1, "z1": h - 1}
        sh["block"] = sh["sl"] if problem == "intermediate" else box(460, 20, 470, 100)
    elif problem == "slab_above":
        b["sl"] = a["sl"]
    elif problem == "foreign_head":
        rows["other"] = dict(rows[ids[0]], view="other")
        sh["other"] = sh[ids[0]]
    elif problem == "mixed_map":
        a["p0"]["view"] = hi
    elif problem == "collinear":
        for i in range(3):
            key = f"fixed{i}"
            p = box(1500 * i, 2000, 1500 * i + 500, 2500)
            a[key]["shape"] = b[key]["shape"] = sh[key] = p
    assert propose(*args) == []


def test_reject_gap_without_vertical_interval():
    maps, rows, sh, lo, hi, z, h, ids = plans()
    for end in [z, z - 1, float("nan"), float("inf")]:
        assert propose(maps, rows, sh, lo, hi, z, end, ids) == []
    assert propose(maps, rows, sh, lo, hi, z, h, []) == []
