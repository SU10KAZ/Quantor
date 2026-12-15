"""Запуск в окружении CAD с закреплённым cad_monolith в PYTHONPATH."""

from dataclasses import replace

from cad_monolith.plan_evidence import Line
from monolith_levels import confirmed_interval, section_candidate, section_levels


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
