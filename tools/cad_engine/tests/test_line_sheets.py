"""Лист с несколькими линейными планами: масштаб, подписи и маски не переходят между видами."""

from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import monolith_line_sheets as sheets
import pymupdf
import pytest
from cad_monolith import line_views
from cad_monolith.axes import Axes
from cad_monolith.elements import El
from cad_monolith.line_plans import Plan
from cad_monolith.params import load_params
from cad_monolith.plan_evidence import Line
from shapely import box

TITLE = "Схема расположения несущих конструкций"
LEFT, RIGHT = (0.0, 0.0, 0.48, 1.0), (0.5, 0.0, 1.0, 1.0)
LINES = [
    Line(f"{TITLE} -2", (20, 10, 160, 20)),
    Line("этажа на отм. -10.750", (30, 23, 150, 33)),
    Line(f"{TITLE} −1 этажа на отм. −3.550", (260, 10, 460, 20)),
    # Плиты видов и паркинг за их краем: толщина чужая.
    Line("-10.750", (60, 60, 90, 70)),
    Line("t=2000", (60, 74, 90, 84)),
    Line("-11.750", (100, 60, 130, 70)),
    Line("t=1000", (100, 74, 130, 84)),
    Line("-3.550", (300, 60, 330, 70)),
    Line("t=200", (300, 74, 330, 84)),
    Line("-3.550", (440, 60, 470, 70)),
    Line("t=700", (440, 74, 470, 84)),
]


@pytest.fixture
def page() -> Iterator[pymupdf.Page]:
    with pymupdf.open() as pdf:
        yield pdf.new_page(width=500, height=200)


def _plan(x: float) -> Plan:
    axes = Axes(
        {1: x, 2: x + 100},
        {"А": 150.0, "Б": 50.0},
        [180.0],
        [x - 20],
        building_suffix="7",
        x_labels={1: "7/1", 2: "7/2"},
        y_labels={"А": "7/А", "Б": "7/Б"},
    )
    net = (x, 50.0, x + 100, 150.0)
    return Plan(axes, (x - 40, 0, x + 140, 200), net, net)


def _proof(k: float, *ids: str) -> dict[str, Any]:
    rows = [{"text_id": i, "inlier": True} for i in ids]
    return {
        "confirmed": True,
        "mm_per_pdf_point_fitted": k,
        "observations": rows,
        "tick_check": {"confirmed": True, "observations": []},
    }


def _record(
    plans: list[Plan | None], **note: object
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Записи прохода по рамкам и общего прохода, как их выдаёт движок."""
    views = [
        line_views._candidate(i, bounds, plan)
        for i, (bounds, plan) in enumerate(zip((LEFT, RIGHT), plans, strict=True), 1)
    ]
    diag = {
        "rotation": 0,
        "page_size_pt": [500, 200],
        "region_candidates": views,
        "line_views": {"read": 2, "unread": [], **note},
    }
    record = {"page": 1, "sheet": {"kind": "combined"}, "diagnostics": diag}
    original = {
        "page": 1,
        "status": "no_plan",
        "sheet": {"kind": "combined"},
        "elements": [],
        "diagnostics": {"line_hatch": []},
    }
    return record, original


def _build(
    page: pymupdf.Page,
    plans: list[Plan | None],
    proofs: list[dict[str, Any]],
    masks: list[tuple[list[El], dict[str, object]]],
    found: list[Plan] | None = None,
) -> dict[str, Any]:
    p = load_params()
    read = [plan for plan in plans if plan] if found is None else found
    record, original = _record(plans)
    with (
        patch.object(sheets.line_plans, "locate_views", return_value=read),
        patch.object(sheets.engine, "plan_scale", side_effect=proofs),
        patch.object(sheets.line_views, "view_masks", side_effect=masks),
    ):
        return sheets.build(page, p, p, record, original, LINES)


def _slab(x: float) -> El:
    return El("s1", "slab", box(x, 50, x + 100, 150), {})


def test_title_belongs_to_its_own_frame() -> None:
    left, right = (0, 0, 240, 200), (250, 0, 500, 200)
    assert sheets.view_title(LINES, left) == f"{TITLE} -2 этажа на отм. -10.750"
    assert sheets.view_title(LINES, right) == f"{TITLE} −1 этажа на отм. −3.550"
    assert sheets.view_title(LINES, (0, 40, 500, 200)) is None
    # Два разных заголовка в рамке: чей вид, неизвестно.
    assert sheets.view_title(LINES, (0, 0, 500, 200)) is None


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        (f"{TITLE} -2 этажа на отм. -10.750", ("-2", [-10750])),
        (f"{TITLE} −1 этажа на отм. −3.550", ("-1", [-3550])),
        (f"{TITLE} 3 этажа на отм. +8.200", ("3", [8200])),
        ("Схема расположения ростверка на отм. -10.750", (None, [-10750])),
        (f"{TITLE} 5 этажа", (None, [])),
        (None, (None, [])),
    ],
)
def test_floor_and_level_come_from_the_title(
    title: str | None, expected: tuple[str | None, list[int]]
) -> None:
    assert sheets.title_levels(title) == expected


def test_labels_outside_the_slab_are_not_its_thickness(page: pymupdf.Page) -> None:
    labels = sheets.slab_labels(page, LINES, [_slab(40), _slab(300)])
    # Вторая плита названа так же, как в своём виде, а подпись t=700 — за её краем.
    assert [(v["thickness_mm"], v["top_mm"]) for v in labels] == [
        (2000, -10750),
        (1000, -11750),
        (200, -3550),
    ]


def test_label_point_follows_page_rotation(page: pymupdf.Page) -> None:
    page.set_rotation(90)
    # На повёрнутом листе видимая точка (75, 79) — это (79, 125) в координатах PDF.
    slab = El("s1", "slab", box(70, 120, 85, 130), {})
    labels = sheets.slab_labels(page, LINES[3:5], [slab])
    assert [v["thickness_mm"] for v in labels] == [2000]
    visible = El("s1", "slab", box(70, 74, 80, 84), {})
    assert not sheets.slab_labels(page, LINES[3:5], [visible])


def test_views_keep_their_own_scale_labels_and_masks(page: pymupdf.Page) -> None:
    wall = El("w1", "vertical", box(60, 50, 80, 60), {})
    result = _build(
        page,
        [_plan(40), _plan(300)],
        [_proof(35.0, "1"), _proof(17.5, "2")],
        [
            ([_slab(40), wall], {"line_warning": "contact_perimeter"}),
            ([_slab(300)], {}),
        ],
    )
    assert (result["status"], result["scale"], result["axes"]) == ("ok", None, None)
    diag = result["diagnostics"]
    assert "view_fallback" not in diag and "view_skipped" not in diag
    assert {i: s["mm_per_pt"] for i, s in diag["view_scales"].items()} == {
        "1.7": 35.0,
        "2.7": 17.5,
    }
    assert diag["line_warning"] == "contact_perimeter"
    own = {e["id"]: e["details"] for e in result["elements"]}
    assert own.keys() == {"1-s1", "1-w1", "2-s1"}
    assert own["1-w1"] == {"roi": 1}
    assert own["1-s1"] == {"roi": 1, "thickness": [2000], "tops": {"-2": -10750}}
    assert own["2-s1"] == {"roi": 2, "thickness": [200], "tops": {"-1": -3550}}
    assert diag["view_profiles"]["2"]["title"].endswith("−3.550")


def test_view_without_masks_is_marked(page: pymupdf.Page) -> None:
    proofs = [_proof(35.0, "1"), _proof(35.0, "2")]
    empty: tuple[list[El], dict[str, object]] = (
        [],
        {"line_warning": "no_hatch_consensus"},
    )
    result = _build(page, [_plan(40), _plan(300)], proofs, [empty, ([_slab(300)], {})])
    diag = result["diagnostics"]
    assert diag["view_skipped"] == {"1": "no_hatch_consensus"}
    # Предупреждение вида без масок не относится к маскам соседнего.
    assert "line_warning" not in diag and diag["view_scales"].keys() == {"1.7", "2.7"}
    mark = result["elements"][0]
    assert (mark["class"], mark["details"]["reason"]) == ("review", "view_skipped")
    result = _build(page, [_plan(40), _plan(300)], proofs, [empty, empty])
    assert result["status"] == "no_plan" and not result["elements"]
    assert result["diagnostics"]["view_fallback"] == "no_view_masks"


def test_unread_plan_is_marked_when_the_pass_allows_it(page: pymupdf.Page) -> None:
    result = _build(page, [_plan(40), None], [_proof(35.0, "1")], [([_slab(40)], {})])
    diag = result["diagnostics"]
    assert diag["view_skipped"] == {"2": "unread_plan"}
    assert diag["view_scales"].keys() == {"1.7"}
    mark = result["elements"][-1]
    assert mark["details"] == {
        "index": 0,
        "roi": 2,
        "reason": "view_skipped",
        "origin": "view",
    }
    ring = mark["polygons_pt"][0][0]
    # Метка лежит внутри рамки вида: иначе портал не отнесёт её к виду.
    assert all(250 < x < 500 and 0 < y < 200 for x, y in ring)
    assert mark["area_pt2"] == pytest.approx(250 * 200, rel=1e-3)


@pytest.mark.parametrize(
    ("proofs", "reason"),
    [
        ([_proof(35.0, "1"), _proof(35.0, "1")], "shared_grid_dimensions"),
        (
            [_proof(35.0, "1"), {"confirmed": False, "reason": "no_controls"}],
            "no_controls",
        ),
    ],
)
def test_scale_of_every_view_is_proved_or_the_sheet_is_refused(
    page: pymupdf.Page, proofs: list[dict[str, Any]], reason: str
) -> None:
    result = _build(page, [_plan(40), _plan(300)], proofs, [])
    assert result["status"] == "no_plan" and not result["elements"]
    diag = result["diagnostics"]
    assert diag["view_fallback"] == reason and diag["scale_rejection"].keys() == {
        "1",
        "2",
    }
    # Сетки без масштаба портал не принимает: их в записи нет.
    assert "region_candidates" not in diag and "view_scales" not in diag


def test_plan_must_match_the_grid_of_its_region(page: pymupdf.Page) -> None:
    plans: list[Plan | None] = [_plan(40), _plan(300)]
    for found in ([_plan(40), _plan(301)], [_plan(40)], [_plan(40), _plan(300)] * 2):
        result = _build(page, plans, [], [], found=found)
        assert result["diagnostics"]["view_fallback"] == "different_line_frame"


def test_masks_of_two_views_must_not_overlap(page: pymupdf.Page) -> None:
    result = _build(
        page,
        [_plan(40), _plan(300)],
        [_proof(35.0, "1"), _proof(35.0, "2")],
        [([_slab(40)], {}), ([_slab(130)], {})],
    )
    assert result["diagnostics"]["view_fallback"] == "overlapping_masks"


def test_other_sheets_are_left_alone(page: pymupdf.Page) -> None:
    p = load_params()
    record, original = _record([_plan(40), _plan(300)])
    del record["diagnostics"]["line_views"]
    assert sheets.build(page, p, p, record, original, LINES) is original
    record, original = _record([_plan(40), _plan(300)])
    original["status"] = "ok"
    assert sheets.build(page, p, p, record, original, LINES) is original
    record, original = _record([None, None], refused="unread_plan")
    result = sheets.build(page, p, p, record, original, LINES)
    assert result["status"] == "no_plan" and not result["elements"]
    assert result["diagnostics"]["view_fallback"] == "unread_plan"
