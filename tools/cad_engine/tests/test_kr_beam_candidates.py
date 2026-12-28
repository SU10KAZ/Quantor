"""Повторная проверка балок на синтетических масках."""

from dataclasses import replace

import pytest
from app.contracts.cad_monolith import (
    MonolithElementFile,
    MonolithPlanPlate,
    MonolithPlanView,
)
from app.services.cad_sheet_axes import Seat, SheetView
from kr_beam_candidates import _under_plate, candidates, conflicts
from kr_beam_review import Record
from kr_ifc_audit_contacts import Prism
from shapely import Polygon, STRtree, box

BEAM = box(-10.25, 0, 3000, 400)
PLATE = box(0, -20, 3200, 500)


def element(key: str, kind: str, shape: Polygon) -> MonolithElementFile:
    return MonolithElementFile(
        id=key,
        element_class=kind,
        polygons_pt=[[[[x, -y] for x, y in shape.exterior.coords]]],
    )


def run(
    *, levels: tuple[int, ...] = (3000,), obstructed: bool = False, **changes: object
):
    e = element("b", "beam", BEAM)
    e.details = {
        "section_source": "own_label",
        "label": "400х600",
        "label_pt": [100, 120],
        "b_mm": 400,
        "h_mm": 600,
        "slab_t_mm": [200],
        "length_mm": 3010,
        "volume_below_slab_m3": 0.48,
        **changes,
    }
    slab = element("s", "slab", PLATE)
    plan = MonolithPlanView(
        tops_mm=list(levels), plates={"s": MonolithPlanPlate(mm=200, source="label")}
    )
    view = SheetView("v", plan, [e, slab], {}, 1, {}, (), 0)
    prisms = [Prism(0, "g", True, 2800, 3000, PLATE, True)]
    records: list[Record] = [{"gid": "a", "view": "v", "tag": "v:s:1"}]
    if obstructed:
        prisms.append(Prism(1, "g", False, 1000, 2500, box(2999, 100, 3100, 500), True))
        records.append({"gid": "o", "view": "v", "tag": "v:o:1"})
    return candidates(
        view,
        Seat(0, (0, 0)),
        {"b"},
        prisms,
        records,
        STRtree([p.polygon for p in prisms]),
    )


def test_exact_mask_clip_precedes_volume_check():
    (p,), refused = run()
    assert not refused
    assert (p.z0, p.z1) == (2400, 2800)
    assert p.shape.equals(box(0, 0, 3000, 400))
    assert p.evidence["plate_clip_mm2"] == 4100
    assert p.evidence["shape_m3"] == p.evidence["source_m3"] == 0.48


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"label": "400х700"}, "section_conflict"),
        ({"label": "300...400х600"}, "section_variable"),
        ({"volume_below_slab_m3": 0.5}, "volume_mismatch"),
        ({"section_source": "schedule"}, "no_own_label"),
        ({"slab_t_mm": [200, 250]}, "variable_slab"),
    ],
)
def test_missing_or_conflicting_section(changes, reason):
    assert run(**changes) == ([], {"b": reason})


def test_repeated_levels_and_partial_height_clash_are_not_resolved_by_clipping():
    assert run(levels=(3000, 6000)) == ([], {"b": "ambiguous_level"})
    assert run(obstructed=True) == ([], {"b": "body_clash"})


def test_plate_loss_cut_and_new_hole_are_rejected():
    with pytest.raises(ValueError, match="plate_mask_loss"):
        _under_plate(BEAM, [box(100, 0, 3100, 500)])
    with pytest.raises(ValueError, match="plate_mask_loss"):
        _under_plate(BEAM, [box(0, 0, 1000, 500), box(1010, 0, 3100, 500)])
    with pytest.raises(ValueError, match="plate_mask_loss"):
        _under_plate(
            BEAM, [Polygon(PLATE.exterior, [box(100, 100, 120, 120).exterior])]
        )


def test_candidate_overlap_rejects_both_and_allows_touch():
    (p,), _ = run()
    assert conflicts(
        [
            p,
            replace(p, view="other"),
            replace(p, z0=2800, z1=3200),
            replace(p, shape=box(3000, 0, 3200, 400)),
        ]
    ) == {0, 1}


def test_micron_rounding_stays_inside_diagonal_cut():
    from kr_beam_candidates import _fit

    # Пересечение наклонной грани с вертикальным краем даёт доли микрона.
    host = Prism(0, "g", True, 2800, 3000, box(-1, -1, 3100, 450), True)
    proof: dict[str, object] = {}
    raw = Polygon([(0, 0), (3000, 0), (3000, 400), (0, 400.0006)])
    shape, _ = _fit(raw, host, [host], 2400, 0.48, proof)
    assert proof["inset_mm"] == 0.001
    assert raw.covers(shape) and host.polygon.covers(shape)
    assert shape.area >= raw.area * 0.999
    assert proof["trimmed_mm2"] == raw.area - shape.area
