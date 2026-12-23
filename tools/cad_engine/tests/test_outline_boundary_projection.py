"""Контроль геометрии, а не разрешение на перенос обводки."""

import outline_boundary_projection as projection
import outline_boundary_visibility as control
import pymupdf as pdf
import pytest
from outline_fill_review import Report
from shapely import Polygon

CLIP = (0.0, 0.0, 200.0, 140.0)
OUTER: list[tuple[float, float]] = [(20, 20), (180, 20), (180, 120), (20, 120)]


def _span(a: float, z: float, ring: int) -> projection._Span:
    return projection._Span(ring, 0, a, z, 0, 1, True)


@pytest.mark.parametrize("end,reason", [(99.999, "short_shared"), (100, "shared_90")])
def test_source_threshold(end: float, reason: str) -> None:
    value = projection._coverage(100, [_span(0, 40, 0), _span(50, end, 1)])
    assert value.reason == reason
    assert value.union == pytest.approx(end - 10)
    assert value.between == 10
    assert value.tails == pytest.approx(100 - end)


def test_shared_endpoint_and_repeated_interior() -> None:
    spans = [_span(0, 50, 0), _span(50, 90, 1)]
    assert projection._coverage(100, spans).reason == "shared_90"
    value = projection._coverage(100, [*spans, _span(10, 65, 2), _span(15, 35, 0)])
    assert value.reason == "repeated"
    assert value.union == 90
    assert value.outer_only == 10 and value.inner_only == 25
    assert value.repeated == 55
    assert value.tails == 10 and not value.between
    with pytest.raises(ValueError, match="invalid_projection"):
        projection._coverage(100, [_span(-1, 30, 0)])


def _case(
    mode: str, rotation: int = 0, limit: int = 3_000_000
) -> tuple[list[Report], list[Report]]:
    y = 20.1 if mode == "coincident" else 20.25 if mode == "offset" else 50
    holes: list[list[tuple[float, float]]] = [
        [(30, y), (95, y), (95, 90), (30, 90)],
        [(105, y), (170, y), (170, 90), (105, 90)],
    ]
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=140)
        path = page.new_shape()
        for loop in [OUTER, *holes]:
            path.draw_polyline([*loop, loop[0]])
        path.finish(color=None, fill=(0.879,) * 3, even_odd=True)
        path.commit()
        a, z = (170, 30) if mode != "axis" else (196, 4)
        if mode == "enter":
            a, z = 125, 30
        if mode in {"coincident", "offset"}:
            y = 20
            a, z = 196, 4
        page.draw_line((a, y), (z, y), width=0.6)
        if mode == "duplicate":
            page.draw_line((z, y), (a, y), width=0.24)
        if mode in {"black", "white"}:
            color = (0,) * 3 if mode == "black" else (1,) * 3
            page.draw_rect((25, y - 2, 175, y + 2), color=None, fill=color)
        page.set_rotation(rotation)
        fill = Polygon(OUTER, holes)
        rings, sources = projection.inspect(page, CLIP, fill, pair_limit=limit)
        baseline = control.inspect(page, CLIP, fill, True)
        assert page.rotation == rotation
        for x, r in zip(baseline, rings, strict=True):
            assert r["base"] == x["before"] and r["control"] == x["after"]
            assert r["added_pt"] == 0 and not r["accepted"] and r["review_only"]
        return rings, sources


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_reversed_across_two_holes(rotation: int) -> None:
    rings, sources = _case("shared", rotation)
    assert len(sources) == 1
    assert sources[0]["reason"] == "shared_90"
    assert sources[0]["targets"] == [1, 2]
    c = sources[0]["coverage"]
    assert isinstance(c, dict)
    assert c["length"] == 140 and c["union"] == 130 and c["between"] == 10
    assert not rings[0]["map"]


@pytest.mark.parametrize(
    "mode,reason",
    [
        ("axis", "short_shared"),
        ("enter", "short_shared"),
        ("coincident", "repeated"),
        ("offset", "short_single"),
    ],
)
def test_unexplained_or_repeated(mode: str, reason: str) -> None:
    _, sources = _case(mode)
    assert len(sources) == 1 and sources[0]["reason"] == reason


def test_weak_competitor() -> None:
    rings, _ = _case("duplicate")
    for r in rings[1:]:
        causes = r["map"]
        assert isinstance(causes, dict) and set(causes) == {"competing"}


def test_opaque_cover_cannot_create_support() -> None:
    rings, sources = _case("black")
    assert sources
    for r in rings[1:]:
        causes = r["map"]
        assert isinstance(causes, dict) and not causes["shared_90"]["transition"]
    _, sources = _case("white")
    assert not sources


@pytest.mark.parametrize("limit", [0, 1, 2])
def test_page_budget(limit: int) -> None:
    with pytest.raises(ValueError, match="visibility_pair_budget"):
        _case("shared", limit=limit)
