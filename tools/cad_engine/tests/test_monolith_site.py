"""Контуры на границе сетки и разделение зон площадки без двойной плиты."""

from unittest.mock import patch

import pymupdf
from cad_monolith.plan_evidence import Line
from monolith_site import (
    Frame,
    Patch,
    _adjacent,
    _column_grid,
    _column_trace,
    _podium_columns,
    _podium_remainder,
    _site_partition,
    _span,
    _unconfirmed_heights,
    build,
    geometry,
    partition,
    parts,
    supports,
)
from monolith_site_contacts import (
    align_edge,
    basement_depth,
    foundation_depth,
    paired_detail,
    perimeter,
    section_marks,
    technical_ceiling,
    technical_islands,
)
from shapely import union_all
from shapely.affinity import translate
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry


def test_long_frame_requires_sheet_number_local_section_and_consistent_notes() -> None:
    slab = box(0, -10, 10, 0)
    cap = box(3, -9, 6, -2.5)
    title = "плиты покрытия подземной части"
    plan = [
        Line("План " + title, (5, 2, 95, 10)),
        Line("Сечения показаны на листе 08", (5, 94, 95, 99)),
        Line("по 2.4", (15, 60, 25, 65)),
        Line("по 2.4", (65, 60, 75, 65)),
    ]
    cuts = [
        Line("Сечение 2.4–2.4", (10, 2, 70, 10)),
        Line("-0.200", (20, 20, 40, 25)),
        Line("-0.450", (20, 30, 40, 35)),
        Line("-0.700", (20, 40, 40, 45)),
        Line("08", (85, 90, 95, 95)),
    ]
    quote = "Плита в уровне пола +1-го этажа с утолщениями (капителями) толщиной 500мм -250мм"
    notes = [{"page": 3, "quote": quote}]
    data = {
        "frames": {"1.1": vars(Frame((100, 100), (0, 0), 100, [0, 0, 1, 1], 0))},
        "text": {"sections": {"-200": [4]}, "titles": {"2": ["сечения " + title]}, "notes": notes},
    }

    def trial() -> list[Patch]:
        with pymupdf.open() as pdf, patch("monolith_site._lines_of", side_effect=[plan, cuts]):
            pdf.new_page(width=100, height=100)
            pdf.new_page(width=100, height=100)
            return _site_partition(
                pdf,
                data,
                {"slab_view": "1.1", "top_mm": -200},
                slab,
                [Patch(slab, -200, 250, "fill")],
                [(500, cap)],
                {"notes": [], "pages": []},
            )

    result = trial()
    assert result[0].source == "frame" and result[0].shape.equals(cap)
    assert sum(z.shape.area for z in result) == slab.area
    stamp = cuts.pop()
    assert len(trial()) == 1
    cuts.append(stamp)
    cuts[3] = Line("-0.750", cuts[3].bounds)
    assert len(trial()) == 1
    cuts[3] = Line("-0.700", cuts[3].bounds)
    notes.append({"page": 5, "quote": quote.replace("500мм", "550мм")})
    assert len(trial()) == 1


def test_frame_requires_a_unique_pair_straddling_it_on_this_plan() -> None:
    rect = (0, 0, 100, 100)
    frame = (20, 20, 50, 90)
    left = Line("по 2.4", (5, 65, 15, 70))
    right = Line("по 2.4", (55, 65, 65, 70))
    assert paired_detail([left, right], rect, frame) == "2.4"
    assert paired_detail([left, right], (0, 0, 60, 100), frame) is None
    assert paired_detail([left, Line("по 2.5", right.bounds)], rect, frame) is None
    assert paired_detail([left, right, Line("по 2.4", (66, 65, 72, 70))], rect, frame) is None


def test_sections_do_not_mix_neighboring_marks_or_duplicate_titles() -> None:
    title = Line("Сечение т3- т3", (10, 0, 50, 10))
    lines = [
        title,
        Line("Сечение т4- т4", (110, 0, 150, 10)),
        Line("+3.100", (20, 40, 40, 50)),
        Line("+2.900", (20, 60, 40, 70)),
        Line("+2.750", (70, 60, 90, 70)),
        Line("+2.600", (120, 60, 140, 70)),
    ]
    assert section_marks(lines) == {"т3": {3100, 2900}, "т4": {2600}}
    assert "т3" not in section_marks([*lines, title])


def test_technical_column_uses_local_top_only_with_section_and_unambiguous_fill() -> None:
    column = box(1, 0, 2, 1)
    slab = box(0, 0, 4, 4).difference(box(3, 2, 3.5, 3))
    rest = Patch(column, 3200, 200, "remainder_assumed")
    fill = Patch(slab.difference(column), 3100, 200, "fill")
    zones = [fill, rest]
    cuts = {"т3": {3100, 2900}}
    technical_islands(zones, [column], {"т3": {3100, 2800}}, {})
    technical_islands(zones, [translate(column, 0.3)], cuts, {})
    assert rest.top == 3200 and rest.shape.equals(column)
    part = box(2, 0, 3, 1)
    split = [
        Patch(fill.shape.difference(part), 3100, 200, "fill"),
        Patch(part, 3200, 200, "fill"),
        rest,
    ]
    technical_islands(split, [column], cuts, {})
    assert rest.shape.equals(column)
    technical_islands(zones, [column], cuts, {"notes": []})
    assert [(z.top, z.source) for z in zones] == [(3100, "fill"), (3100, "remainder_assumed")]
    assert union_all([z.shape for z in zones]).equals(slab)
    assert sum(z.shape.area for z in zones) == slab.area


def test_local_height_schedule_is_not_a_slab_or_level_number() -> None:
    quote = "Плиты на отм. +5.350 с утолщениями (капителями) толщиной 450 и 750мм; -300,350мм"
    assert _unconfirmed_heights([350, 450, 700, 750], quote) == [350, 700]
    assert _unconfirmed_heights([500, 750], "капителями толщиной 500 мм | -300мм") == [750]


def test_podium_remainder_preserves_holes_and_excludes_shared_tower_projection() -> None:
    seed = box(0, 0, 2, 5)
    slab = box(0, 0, 7, 5).difference(box(3, 1, 4, 2))
    zones = partition(slab, [Patch(seed, 5000, 200, "fill")], [], 5000)
    other = box(5, 0, 9, 5)
    assert not _podium_remainder(zones, 5000, 200, other, seed)
    assert _podium_remainder(zones, 5000, 200, box(0, 0, 6, 5), other)
    assert zones[-1].source == "remainder_assumed"
    assert zones[-1].shape.area == 14
    assert union_all([z.shape for z in zones]).equals(slab)
    assert sum(z.shape.area for z in zones) == slab.area


def test_outer_wall_alignment_requires_agreement_and_preserves_openings() -> None:
    outline = box(0, 0, 80, 60)
    wall = outline.difference(box(0.3, 0.3, 79.7, 59.7))
    notes = {"notes": [{"quote": "Наружная стена – толщина 300мм."}]}
    assert perimeter([[wall], [translate(wall, 0.06)]], notes) is None
    pair = perimeter([[wall], [translate(wall, 0.01)]], notes)
    assert pair is not None
    hole = box(4, 4, 7, 9)
    slab = box(0.06, 0, 80, 60).difference(hole)
    aligned = align_edge(slab, pair, 70)
    assert aligned.covers(outline.difference(hole)) and aligned.intersection(hole).area == 0
    ramp = slab.difference(box(0, 20, 3, 25))
    assert align_edge(ramp, pair, 70).equals(ramp)


def test_foundation_minimum_requires_corresponding_section_and_bottom_schedule() -> None:
    notes = [
        {"page": 1, "quote": q}
        for q in (
            "Толщина фундаментной плиты – 500 и 800мм",
            "Отметка верха фундаментных плит -7,000",
            "- -7,500 (абс. 20,000) для плиты толщиной 500мм",
            "- -7,800 (абс. 19,700) для плиты толщиной 800мм",
        )
    ]
    text = {"notes": notes, "sections": {"-7000": [2], "-7500": [2]}}
    probe: dict[str, list] = {"pages": [], "notes": []}
    assert foundation_depth(text, -7000, {500, 800}, probe) == 500
    assert foundation_depth(text, -7000, {500}, probe) is None
    assert (
        foundation_depth(
            {**text, "sections": {"-7000": [2], "-7500": [3]}}, -7000, {500, 800}, probe
        )
        is None
    )
    notes[-1]["quote"] = "- -7,850 (абс. 19,700) для плиты толщиной 800мм"
    assert foundation_depth(text, -7000, {500, 800}, probe) is None


def test_basement_schedule_excludes_caps_and_other_storeys() -> None:
    title = "план плиты перекрытия над -3-м этажом"
    text = {
        "sections": {"-7000": [2]},
        "notes": [
            {
                "page": 1,
                "quote": "- Толщина плиты перекрытия над -3м этажом "
                "с капителями толщиной 500мм -250 и 300мм",
            }
        ],
    }
    zones = [Patch(box(0, 0, 2, 2), -7000, d, "fill") for d in (250, 300)]
    probe: dict[str, list[int]] = {"pages": []}
    assert basement_depth(title, text, -7000, zones, probe) == 250
    assert basement_depth(title, text, -7000, zones[:1], probe) is None
    assert basement_depth(title.replace("-3", "-1"), text, -7000, zones, probe) is None


def test_technical_ceiling_requires_same_grid_and_accounts_for_local_depth() -> None:
    g = box(0, 0, 1, 1)
    row = {
        "slab_view": "1.1",
        "vertical_view": "1.1",
        "zone": "podium",
        "grid": "2",
        "top_mm": 3000,
        "thickness_mm": 200,
        "vertical_top_mm": None,
    }
    main = {
        "slab_view": "2.1",
        "vertical_view": "3.1",
        "zone": "podium",
        "top_mm": 4100,
        "thickness_mm": None,
    }
    text = {
        "titles": {"1": ["план на отм. +3.000 - корпус 2"]},
        "sections": {"4100": [5]},
        "notes": [
            {"page": 4, "grid": "2", "quote": q}
            for q in (
                "Плита технического подполья на отм. +3.000 -200мм",
                "Плиты перекрытия с +2го по +5й этаж -220мм",
            )
        ],
    }
    zones = [Patch(box(2, 2, 4, 4), 4100, 220, "fill")]
    assert technical_ceiling(row, main, zones, text, {"pages": []}) == 3880
    assert technical_ceiling({**row, "grid": "1"}, main, zones, text, {"pages": []}) is None
    assert _span(g, row, {}, [main], {"2.1": g}, {}, 3880) == (3000, 3880)
    cap = Patch(box(0, 0, 0.4, 1), 4100, 500, "frame")
    assert _span(g, row, {"2.1": [cap]}, [main], {"2.1": g}, {}, 3880) == (3000, 3600)
    assert _span(g, row, {}, [main], {"2.1": zones[0].shape}, {}, 3880) is None
    assert _span(g, row, {}, [main], {"2.1": zones[0].shape}, {"3.1": [g]}, 3880) == (3000, 4100)


def test_shared_roof_keeps_a_distinct_slab_in_the_same_projection() -> None:
    lower = box(0, 0, 6, 4)
    repeated = box(0, 0, 4, 4)
    upper = box(4, 0, 8, 4)
    rows = [
        {
            "slab_view": key,
            "vertical_view": None,
            "zone": "underground",
            "separate": False,
            "top_mm": z,
            "thickness_mm": None,
        }
        for key, z in [("1.1", -2000), ("2.1", -500)]
    ]
    records = [
        {"page": i, "sheet": {"title": "План", "mode": "revit_raster_tiles", "kind": "slab"}}
        for i in [1, 2]
    ]
    views = {
        k: {"slabs_m": parts(s), "verticals_m": []}
        for k, s in [("1.1", lower), ("2.1", repeated.union(upper))]
    }
    data = {
        "site": {"levels": rows, "views": views},
        "overrides": {},
        "text": {"titles": {"1": ["план"], "2": ["план"]}, "sections": {}},
    }
    scans: list[
        tuple[list[Patch], list[tuple[int, BaseGeometry]], list[int], dict[str, BaseGeometry]]
    ] = [
        ([Patch(lower, -2000, 350, "fill")], [], [], {}),
        ([Patch(repeated, -2000, 350, "fill"), Patch(upper, -500, 250, "fill")], [], [], {}),
    ]
    with pymupdf.open() as pdf, patch("monolith_site._scan", side_effect=scans):
        trial = build(pdf, records, data)
    (first,) = trial["1.1"]["patches"]
    (second,) = trial["2.1"]["patches"]
    assert geometry(first["parts_m"]).equals(lower)
    assert second["top_mm"] == -500 and geometry(second["parts_m"]).equals(upper)
    # Половина общего пятна не имела толщины на первом листе. Второй
    # подтверждает её, но не отменяет другую плиту у края антресоли.
    scans[0] = ([Patch(box(0, 0, 2, 4), -2000, 350, "fill")], [], [], {})
    with pymupdf.open() as pdf, patch("monolith_site._scan", side_effect=scans):
        trial = build(pdf, records, data)
    zones = trial["1.1"]["patches"]
    assert union_all([geometry(p["parts_m"]) for p in zones]).equals(lower)
    solid = union_all([geometry(p["parts_m"]) for p in zones if p["thickness_mm"]])
    assert solid.equals(repeated)
    (second,) = trial["2.1"]["patches"]
    assert geometry(second["parts_m"]).equals(upper)


def test_outside_grid_is_not_enough_to_add_a_column() -> None:
    slab = box(0, 0, 10, 10)
    col = box(1, 1, 1.4, 1.9)
    wall = box(2, 1, 2.2, 4)
    other = box(7, 1, 7.4, 1.9)
    items = supports(
        {"a": col, "b": wall, "c": other, "duplicate": box(1, 6, 2, 7)},
        [box(1, 6, 1.5, 7)],
        {"3.1": [col, wall]},
        slab,
        slab,
        [[400, 900]],
        40,
        [],
    )
    assert [(s["id"], s["kind"]) for s in items] == [
        ("a", "column"),
        ("b", "vertical"),
        ("c", "unresolved"),
    ]
    for below, above, through, expected in [
        (other, slab, [], "unresolved"),
        (other, slab, [col], "column"),
        (slab, other, [col], "unresolved"),
    ]:
        (item,) = supports({"a": col}, [], {"3.1": [col]}, below, above, [[400, 900]], 40, through)
        assert item["kind"] == expected


def test_column_scope_requires_consistent_projection_on_both_levels() -> None:
    g = box(1, 1, 1.4, 1.9)
    tower = box(0, 0, 2, 2)
    outside = translate(tower, 4)
    assert _column_grid(g, {"1": tower}, {"1": tower}) == "1"
    assert _column_grid(g, {"1": outside}, {"1": outside}) == "podium"
    assert _column_grid(g, {"1": tower}, {"1": outside}) is None
    assert _column_grid(g, {"1": tower}, {}) is None
    both = {"1": tower, "2": tower}
    assert _column_grid(g, both, both) is None
    partial = {"1": box(1.2, 0, 2, 2)}
    assert _column_grid(g, partial, partial) is None


def test_podium_trace_requires_one_solid_outline_and_a_shared_scheduled_size() -> None:
    g = box(0, 0, 0.44, 0.94)
    note = {"group": "фасадных", "sizes": [[400, 900]]}
    assert _column_trace(g, [g], [note], 50, 50) == 1
    assert _column_trace(g, [g, g], [note], 50, 50) is None
    assert _column_trace(g, [g], [note, note], 50, 50) is None
    assert _column_trace(g, [g], [], 50, 50) is None
    assert _column_trace(g, [g], [note], 50, 20) is None
    assert _column_trace(g, [translate(g, 0, 0.04)], [note], 50, 50) is None
    assert _column_trace(g, [box(0, 0, 0.94, 0.44)], [note], 50, 50) is None
    hole = g.difference(box(0.1, 0.1, 0.2, 0.2))
    assert _column_trace(g, [hole], [note], 50, 50) is None


def test_podium_turn_uses_cover_trace_without_changing_original_or_weak_contacts() -> None:
    slab = box(0, -10, 10, 0)
    g = box(1, -3, 1.4, -2.1)
    lower = box(0.75, -2.75, 1.65, -2.35)
    row = {
        "zone": "underground",
        "vertical_zone": "podium",
        "slab_view": "1.1",
        "vertical_view": "2.1",
        "top_mm": -200,
    }
    following = [
        {"zone": "podium", "grid": "1", "top_mm": 4200, "slab_view": "3.1", "vertical_view": "3.1"},
        {"zone": "tower", "grid": "1", "top_mm": 9200, "slab_view": "4.1"},
    ]
    frame = Frame((200, 200), (0, 0), 50, [0, 0, 1, 1], 0)
    tower = box(5, -9, 9, -1)
    slabs = {"1.1": slab, "3.1": tower, "4.1": tower}
    note = {"heading_page": 5, "page": 6, "grid": "1", "group": "фасадных", "sizes": [[400, 900]]}
    data = {
        "site": {"views": {k: {"residual_mm": 2} for k in [*slabs, "2.1"]}},
        "frames": {"1.1": vars(frame), "2.1": vars(frame)},
        "text": {
            "titles": {
                "1": ["план покрытия подземной части"],
                "2": ["схема вертикальных элементов +1-го этажа"],
            },
            "sections": {"-200": [7]},
            "column_notes": [note],
        },
    }

    def trial(below: BaseGeometry = slab, above: BaseGeometry = slab) -> dict:
        found = supports({"a": g}, [], {"0.1": [lower]}, below, above, [], 50, [])
        assert found[0]["kind"] == "unresolved"
        probe = {"supports": found, "notes": [], "pages": []}
        with (
            pymupdf.open() as pdf,
            patch("monolith_site._vertical_tiles", return_value=[frame.visual(g)]),
        ):
            pdf.new_page(width=200, height=200)
            _podium_columns(pdf, data, row, following, slabs, probe)
        return probe

    assert trial()["supports"][0]["kind"] == "unresolved"
    note["grid"] = "podium"
    assert trial(above=tower)["supports"][0]["kind"] == "unresolved"
    assert trial(below=tower)["supports"][0]["kind"] == "unresolved"
    result = trial()
    (added,) = result["supports"]
    assert added["kind"] == "column" and added["peer"] == "1.1"
    assert geometry(added["parts_m"]).equals(g)
    assert result["pages"] == [1, 2, 3, 4, 5, 6, 7]


def test_local_height_replaces_only_its_footprint() -> None:
    slab = box(0, 0, 10, 10).difference(box(1, 1, 2, 2))
    inner = box(3, 3, 5, 5)
    shapes = partition(
        slab,
        [Patch(slab, 5000, 300, "fill")],
        [(500, inner), (600, box(0, 0, 2, 2))],
        5000,
    )
    assert [(p.thickness, p.shape.area) for p in shapes] == [(500, 4), (300, 95)]
    assert union_all([p.shape for p in shapes]).equals(slab)
    split = partition(
        slab,
        [Patch(box(0, 0, 4, 10), 5000, 300, "fill"), Patch(box(4, 0, 10, 10), 5050, 350, "fill")],
        [(500, inner)],
        5000,
    )
    assert all(p.source != "frame" for p in split)


def test_raw_rotation_and_visual_labels_share_the_same_origin() -> None:
    f = Frame((500, 300), (200, 400), 50, [0, 0, 1, 1], 90)
    raw = f.project(box(10, 100, 30, 200), raw=True)
    assert raw.equals(f.project(box(300, 10, 400, 30)))
    assert f.visual(raw).equals_exact(box(300, 10, 400, 30), 1e-8, normalize=True)


def test_partial_level_blocks_only_the_occupied_part_of_the_next_plan() -> None:
    g = box(0, 0, 1, 1)
    slab = box(-5, -5, 5, 5)
    other = box(2, 2, 4, 4)
    row = {"slab_view": "1.1", "top_mm": 0, "vertical_top_mm": 3000}
    tech = {
        "zone": "podium",
        "slab_view": "2.1",
        "vertical_view": "2.1",
        "top_mm": 3000,
        "thickness_mm": 250,
    }
    main = {
        "zone": "podium",
        "slab_view": "3.1",
        "vertical_view": "4.1",
        "top_mm": 4000,
        "thickness_mm": 300,
    }
    slabs = {"2.1": other, "3.1": slab}
    original = {"2.1": [], "4.1": [g]}
    rows = [tech, main]
    assert _span(g, row, {}, rows, slabs, original) == (0, 3700)
    peers, barriers = _adjacent(rows, slabs, original, {})
    assert supports({"c": g}, [], peers, slab, slab, [], 40, [], barriers)[0]["peer"] == "4.1"
    original["2.1"].append(g)
    assert _span(g, row, {}, rows, slabs, original) == (0, 3000)
    original["2.1"].clear()
    slabs["2.1"] = box(0, 0, 0.8, 1)
    peers, barriers = _adjacent(rows, slabs, original, {})
    assert (
        supports({"c": g}, [], peers, slab, slab, [], 40, [], barriers)[0]["kind"] == "unresolved"
    )
    assert _span(g, row, {}, rows, slabs, original) == (0, 2750)


def test_sibling_towers_are_checked_without_skipping_a_floor() -> None:
    g = box(0, 0, 1, 1)
    row = {"slab_view": "1.1", "top_mm": 0, "vertical_top_mm": 2800}
    first = {"zone": "tower", "slab_view": "2.1", "top_mm": 3000, "thickness_mm": 200}
    second = {**first, "slab_view": "3.1"}
    slabs = {"2.1": box(2, 2, 3, 3), "3.1": g}
    assert _span(g, row, {}, [first, second], slabs, {}) == (0, 2800)
    assert _span(g, row, {}, [first, {**second, "top_mm": 6000}], slabs, {}) is None
