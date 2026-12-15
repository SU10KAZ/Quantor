"""Запуск в окружении CAD с закреплённым cad_monolith в PYTHONPATH."""

from dataclasses import replace

import numpy as np
import pymupdf
from cad_monolith.plan_evidence import Line
from monolith_levels import axis_centers, confirmed_interval, section_candidate, section_levels
from monolith_openings import trace
from monolith_zones import component


def test_zone_labels_must_be_separated_by_closed_boundary() -> None:
    gray = np.full((60, 60), 233, dtype=np.uint8)
    gray[10:30, 10:30] = 0
    gray[11:29, 11:29] = 233
    seeds = [(15, 15), (15, 20), (40, 35), (40, 40)]
    assert component(gray, seeds).sum() == 18 * 18
    gray[10, 20] = 233
    with np.testing.assert_raises_regex(ValueError, "ambiguous_zone"):
        component(gray, seeds)


def test_tile_edge_requires_stroke_fill_and_void_on_correct_side() -> None:
    gray = np.full((200, 200), 255, dtype=np.uint8)
    gray[:, :42] = 230
    gray[:, 42:46] = 0
    ring = [(10, 5), (40, 5), (40, 45), (10, 45), (10, 5)]
    (edge,) = trace(gray, (0, 0), 4, ring, 1)
    assert edge["position_pt"] == 11 and edge["edge"] == 3 and edge["support"] == 20
    assert trace(gray, (0, 0), 4, ring[::-1], 1)[0]["position_pt"] == 11
    gray[:, :42] = 255
    assert not trace(gray, (0, 0), 4, ring, 1)
    gray[:, :42] = 230
    gray[:100, 42:46] = 255
    assert not trace(gray, (0, 0), 4, ring, 1)


def test_rotated_circles_include_details_and_require_all_occurrences() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=200, height=300)
        for x, y in [(30, 60), (140, 180)]:
            page.draw_circle((x, y), 12)
            page.insert_text((x - 6, y + 3), "1/2", fontsize=9)
        page.set_rotation(90)
        marks = axis_centers(page, {"1/2"})
        assert [(round(x), round(y)) for x, y, _ in marks["1/2"]] == [(120, 140), (240, 30)]
        page.insert_text((40, 260), "1/2", fontsize=9)
        assert "1/2" not in axis_centers(page, {"1/2"})


def test_missing_top_requires_separate_sections_and_the_right_building() -> None:
    marks = frozenset({"А/3", "Б/3", "В/3"})
    plan = (0.0, 0.0, 300.0, 150.0)
    labels = [
        Line("+8.200", (10, 160, 50, 170)),
        Line("+8.000", (10, 190, 50, 200)),
    ]
    assert section_candidate("3", marks, 4, 200, plan, labels * 2) is None
    labels += [
        Line("+8.200", (120, 160, 160, 170)),
        Line("+8.000", (120, 190, 160, 200)),
    ]
    c = section_candidate("3", marks, 4, 200, plan, labels)
    assert c and c.top == 8200
    assert section_candidate("3", marks, 4, 220, plan, labels) is None
    section = [
        Line("Разрез 5-5", (100, 0, 200, 10)),
        Line("Корпус 3", (115, 15, 185, 25)),
        Line("А/3", (10, 250, 30, 260)),
        Line("Б/3", (140, 250, 160, 260)),
        Line("В/3", (270, 250, 290, 260)),
    ]
    for z, y in (("+11.800", 50), ("+8.200", 100), ("+4.700", 150)):
        section.extend([Line(z, (45, y, 85, y + 10)), Line(z, (215, y, 255, y + 10))])
    levels = section_levels(section, "3", marks)
    anchors = {3: [4700], 5: [11800]}
    assert confirmed_interval(c, levels, anchors) == (3, 5)
    assert not section_levels(section, "2", marks)
    assert not section_levels(section, "3", marks - {"Б/3"})
    assert not confirmed_interval(c, section_levels(section[:-1], "3", marks), anchors)
    assert not confirmed_interval(c, levels, {3: [4700, 4700], 5: [11800]})
    assert not confirmed_interval(c, levels, {2: [4700], 5: [11800]})
    assert not confirmed_interval(replace(c, top=8300), levels, anchors)


def test_unpaired_labels_only_in_a_consistent_column() -> None:
    lines = [
        Line("Разрез 1-1", (100, 0, 200, 10)),
        Line("Корпус 1", (115, 15, 185, 25)),
        Line("А/1", (10, 250, 30, 260)),
        Line("Б/1", (140, 250, 160, 260)),
        Line("В/1", (270, 250, 290, 260)),
        Line("+7.200", (45, 50, 85, 60)),
        Line("+7.200", (215, 50, 255, 60)),
        Line("+3.600", (45, 150, 85, 160)),
        Line("+3.600", (215, 150, 255, 160)),
        Line("+5.400", (45, 100, 85, 110)),
        Line("+5.100", (100, 110, 140, 120)),
        Line("+1.800", (45, 130, 85, 140)),
    ]
    singles: dict[int, tuple[float, float, float, float]] = {}
    pairs = section_levels(lines, "1", frozenset({"А/1", "Б/1", "В/1"}), singles)
    assert set(pairs) == {3600, 7200}
    assert singles == {5400: (45, 100, 85, 110)}
