"""Проверки третьего цикла на независимых контурах и локальном PDF."""

import hashlib
from pathlib import Path

import pymupdf
import pytest
from app.contracts.cad_monolith import MonolithPlanView
from kr_height_recovery import HeightIndex
from kr_ifc_audit_contacts import Prism
from kr_plate_zones import _contact, _normalized, _profile
from kr_recovery import _policy
from kr_section_pages import SectionBook, parse_page
from shapely import Polygon, box


def test_local_pdf_bound_to_revision(tmp_path: Path):
    path = tmp_path / "test.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_font(fontname="synthetic", fontbuffer=pymupdf.Font("cjk").buffer)
        for i, s in enumerate(["Разрез Б-Б", "+0,000", "+3,000", "+6,000"]):
            page.insert_text(
                (100, 200 - 25 * i),
                s,
                fontname="synthetic",
            )
        pdf.save(path)
    with pytest.raises(ValueError):
        SectionBook.read(path, "x")
    book = SectionBook.read(path, hashlib.sha256(path.read_bytes()).hexdigest())
    assert len(book.pages) == 1
    assert book.candidates({0, 3000, 6000}, set())[0].page == 1
    assert not book.candidates({0, 3000, 6000}, {1})
    assert not book.candidates({0, 3000}, set())


def test_duplicated_text_is_not_independent():
    a = (0.1, 0.2, 0.2, 0.3)
    lines = [("+1.000", a), ("+1.000", a), ("−1,250", a), ("+2.000", a)]
    assert parse_page(1, lines) is None
    s = parse_page(1, [("Разрезы А-А", a), *lines])
    assert len(s.labels[1000]) == 1 and -1250 in s.labels


def test_height_without_answer_or_self():
    def predict(top: int):
        col = Prism(2, "volume", False, 100, top, box(0, 0, 10, 10), True)
        slab = Prism(5, "volume", True, 900, 1100, box(0, 0, 30, 30), True)
        index = HeightIndex([slab, col])
        assert (
            index.assess("volume", 100, col.polygon, target_indices={5})["reason"]
            == "existing_vertical"
        )
        assert index.predict_existing(5)["status"] == "blocked"
        return index.predict_existing(2)["height_mm"]

    assert predict(600) == predict(1200) == 800


def test_missing_storey_and_uncertain_zone_never_create_height():
    low = MonolithPlanView(floors=[5], tops_mm=[100])
    up = MonolithPlanView(floors=[6], tops_mm=[3100])
    proof = {"status": "confirmed", "evidence": {"plate": {"zones": []}}}
    row = {"source_reason": "above_thickness_unknown"}
    assert _policy(row, low, up, [proof]) == "review_height"
    assert (
        _policy({"source_reason": "missing_floor"}, low, up, [proof])
        == "source_not_resolved"
    )
    assert _policy(row, low, up, [None]) == "plate_not_confirmed"
    assert (
        _policy(row, low, up.model_copy(update={"floors": [8]}), [proof])
        == "adjacency_unproved"
    )
    assert (
        _policy(row, low, up.model_copy(update={"note": "title_differs"}), [proof])
        == "view_disputed"
    )


def test_extra_layer_is_only_the_difference_and_preserves_a_hole():
    zone = box(0, 0, 1000, 1000).difference(box(50, 50, 150, 150))
    host = box(0, 0, 1100, 1100).difference(box(50, 50, 150, 150))
    part = _profile(zone, host, 1000, 1200, 0.198)
    assert part.area == 990000 and len(part.interiors) == 1
    for other in (box(-3, 0, 1000, 1000), box(0, 0, 1000, 1000)):
        with pytest.raises(ValueError):
            _profile(other, host, 1000, 1200, 0.2)
    with pytest.raises(ValueError):
        _profile(zone, host, 1000, 1200, 0.5)


def test_new_layer_requires_contact_and_has_no_clashes():
    shape = box(0, 0, 40, 40)
    col = Prism(0, "volume", False, 0, 1000, shape, True)
    base = Prism(1, "volume", True, 1200, 1400, shape, True)
    assert _contact(shape, 1000, 1200, [base, col]) == [0]
    with pytest.raises(ValueError, match="clash"):
        _contact(
            shape, 1000, 1200, [col, Prism(2, "volume", False, 300, 1001, shape, True)]
        )
    with pytest.raises(ValueError, match="no_vertical"):
        _contact(shape, 1000, 1200, [base])


def test_narrow_spike_is_not_a_license_to_replace_a_broken_area():
    spike = Polygon(
        [(0, 0), (100, 0), (100, 50), (125, 50), (100, 50), (100, 100), (0, 100)]
    )
    assert not spike.is_valid
    assert _normalized(spike).equals(box(0, 0, 100, 100))
    with pytest.raises(ValueError, match="invalid_topology"):
        _normalized(Polygon([(0, 0), (100, 100), (0, 100), (100, 0)]))
