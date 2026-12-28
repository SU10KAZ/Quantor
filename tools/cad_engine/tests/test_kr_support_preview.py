from copy import deepcopy
from dataclasses import replace

import pytest
from app.services.model_ifc import ModelSolid
from kr_ifc_audit_contacts import Prism
from kr_support_preview import preview
from shapely import box


def sample():
    p = box(0, 0, 500, 500)
    rows = []
    solids = []
    prisms = []
    profiles = []
    for i, (g, kind, lo, hi) in enumerate(
        [
            ("b", "floor_slab", -200, 0),
            ("v", "monolith_wall", 0, 2700),
            ("t", "floor_slab", 3000, 3200),
        ]
    ):
        rows.append(
            {
                "gid": g,
                "kind": kind,
                "z0": lo,
                "z1": hi,
                "volume": p.area * (hi - lo) / 1e9,
            }
        )
        prisms.append(Prism(i, "volume", kind.endswith("slab"), lo, hi, p, True))
        profiles.append(p)
        solids.append(
            ModelSolid(g, kind, list(p.exterior.coords)[:-1], lo, hi, [], props={})
        )
    return rows, solids, prisms, profiles


def test_preview_is_explicit_and_conserves_identity():
    rows, solids, prisms, profiles = sample()
    original = deepcopy(rows)
    proof = preview(rows, solids, prisms, profiles, {"v": 3000})
    assert proof["v"]["from_mm"] == 2700 and not proof["v"]["accepted"]
    assert prisms[1].top == solids[1].z_top == rows[1]["z1"] == 3000
    assert rows[1]["volume"] == 0.75 and rows[1]["gid"] == "v" and rows[1]["trial"]
    assert rows[::2] == original[::2] and not solids[1].props["Приёмка"]


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"v": 3300},
        {"v": 2700},
        {"v": 3000, "b": 1000},
        {"v": bool(1)},
        {"v": 3000, "unknown": 123},
    ],
)
def test_bad_proposal_leaves_all_rows_untouched(bad):
    values = sample()
    before = deepcopy(values)
    with pytest.raises(ValueError):
        preview(*values, bad)
    assert before == values


def test_beam_above_vertical_blocks_extension():
    rows, solids, prisms, profiles = sample()
    rows.append(
        {"gid": "beam", "kind": "beam", "z0": 2900, "z1": 3000, "volume": 0.025}
    )
    solids.append(replace(solids[1], kind="beam", z_bottom=2900, z_top=3000))
    profiles.append(profiles[0])
    with pytest.raises(ValueError, match="blocked"):
        preview(rows, solids, prisms, profiles, {"v": 3000})
