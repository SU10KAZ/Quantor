"""Синтетические маски, примыкания и отказ от недоказанных частей балок."""

from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import patch
from uuid import UUID

import kr_beam_review as review
import pytest
from app.contracts.cad_monolith import (
    MonolithElementFile,
    MonolithPagesFile,
    MonolithPlanPlate,
    MonolithPlanView,
)
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from app.services.cad_sheet_axes import Seat, SheetView
from app.services.model_ifc import ModelBuilding, ModelSolid, ModelStorey, model_ifc
from kr_ifc_audit_contacts import Prism
from shapely import Polygon, box

RAW = box(0, 0, 3000, 400)
PLATE = box(-100, -100, 3300, 900)


def element(key="beam", shape=RAW, kind="beam", **changes):
    data = (
        {
            "section_source": "own_label",
            "label": "400×600",
            "label_pt": [10, 10, 20, 30],
            "b_mm": 400,
            "h_mm": 600,
            "slab_t_mm": [200],
            "length_mm": 3000,
            "volume_below_slab_m3": 0.48,
        }
        if kind == "beam"
        else {}
    )
    return MonolithElementFile(
        id=key,
        element_class=kind,
        polygons_pt=[
            [
                [[x, -y] for x, y in ring.coords]
                for ring in [shape.exterior, *shape.interiors]
            ]
        ],
        details=data | changes,
    )


def run(*elements, host=PLATE, plate=None, others=()):
    plan = MonolithPlanView(
        tops_mm=[3000],
        plates={"s": plate or MonolithPlanPlate(mm=200, source="label")},
    )
    view = SheetView("v", plan, list(elements), {}, 1, {}, (), 0)
    placement = {"v": view}, {"v": (Seat(0, (0, 0)), "volume", None)}
    prisms = [Prism(0, "volume", True, 2800, 3000, host, True), *others]
    records: list[review.Record] = [
        {"view": "v", "tag": "v:s:1", "gid": f"g{p.index}"} for p in prisms
    ]
    base = ModelSolid("v:s:1", "floor_slab", list(host.exterior.coords), 2800, 3000)
    with patch.object(review, "_position", return_value=placement):
        return review.beams(
            CadSheetBuildingRead.model_construct(),
            MonolithPagesFile.model_construct(),
            prisms,
            [base],
            records,
        )


def test_edge_of_hole_and_column_trim_only_once():
    hole = box(-50, -10, 1, 500)
    host = PLATE.difference(hole)
    col = Prism(1, "volume", False, 0, 2800, box(2999, -100, 3300, 500), True)
    below = Prism(2, "volume", False, 0, 2400, RAW, True)
    accepted, rows = run(
        element(), element("opening", hole, "slab_hole"), host=host, others=(col, below)
    )
    ((parent, item, shape, row),) = accepted
    assert rows == [row]
    assert row["decision"] == "preview" and row["reason"] == "host_body_trim"
    assert row["plate"] == "g0" and row["contacts"] == ["g1", "g2"]
    assert row["trimmed_mm2"] == 800
    assert row["source_m3"] == row["raw_m3"] == 0.48
    assert row["shape_m3"] == 0.47968
    assert parent == 0 and item.report_shape_volume and item.props["Приёмка"] is False
    assert (item.z_bottom, item.z_top) == (2400, 2800)
    assert shape.equals(box(1, 0, 2999, 400))
    assert shape.equals(Polygon(item.shell, item.holes))
    assert host.covers(shape) and RAW.covers(shape) and col.polygon.touches(shape)


def test_original_hole_and_touch_preserved():
    mask = RAW.difference(box(100, 100, 110, 110))
    contact = Prism(1, "volume", False, 0, 2800, box(-20, 0, 0, 50), True)
    accepted, rows = run(element(shape=mask), others=(contact,))
    assert rows[0]["reason"] == "exact" and rows[0]["trimmed_mm2"] == 0
    assert rows[0]["contacts"] == ["g1"]
    assert accepted[0][2].equals(mask) and len(accepted[0][1].holes) == 1


def test_ifc_reports_actual_volume_under_plate():
    accepted, rows = run(element(), host=box(1, -100, 3300, 900))
    item = accepted[0][1]
    storey = ModelStorey("s", "Этаж", 3000, [item])
    out = BytesIO()
    report = model_ifc(
        [ModelBuilding("b", "Корпус", [storey])],
        out,
        project_id=UUID(int=1),
        project_name="Проверка",
        moment=datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert not report.skipped and b"IFCBEAM(" in out.getvalue()
    assert rows[0]["shape_m3"] == 0.47984
    assert b",0.479840000000,$)" in out.getvalue()


def test_rounding_must_not_cross_sloping_host_edge():
    host = Polygon([(0, -1), (1, 3000), (3200, 3000), (3200, -1)])
    accepted, rows = run(element(), host=host)
    assert not accepted and rows[0]["decision"] == "host_incomplete"


def test_total_loss_is_bounded_across_both_cuts():
    col = Prism(1, "volume", False, 0, 2800, box(10, 399, 1010, 500), True)
    accepted, rows = run(element(), host=box(1, -100, 3300, 900), others=(col,))
    assert not accepted and rows[0]["decision"] == "profile_loss"
    assert rows[0]["trimmed_mm2"] == 1400


@pytest.mark.parametrize(
    "cut,reason",
    [
        (box(100, 100, 101, 101), "changed_holes"),
        (box(100, -1, 101, 401), "split_profile"),
        (box(100, -1, 101, 50), "profile_loss"),
        (box(-10, 0, 2, 400), "profile_loss"),
        (box(-10, 0, 3001, 1), "host_incomplete"),
    ],
)
def test_small_area_alone_is_not_proof(cut, reason):
    accepted, rows = run(element(), host=PLATE.difference(cut))
    assert not accepted and rows[0]["decision"] == reason


@pytest.mark.parametrize(
    "other,reason",
    [
        (Prism(1, "volume", True, 2800, 3000, PLATE, True), "no_unique_host"),
        (Prism(1, "volume", True, 2700, 3000, RAW, True), "no_unique_host"),
        (Prism(1, "volume", False, 0, 2800, box(-10, 0, 100, 400), True), "body_clash"),
        (Prism(1, "volume", False, 0, 2500, box(-10, 0, 1, 400), True), "body_clash"),
        (Prism(1, "volume", False, 0, 2800, box(-10, 0, 1, 400), False), "body_clash"),
        (Prism(1, "volume", True, 2400, 2800, box(-10, 0, 1, 400), True), "body_clash"),
    ],
)
def test_ambiguous_or_real_intersection(other, reason):
    accepted, rows = run(element(), others=(other,))
    assert not accepted and rows[0]["decision"] == reason


@pytest.mark.parametrize(
    "data",
    [
        {"label": "  "},
        {"label_pt": [1, float("inf")]},
        {"section_source": "neighbor"},
        {"length_mm": 3000.0},
        {"slab_t_mm": [200, 300]},
        {"reason": "composite_section"},
        {"volume_below_slab_m3": float("nan")},
        {"volume_below_slab_m3": 0.49},
    ],
)
def test_uncertain_section_keeps_refusal(data):
    accepted, rows = run(element(**data))
    assert not accepted and len(rows) == 1 and rows[0]["decision"] != "preview"


def test_original_and_final_volume_must_both_match():
    host = box(1, -100, 3300, 900)
    # Удаление полосы не должно исправить исходное расхождение или создать новое.
    for volume in (0.4794, 0.4804):
        accepted, rows = run(element(volume_below_slab_m3=volume), host=host)
        assert not accepted and rows[0]["decision"] == "volume_mismatch"


@pytest.mark.parametrize(
    "changes",
    [
        {"source": "same_fill"},
        {"top_mm": 3100},
        {"confirmed": False},
        {"candidate_mm": 300},
        {"zones": [1]},
        {"unresolved": [1]},
    ],
)
def test_unconfirmed_thickness(changes):
    plate = MonolithPlanPlate(mm=200, source="label").model_copy(update=changes)
    accepted, rows = run(element(), plate=plate)
    assert not accepted and rows[0]["decision"] in ("unconfirmed_plate", "missing_zone")


@pytest.mark.parametrize("kind", ["zone", "unresolved_zone", "capital", "slab"])
def test_conflicting_mask_even_if_body_not_exported(kind):
    accepted, rows = run(element(), element("z1", box(100, 0, 120, 50), kind))
    assert not accepted and rows[0]["conflict"] == "z1"
    accepted, rows = run(element(), element("z1", box(100, 400, 120, 500), kind))
    assert len(accepted) == 1 and rows[0]["decision"] == "preview"


def test_beam_overlap_is_symmetric_and_contact_is_allowed():
    for y in (399, 400):
        pair = (element(), element("second", box(0, y, 3000, y + 400)))
        for order in (pair, pair[::-1]):
            accepted, rows = run(*order)
            assert len(rows) == 2 and len(accepted) == (2 if y == 400 else 0)
            assert {r["decision"] for r in rows} == {
                "preview" if y == 400 else "beam_overlap"
            }


def test_equivalent_length_is_not_measured_area():
    # После вырезания опоры длина в маске приведена по доле площади.
    # Итоговая проверка обязана использовать полигон и источник объёма.
    accepted, rows = run(element(length_mm=2985))
    assert accepted and rows[0]["shape_m3"] == 0.48


@pytest.mark.parametrize(
    ("label", "code"),
    [
        ("200...600х600(h)", "variable"),
        ("300х600", "conflict"),
        ("400x600 / 500x600", "multiple_labels"),
    ],
)
def test_constant_extrusion_requires_matching_label(label, code):
    accepted, rows = run(element(label=label))
    assert not accepted
    assert rows[0]["decision"] == "section_" + code
    assert rows[0]["section_check"]["ok"] is False
