"""Автоматическая схема: только фактические строки, оси, кеш и конфликты."""

import hashlib
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest

from app.cad_worker import site_details, site_pairs
from app.cad_worker.site_benchmark import benchmark
from app.contracts.cad_monolith import MonolithPageFile, MonolithPagesFile
from app.services import cad_site_auto as auto
from app.services.cad_site_passport import collect, floors

_SNAPSHOT = "a" * 64


def _plan(n: int, floor: str, levels: list[str], title: str) -> MonolithPageFile:
    axes = {
        "x_pt": {"1": 10, "2": 20, "3": 30},
        "y_pt": {"А": 10, "Б": 20, "В": 30},
        "rotation_deg": 90,
    }
    tag = {"mm": 200, "tops": levels}
    details = {"source": "linework", "snapshot": _SNAPSHOT, "view": f"{n}.1"}
    part = [[[[10, 10], [10, 30], [30, 30], [30, 10], [10, 10]]]]
    elements: list[tuple[str, dict[str, object]]] = [
        ("slab", {"experimental": False, "tags": [{**tag, "lines": [], "zone": None}]}),
        ("depth_label", {**tag, "state": "inside"}),
        ("vertical", {"outside": False}),
    ]
    return MonolithPageFile.model_validate(
        {
            "page": n,
            "status": "ready",
            "sheet": {"kind": "combined", "title": f"План {floor} этажей на отм. {title}"},
            "scale": {"source": "axis_grid", "confirmed": True, "mm_per_pt": 100},
            "diagnostics": {
                "rotation": 0,
                "page_size_pt": [90, 120],
                "region_candidates": [
                    {
                        "roi": 1,
                        "bounds_norm": [0, 0, 1, 1],
                        "axes": axes,
                        "building_axes": {"7": axes},
                        "line_confirmed_marks": ["1", "2", "3", "А", "Б", "В"],
                    }
                ],
            },
            "elements": [
                {
                    "id": kind,
                    "class": kind,
                    "polygons_pt": part,
                    "details": {**details, **extra},
                }
                for kind, extra in elements
            ],
        }
    )


def _doc() -> MonolithPagesFile:
    return MonolithPagesFile(
        generator_version="test",
        pages=[
            _plan(3, "7 и 9", ["+23.000", "+30.000"], "+23,000 и +30,000"),
            _plan(2, "4–6", ["+12.000", "+15.500", "+19.500"], "+12,000, ..., +19,500"),
        ],
    )


def test_roof_and_floor_conflict_blocks_an_otherwise_complete_view() -> None:
    doc = _doc()
    doc.pages[0].diagnostics.line_warning = "roof_floor_conflict"
    draft = auto.build(doc, uuid4(), uuid4(), "b" * 64, snapshot=_SNAPSHOT)
    assert draft.excluded[3] == "Конфликт названий: кровля и этаж"
    assert all("3.1" not in scene.views for scene in draft.scenes.values())


def test_table_is_not_interpolated_and_gaps_are_not_bridged() -> None:
    doc = _doc()
    before = doc.model_dump_json()
    scene = auto.build(doc, uuid4(), uuid4(), "b" * 64, snapshot=_SNAPSHOT).scenes["7"]
    assert not scene.accepted and len(scene.views) == 2
    assert [r.top_mm for r in scene.levels] == [12000, 15500, 19500, 23000, 30000]
    assert [r.vertical_top_mm for r in scene.levels] == [15300, 19300, 22800, None, None]
    assert scene.views["2.1"].slabs_m[0][0][0] == (11.0, -1.0)
    assert doc.model_dump_json() == before


@pytest.mark.parametrize(
    ("floor", "levels", "title"),
    [
        ("5-8", ["+1.000", "+4.000"], "+1.000 … +4.000"),
        ("5 и 6", ["+4.000", "+1.000"], "+4.000 и +1.000"),
        ("5 и 6", ["+1.000", "+4.000"], "+1.000 и +4.500"),
        ("-1", ["-3.000"], "-3.000"),
        ("3, 5 и 6", ["+1.000", "+4.000"], "+1.000 и +4.000"),
    ],
)
def test_ambiguous_schedule_is_held(floor: str, levels: list[str], title: str) -> None:
    page = _plan(4, floor, levels, title)
    doc = MonolithPagesFile(generator_version="test", pages=[page])
    draft = auto.build(doc, uuid4(), uuid4(), "b" * 64, snapshot=_SNAPSHOT)
    assert not draft.scenes and set(draft.excluded) == {4}


def test_cache_invalidates_local_plan_reference_and_text_independently() -> None:
    doc = _doc()
    cache = auto.ProjectionCache()
    rid, jid = uuid4(), uuid4()

    def run() -> auto.Draft:
        return auto.build(doc, rid, jid, "b" * 64, snapshot=_SNAPSHOT, cache=cache)

    first = run()
    first.scenes["7"].views["2.1"].slabs_m.clear()
    assert run().reused == 2
    doc.pages[0].elements[-1].polygons_pt[0][0][1][0] += 1
    assert run().reused == 1
    region = doc.pages[1].diagnostics.region_candidates[0]
    assert region.axes
    for axes in (region.axes, region.building_axes["7"]):
        axes.x_pt = {k: v + 1 for k, v in axes.x_pt.items()}
    updated = run()
    assert updated.reused == 0
    assert updated.scenes["7"].views["3.1"].slabs_m[0][0][0][0] == pytest.approx(10.9)
    conflict = auto.build(
        doc,
        rid,
        jid,
        "b" * 64,
        snapshot=_SNAPSHOT,
        cache=cache,
        blocks=[(3, uuid4(), "image", "> **Stamp:** Наименование листа: Корпус 8. План 7 этажа |")],
    )
    assert set(conflict.excluded) == {3}
    assert conflict.scenes["7"].levels[-1].vertical_top_mm is None


def test_duplicate_excludes_both_schedules() -> None:
    doc = _doc()
    doc.pages.append(_plan(10, "6 и 7", ["+19.500", "+23.000"], "+19.500 и +23.000"))
    draft = auto.build(doc, uuid4(), uuid4(), "b" * 64, snapshot=_SNAPSHOT)
    assert set(draft.excluded) == {2, 3, 10} and not draft.scenes


def test_fragment_review_requires_exact_scope_height_and_unique_peer() -> None:
    doc = MonolithPagesFile(generator_version="test", pages=[])
    for n, (kind, mark) in enumerate(
        [("foundation", "Верх -4,000"), ("vertical", "Низ -4.000"), ("horizontal", "Верх +1.000")],
        1,
    ):
        prefix, value = mark.split()
        title = f"Фрагмент в осях А-Д и 1-4. {prefix} на отм. {value}"
        doc.pages.append(
            MonolithPageFile.model_validate(
                {"page": n, "status": "ok", "sheet": {"kind": kind, "title": title}}
            )
        )
    assert auto.fragment_sets(doc) == [(1, 2, 3)]
    assert not auto.build(doc, uuid4(), uuid4(), "b" * 64).scenes
    doc.pages.append(doc.pages[1].model_copy(update={"page": 4}))
    assert not auto.fragment_sets(doc)
    doc.pages.pop()
    doc.pages[1].sheet.title = "Фрагмент в осях Б-Д и 1-4. Низ на отм. -4.000"
    assert not auto.fragment_sets(doc)


def test_fragment_alignment_uses_only_declared_axes_and_checks_all_three_pairs() -> None:
    doc = MonolithPagesFile(generator_version="test", pages=[])
    listing = "| Лист | Наименование |\n"
    blocks = []
    for n, kind in enumerate(("foundation", "vertical", "horizontal"), 2):
        prefix = "Низ" if kind == "vertical" else "Верх"
        z = "+1,000" if n == 4 else "-4,000"
        title = f"Фрагмент в осях Б-Г и 2-4. {prefix} на отм. {z}"
        listing += f"| {n} | {title} |\n"
        blocks.append((n, uuid4(), "image", _stamp(n)))
        doc.pages.append(
            MonolithPageFile.model_validate(
                {
                    "page": n,
                    "status": "ok",
                    "sheet": {"kind": kind, "title": title},
                    "scale": {
                        "confirmed": True,
                        "mm_per_pt": 20,
                        "source": "axis_grid",
                        "engine_status": "dimension_checks_passed",
                    },
                    "axes": {
                        "x_pt": {"1": n * 5, "2": 100, "3": 200, "4": 300},
                        "y_pt": {"Б": 80 + n, "В": 150 + n, "Г": 240 + n},
                    },
                }
            )
        )
    passport = collect(doc, uuid4(), "b" * 64, [(1, uuid4(), "text", _stamp(1) + listing), *blocks])
    (row,) = site_details.fragment_details(doc, passport)
    assert row["axis_counts"] == [3, 3] and row["accepted"] is False
    for page, offset in zip(doc.pages[1:], [1, -1], strict=True):
        assert page.axes
        page.axes.x_pt["3"] += offset
    (bad,) = site_details.fragment_details(doc, passport)
    assert bad["held"] == "Не согласованы общие оси" and "transforms" not in bad


def test_named_roof_is_not_assigned_an_artificial_floor_number() -> None:
    roof = _plan(3, "кровли", ["+9.000"], "+9.000")
    roof.sheet.title = "Схема кровли на отм. +9,000"
    doc = MonolithPagesFile(generator_version="test", pages=[roof])
    draft = auto.build(doc, uuid4(), uuid4(), "b" * 64, snapshot=_SNAPSHOT)
    details = site_details.line_details(doc, _SNAPSHOT, draft)
    groups = details["grids"]
    assert not draft.scenes and isinstance(groups, dict)
    assert groups["7"][0]["label"] == "Покрытие" and groups["7"][0]["top_mm"] == 9000
    assert not site_details.line_details(doc, "f" * 64, draft)["grids"]


def test_benchmark_counts_misses_and_rejects_modified_masks(tmp_path: Path) -> None:
    raw = json.dumps(
        {
            "pdf": "c" * 64,
            "snapshot": _SNAPSHOT,
            "slabs": None,
            "document": _doc().model_dump(mode="json", by_alias=True),
        }
    ).encode()
    cut = {
        "grid": "7",
        "line_m": [[0, 0], [5, 0]],
        "view_direction": [0, 1],
        "x_pt": [10, 150],
    }
    case = {
        "pdf": "c" * 64,
        "masks": hashlib.sha256(raw).hexdigest(),
        "blocks": [
            [1, str(uuid4()), "table", _stamp(1) + "| Лист | Наименование |\n| 8 | Разрез А-А |"],
            [40, str(uuid4()), "image", _stamp(8)],
        ],
        "cuts": {"40": cut},
        "truth": [["7", "2.1", 12000, 200], ["7", "8.1", 10000, 100]],
    }
    (tmp_path / "case.json").write_text(json.dumps(case))
    (tmp_path / "masks.json").write_bytes(raw)
    result = benchmark(tmp_path, tmp_path / "out")
    assert result["score"] == {"matched": 1, "missed": 1, "extra": 4}
    observed = json.loads((tmp_path / "out" / "raw.json").read_bytes())
    assert observed["scales_mm_per_pt"] == {"2.1.7": 100, "3.1.7": 100}
    passport = json.loads((tmp_path / "out" / "passport.json").read_bytes())
    assert passport["sections"][0]["cut"] == cut
    assert passport["grids"]["7"]["gaps"] == [8]
    assert passport["grids"]["7"]["tops_mm"]["5"] == 15500
    (tmp_path / "masks.json").write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="срез"):
        benchmark(tmp_path, tmp_path / "corrupt")


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("План −2-го этажа", [-2]),
        ("Вертикали с +3-го по +5-й этаж", [3, 4, 5]),
        ("План +3-го и +5-го этажей", [3, 5]),
        ("Вертикали на 7–9 этажах", [7, 8, 9]),
        ("Плита над -2-м этажом", []),
        ("План 4 и 6 и 8 этажей", []),
        ("План 3, 5 и 6 этажей", []),
        ("План К1 этаж", []),
        ("План -2–3 этажей", []),
        ("План 1–900 этажей", []),
    ],
)
def test_passport_floor_scope(title: str, expected: list[int]) -> None:
    assert floors(title) == expected


def test_technical_mark_requires_two_explicit_foreign_section_references() -> None:
    quote = "Плита +7,500 (1 секция) и покрытия +8,200, +9,100 (секция 2-4)"
    title = "Тех. этаж на отм. +8,200. Секции 2–4"
    marks = {8200, 9100}
    assert site_pairs._foreign_marks(quote, [title], marks, "1") == [8200]
    assert not site_pairs._foreign_marks(quote, [title], marks, "3")
    assert not site_pairs._foreign_marks(quote, [title, "Покрытие +8,200"], marks, "1")
    assert not site_pairs._foreign_marks(quote, ["Секция 1 и " + title], marks, "1")
    assert not site_pairs._foreign_marks(quote.replace("2-4", "3-4"), [title], marks, "1")
    assert not site_pairs._foreign_marks(quote + " и плита +8,200", [title], marks, "1")


def test_unbuilt_technical_level_blocks_false_link_but_not_its_neighbors() -> None:
    doc = _doc()
    extra = _plan(5, "тех.", ["+17.000"], "+17.000")
    extra.sheet.title = "План технического пространства на отм. +17,000"
    doc.pages.append(extra)
    draft = auto.build(doc, uuid4(), uuid4(), "b" * 64, snapshot=_SNAPSHOT)
    assert draft.passport.blocked_links == {"7:5": [5]}
    assert [r.vertical_top_mm for r in draft.scenes["7"].levels[:3]] == [15300, None, 22800]
    assert draft.passport.plans[5].excluded == draft.excluded[5]


def _stamp(sheet: int, code: str = "КР-А") -> str:
    return f"> **Stamp:** Code: {code} | Sheet: {sheet} | Name: Корпус 7 | Organization: \n"


def test_schedule_conflict_holds_whole_plan_and_keeps_both_sources() -> None:
    doc = _doc()
    listing = "| Лист | Наименование |\n| 15 | План 7 и 8 этажей |\n"
    origin = uuid4()
    draft = auto.build(
        doc,
        uuid4(),
        uuid4(),
        "b" * 64,
        snapshot=_SNAPSHOT,
        blocks=[
            (1, origin, "table", _stamp(1) + listing),
            (3, uuid4(), "image", _stamp(15) + "Корпус 7 (200 этажей)"),
            (9, uuid4(), "text", "Корпус 7 (9 этажей)\n## Page 10\nКорпус 7 (12 этажей)"),
        ],
    )
    plan = draft.passport.plans[3]
    assert plan.schedule and plan.schedule.region == origin
    assert plan.floors == [7, 9] and plan.schedule.floors == [7, 8]
    assert plan.issues == ["Расходятся номера этажей"]
    grid = draft.passport.grids["7"]
    assert grid.declared == [9] and grid.missing == [7, 9] and grid.gaps == [1, 2, 3, 8]
    assert set(draft.excluded) == {3}
    assert draft.scenes["7"].levels[-1].vertical_top_mm is None


def test_schedule_uses_unique_code_and_sheet_within_numbering_run() -> None:
    doc = _doc()
    listing = "| Лист | Наименование |\n| 8 | План 7 и 9 этажей |"
    blocks = [
        (1, uuid4(), "text", _stamp(8)),
        (2, uuid4(), "table", _stamp(1) + listing),
        (3, uuid4(), "image", _stamp(8)),
        (4, uuid4(), "image", _stamp(8, "КР-Б")),
    ]
    assert collect(doc, uuid4(), "b" * 64, blocks).plans[3].schedule
    blocks.append((5, uuid4(), "image", _stamp(8)))
    ambiguous = collect(doc, uuid4(), "b" * 64, blocks)
    assert not ambiguous.plans[3].schedule and len(ambiguous.unlinked) == 1
    unrelated = collect(doc, uuid4(), "b" * 64, blocks[1:2] + blocks[3:4])
    assert len(unrelated.unlinked) == 1


def test_section_source_requires_unique_stamp_and_preserves_ocr_origin() -> None:
    source = uuid4()
    listing = "| Лист | Наименование |\n| 8 | Разрезы А-А, Б-Б |"
    blocks = [
        (1, source, "table", _stamp(1) + listing),
        (40, uuid4(), "image", _stamp(8)),
    ]
    passport = collect(_doc(), uuid4(), "b" * 64, blocks)
    (section,) = passport.sections
    assert section.target == 40 and section.region == source and section.page == 1
    assert section.quote == "Разрезы А-А, Б-Б" and section.sheet == "8"
    blocks.append((41, uuid4(), "image", _stamp(8)))
    duplicate = collect(_doc(), uuid4(), "b" * 64, blocks)
    assert not duplicate.sections and len(duplicate.unlinked) == 1


def test_local_views_expand_only_with_complete_list_and_independent_schedule() -> None:
    def view(roi: int, title: str) -> dict[str, object]:
        return {
            "roi": roi,
            "title": title,
            "bounds_norm": [0, (roi - 1) / 3, 1, roi / 3],
            "candidate_mm_per_pt": 20,
            "series": [
                {
                    "family": name,
                    "suffix": "₁",
                    "angle": angle,
                    "positions": {f"{name}{i}₁": 100 * i + roi for i in range(1, 5)},
                    "controls": [(100, 200, 2000), (200, 300, 2000)],
                }
                for name, angle in [("Г", 15), ("ПЖ/", 105)]
            ],
        }

    heading = "Схема расположения вертикальных конструкций"
    page = MonolithPageFile.model_validate(
        {
            "page": 8,
            "status": "no_plan",
            "sheet": {"kind": "vertical", "title": heading + " на 4 этаже"},
            "diagnostics": {
                "page_size_pt": [900, 600],
                "rotation": 90,
                "view_fallback": "composite_axis_marks",
                "axis_series": [
                    view(1, heading + " на 4 этаже"),
                    view(2, heading + " на 5-6 этажах"),
                    view(3, "Схема расположения плит перекрытия на отм. +1,000, +4,100, +7,500"),
                ],
            },
        }
    )
    doc = MonolithPagesFile(generator_version="test", pages=[page])
    schedule = "| Лист | Наименование |\n| 4 | План 4-6 этажей на отм. +1,000...+7,500 |"
    blocks = [(1, uuid4(), "text", _stamp(1) + schedule), (8, uuid4(), "image", _stamp(4))]
    draft = auto.build(doc, uuid5(NAMESPACE_URL, _SNAPSHOT), uuid4(), "b" * 64, blocks=blocks)
    pairs = draft.passport.plans[8].pairs
    assert [(p.floor, p.vertical_roi, p.mark_mm) for p in pairs] == [
        (4, 1, 1000),
        (5, 2, 4100),
        (6, 2, 7500),
    ]
    assert all(p.residual_mm == 0 for p in pairs)
    assert pairs[0].slab_to_vertical_mm == pytest.approx((-28.284271, -48.989795))
    assert not draft.scenes and not draft.passport.grids
    with pytest.raises(ValueError, match="different_revision"):
        site_pairs.prepare(doc, draft.passport, "f" * 64, blocks)
    request = site_pairs.prepare(doc, draft.passport, _SNAPSHOT, blocks)
    views = request["views"]
    assert isinstance(views, dict) and len(views) == 3
    assert views["8.1"]["offset_mm"] == pytest.approx((-48.989795, -28.284271))
    assert request["held"] == [] and request["accepted"] is False
    separate = doc.model_copy(deep=True)
    _, roof, slab = separate.pages[0].diagnostics.axis_series
    roof.title = "Схема расположения плиты покрытия на отм. +2,550"
    slab.title = "Схема расположения плиты перекрытия на отм. +1,000"
    listing = "| Лист | Наименование |\n| 4 | План плиты перекрытия 4 этажа на отм. +1,000 |"
    single = [(1, uuid4(), "text", _stamp(1) + listing), blocks[1]]
    plan = collect(separate, uuid4(), "b" * 64, single).plans[8]
    assert plan.separate_roofs == {2: 2550} and not plan.issues
    assert [(p.floor, p.slab_roi) for p in plan.pairs] == [(4, 3)]
    roof.bounds_norm = slab.bounds_norm
    overlap = collect(separate, uuid4(), "b" * 64, single).plans[8]
    assert overlap.issues and not overlap.pairs
    page.diagnostics.axis_series[0].series[0].positions["Г1₁"] += 5
    assert collect(doc, uuid4(), "b" * 64, blocks).plans[8].pairs[0].residual_mm is None
    page.diagnostics.axis_series[-1].title = "Плиты перекрытия на отм. +1,000...+7,500"
    assert not collect(doc, uuid4(), "b" * 64, blocks).plans[8].pairs


def test_adjacent_requires_schedule_and_common_section_without_refitting_axes() -> None:
    slab = "Схема расположения плит перекрытия на отм. +3,000"
    wall = "Схема расположения вертикальных конструкций на 2 этаже"
    listing = f"| Лист | Наименование |\n| 2 | {slab} |\n| 3 | {wall} |"
    doc = MonolithPagesFile(generator_version="test", pages=[])
    blocks = [(1, uuid4(), "text", _stamp(1) + listing)]
    for n, kind, title in [(2, "horizontal", slab), (3, "vertical", wall)]:
        series = [
            {
                "family": name,
                "suffix": "₁",
                "angle": angle,
                "positions": {f"{name}{i}₁": 100 * i for i in range(1, 5)},
                "controls": [(100, 200, 2000), (200, 300, 2000)],
            }
            for name, angle in [("Г", 0), ("В", 90)]
        ]
        view = {
            "roi": 1,
            "title": title,
            "bounds_norm": [0, 0, 1, 1],
            "candidate_mm_per_pt": 20,
            "series": series,
        }
        doc.pages.append(
            MonolithPageFile.model_validate(
                {
                    "page": n,
                    "status": "no_plan",
                    "sheet": {"kind": kind, "title": title},
                    "diagnostics": {
                        "page_size_pt": [900, 600],
                        "rotation": 0,
                        "view_fallback": "composite_axis_marks",
                        "axis_series": [view],
                    },
                }
            )
        )
        blocks.append((n, uuid4(), "image", _stamp(n)))
    passport = collect(doc, uuid4(), "b" * 64, blocks)
    ref = passport.plans[2].axes[0].model_copy(deep=True)
    assert not site_pairs._adjacent(doc, passport, "КР-Б", ref, {})
    assert len(site_pairs._adjacent(doc, passport, "КР-А", ref, {})) == 1
    # К опоре расхождение 20 мм с каждой стороны, друг с другом — 40 мм.
    for n, shift in [(2, 1), (3, -1)]:
        passport.plans[n].axes[0].series[0].positions["Г1₁"] += shift
    assert not site_pairs._adjacent(doc, passport, "КР-А", ref, {})
    del ref.series[0].positions["Г1₁"]
    assert len(site_pairs._adjacent(doc, passport, "КР-А", ref, {})) == 1
    passport.plans[3].schedule = None
    assert not site_pairs._adjacent(doc, passport, "КР-А", ref, {})


def test_extra_roof_in_schedule_without_axes_interrupts_trial() -> None:
    listing = "| Лист | Наименование |\n| 8 | Схема расположения плит покрытия на отм. +2,550 |"
    blocks = [(1, uuid4(), "text", _stamp(1) + listing), (3, uuid4(), "image", _stamp(8))]
    passport = collect(_doc(), uuid4(), "b" * 64, blocks)
    schedule = passport.plans[3].schedule
    assert schedule
    assert site_pairs._intermediate(passport, schedule.code, 1000, 4000) == [3]
    assert not site_pairs._intermediate(passport, schedule.code, 2550, 4000)
    assert not site_pairs._intermediate(passport, "Другой шифр", 1000, 4000)


def test_column_list_does_not_mix_image_captions_or_adjacent_tables() -> None:
    source = uuid4()
    header = "### Ведомость колонн и пилонов\n"
    row = "| К1 | Колонна монолитная 600х300 | 4 |"
    text = header + row + "\n### Другая таблица\n" + row + "\n## Page 9\n" + header + row
    result = site_pairs._columns([(8, source, "table", text), (8, uuid4(), "image", header + row)])
    assert len(result[8]) == 1
    assert result[8][0]["region"] == str(source) and result[8][0]["size"] == [300, 600]
