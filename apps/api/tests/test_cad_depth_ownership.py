"""Перепроверка марки по маскам, включая публикации без групп и неполные owners."""

import pytest

from app.contracts.cad_monolith import (
    MonolithDepthGroup,
    MonolithElementFile,
    MonolithLineRow,
    MonolithPageFile,
)
from app.services.cad_monolith_estimates import _line_columns, plan_rows
from app.services.cad_monolith_regions import check_plan_masks
from tests.test_cad_fresh_masks import _document, _fresh


def _ring(x: float, y: float, right: float, bottom: float) -> list[list[float]]:
    return [[x, y], [right, y], [right, bottom], [x, bottom], [x, y]]


def _page(rotation: int, grouped: bool) -> MonolithPageFile:
    page = _fresh(1, 3, 1)
    diag = page.diagnostics
    diag.rotation = rotation
    diag.region_candidates[0].bounds_norm = [0, 0, 1, 1]
    if rotation == 90:
        diag.page_size_pt = [120, 140]
    ev = diag.plan_evidence
    assert ev
    if grouped:
        ev.labels_pt.append((80, 80, 100, 90))
        for i, bounds in enumerate(ev.labels_pt):
            mark = {"top_mm": 9000, "bounds_pt": [58 + 20 * i, 68, 82 + 20 * i, 78]}
            ev.depth_groups.append(
                MonolithDepthGroup.model_validate(
                    {
                        "bounds_pt": bounds,
                        "thickness_mm": 200,
                        "owners": ["slab"],
                        "rows": [{**mark, "labels": []}],
                        "nearby": [mark],
                    }
                )
            )
        ev.line_rows = []
    return page


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize(
    ("position", "accepted"),
    [
        ("outside", True),
        ("edge", False),
        ("vertex", False),
        ("inside", False),
        ("hole", True),
        ("hole_edge", False),
    ],
)
def test_stairs_override_missing_owner(
    rotation: int, grouped: bool, position: str, accepted: bool
) -> None:
    page = _page(rotation, grouped)
    center = 90 if grouped else 70
    x, y = (85, 120 - center) if rotation else (center, 85)
    left = {"outside": 1, "edge": 0, "vertex": 0}.get(position, -6)
    part = [_ring(x + left, y if position == "vertex" else y - 6, x + 6, y + 6)]
    if position in ("hole", "hole_edge"):
        part.append(_ring(x if position == "hole_edge" else x - 2, y - 2, x + 2, y + 2))
    page.elements.append(
        MonolithElementFile(
            id="stairs",
            element_class="stairs",
            polygons_pt=[[_ring(12, 12, 15, 15)], part],
            details={"roi": 1},
        )
    )
    assert check_plan_masks(page, None)[0]
    rows, skipped, review = plan_rows(_document(page), {1})
    assert not review
    if accepted:
        assert not skipped
        assert [(r.floor, r.top_mm, r.thickness_mm) for r in rows] == [(3, 9000, 200)]
    else:
        assert not rows
        assert skipped == {"1": "Не подтверждены строки этажей и отметок линейного плана"}


@pytest.mark.parametrize("kind", ["slab_hole", "review", "zone", "unresolved_zone", "vertical"])
def test_line_columns_check_only_depth_competitors(kind: str) -> None:
    page = _page(0, True)
    ev = page.diagnostics.plan_evidence
    assert ev
    page.elements.append(
        MonolithElementFile(id="other", element_class=kind, polygons_pt=[[_ring(90, 80, 95, 90)]])
    )
    assert _line_columns(page, page.elements[0], ev, [9000]) is (kind == "vertical")


@pytest.mark.parametrize("position", ["edge", "hole", "hole_edge"])
def test_slab_requires_strict_interior(position: str) -> None:
    page = _page(0, True)
    ev = page.diagnostics.plan_evidence
    assert ev
    slab = page.elements[0]
    rings = slab.polygons_pt[0]
    if position == "edge":
        rings[0] = _ring(10, 10, 90, 100)
    else:
        rings.append(_ring(90 if position == "hole_edge" else 85, 80, 95, 90))
    assert not _line_columns(page, slab, ev, [9000])


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("shared", [False, True])
def test_old_columns_need_distinct_floor_captions(rotation: int, shared: bool) -> None:
    page = _page(rotation, True)
    ev = page.diagnostics.plan_evidence
    assert ev
    for i, group in enumerate(ev.depth_groups):
        end = 58 if shared else 57 + 20 * i
        group.rows[0].labels = [(3, (end - 8, 68, end, 78))]
    assert check_plan_masks(page, None)[0]
    rows, skipped, _ = plan_rows(_document(page), {1})
    assert bool(skipped) is shared
    assert [r.top_mm for r in rows] == ([] if shared else [9000])


@pytest.mark.parametrize(
    "case", ["different", "same", "missing", "ambiguous", "duplicate", "other", "shared"]
)
def test_floor_disagreement_is_a_note_not_a_height(case: str) -> None:
    page = _page(0, True)
    ev = page.diagnostics.plan_evidence
    assert ev
    ev.conflict = True
    ev.floors = [3, 4]
    ev.thickness_mm = [200, 250]
    for i, group in enumerate(ev.depth_groups):
        x = i * 20
        group.owners = [f"r{i + 1}"]
        group.thickness_mm = ev.thickness_mm[i]
        group.rows[0].labels = [(3, (40 + x, 68, 56 + x, 78))]
        row = MonolithLineRow(
            top_mm=12000 if i == 0 or case == "same" else 12100,
            bounds_pt=(58 + x, 56, 82 + x, 66),
            labels=[(4, (40 + x, 56, 56 + x, 66))],
        )
        if i and case in {"other", "ambiguous"}:
            row.labels.append((5, (40 + x, 56, 56 + x, 66)))
            if case == "other":
                row.labels.pop(0)
        if i and case == "missing":
            row.labels.clear()
        if i and case == "duplicate":
            group.rows.append(row.model_copy())
        if case == "shared":
            row.labels = [(4, (40, 56, 58, 66))]
        group.rows.append(row)
    original = ev.model_dump()
    _, notes = check_plan_masks(page, None)
    if case == "shared":
        assert any("Одна подпись этажа" in note for note in notes)
    alerts = [note for note in notes if "разные отметки" in note]
    if case == "different":
        (alert,) = alerts
        assert "4 этаж" in alert and "200 мм / +12,000" in alert and "250 мм / +12,100" in alert
    else:
        assert not alerts
    assert ev.model_dump() == original
    assert not plan_rows(_document(page), {1})[0]
