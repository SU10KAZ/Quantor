from types import SimpleNamespace

import pytest
from ar_dimension_retry import closed_chains
from kr_beam_review import section
from kr_inset import clip_shape, fit, roof_details
from kr_retry import supported
from quantor_cad_runner import _engine_failed
from shapely import box


def test_empty_dxf_is_specific():
    assert (
        _engine_failed("architecture_transfer.EmptyCadGeometry: details")[
            "known_limitation"
        ]
        == "empty_cad_geometry"
    )
    assert "known_limitation" not in _engine_failed("other error")


def test_two_directions_and_independent_totals():
    raw = {"controls": []}

    def add(axis, key, a, b):
        raw["controls"].append(
            {
                "chain_id": key,
                "axis_angle_deg": axis * 90,
                "measured_between": "source_dimension_ticks",
                "association_uses_nominal_scale": False,
                "dimension_tick_parts": [[1], [2]],
                "label_mm": (b - a) * 25,
                "endpoints_pt": [[v, key] if not axis else [key, v] for v in (a, b)],
            }
        )

    for axis in (0, 1):
        add(axis, 1, 0, 50)
        add(axis, 1, 50, 110)
        add(axis, 5, 0, 110)
    assert closed_chains(raw)["candidate_mm_per_pt"] == 25
    raw["controls"][-1]["label_mm"] += 1
    assert closed_chains(raw) is None


def test_clip_open_or_disconnected():
    with pytest.raises(ValueError, match="open_clip"):
        clip_shape([("l", (1, 2), (4, 2))])
    with pytest.raises(ValueError, match="disconnected_clip"):
        clip_shape([("l", (1, 2), (4, 2)), ("l", (4, 3), (1, 2))])


def test_inset_independent_scale():
    names = ["1", "2", "3", "A", "B", "C"]
    primary = [dict(zip(names[i : i + 3], [0, 100, 200], strict=True)) for i in [0, 3]]
    local = [dict(zip(names[i : i + 3], [30, 80, 130], strict=True)) for i in [0, 3]]
    control = [(60, 60, "2000"), (90, 90, "2000")]
    ratio, offset, proof = fit(primary, local, names, control, 20)
    assert ratio == 40 and offset == [-60, -60] and len(proof) == 4
    with pytest.raises(ValueError):
        fit(primary, local, names, control[:1], 20)


def test_under_slab_section():
    data = {
        "b_mm": 400,
        "h_mm": 600,
        "length_mm": 3000,
        "label": "400x600",
        "label_pt": [1, 2],
        "slab_t_mm": [200],
        "section_source": "own_label",
        "volume_below_slab_m3": 0.48,
    }
    assert section(SimpleNamespace(details=data)) == (400, 600, 200, 0.48)
    for conflict in (
        {"reason": "open_end"},
        {"slab_t_mm": [200, 400]},
        {"h_mm": 200},
        {"label_pt": None},
        {"volume_below_slab_m3": float("nan")},
    ):
        with pytest.raises(ValueError):
            section(SimpleNamespace(details=data | conflict))


def test_support_no_overlaps():
    p = box(0, 0, 100, 100)
    items = [
        (SimpleNamespace(z_bottom=lo, z_top=hi), p)
        for lo, hi in ((-200, 0), (3000, 3200))
    ]
    supported(p, 0, 3000, items)
    with pytest.raises(ValueError, match="body_clash"):
        supported(p, 0, 3001, items)
    with pytest.raises(ValueError, match="target_incomplete"):
        supported(p, 0, 3000, items[:1])


def test_single_roof_detail_insufficient():
    import pymupdf

    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x, y, s in [
            (100, 50, "1-1"),
            (80, 140, "+3,000"),
            (130, 70, "+4,200"),
            (105, 100, "1200"),
        ]:
            page.insert_text((x, y), s)
        with pytest.raises(ValueError):
            roof_details(page, 3000)


def test_roof_chain_requires_two_independent_totals():
    from ar_roof_retry import check_rows

    labels = {
        axis: [(35, 198, 2500), (85, 198, 2500), (75, 211, 5000)] for axis in (0, 1)
    }
    groups = {(axis, 198): {10, 60, 110} for axis in (0, 1)}
    for axis in (0, 1):
        groups[axis, 211] = {10, 110}
    window = [0, 0, 250, 250]
    assert check_rows(groups, labels, window)["mm_per_pt"] == 50
    labels[0].append((60, 211, 2700))
    assert check_rows(groups, labels, window)["status"] == "incomplete_dimension_chain"
