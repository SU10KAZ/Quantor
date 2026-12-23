"""Поддержка линией, а не самой заливкой. Только синтетика."""

import math
from pathlib import Path

import numpy as np
import outline_boundary_sources as audit
import pymupdf as pdf
import pytest
from outline_fill_review import Report
from shapely import Polygon

CLIP = (0.0, 0.0, 160.0, 130.0)
OUTER = [(20, 20), (140, 20), (140, 110), (20, 110)]
GRAY = (0.879,) * 3


def _raw(page: pdf.Page, data: bytes) -> None:
    page.draw_line((0, 0), (1, 1))
    page.parent.update_stream(page.get_contents()[-1], data)


def _base(page: pdf.Page) -> None:
    page.draw_rect((20, 20, 140, 110), fill=GRAY, color=None)
    page.draw_line((20, 20), (20, 110), width=0.6)
    page.draw_line((140, 20), (140, 110), width=0.6)
    page.draw_line((20, 110), (140, 110), width=0.6)


def _check(ring: Report) -> None:
    before, after = ring["before"], ring["after"]
    gains, causes = ring["gains"], ring["causes"]
    assert isinstance(before, dict) and isinstance(after, dict)
    assert isinstance(gains, list) and isinstance(causes, dict)
    gained = sum(b - a for g in gains for a, b in g["runs_pt"])
    residual = sum(b - a for runs in causes.values() for a, b in runs)
    assert residual == pytest.approx(sum(b - a for a, b in after["gaps_pt"]))
    assert gained + residual == pytest.approx(sum(b - a for a, b in before["gaps_pt"]))


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("kind", ["clip", "polyline", "bezier"])
def test_real_stroke_can_close(rotation: int, kind: str) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=130)
        _base(page)
        if kind == "clip":
            _raw(page, b"q 20 1 120 125 re W n 0 G .6 w 1 110 m 159 110 l S Q")
        elif kind == "polyline":
            page.draw_polyline([(20 + i * 0.5, 20) for i in range(241)], width=0.6)
        else:
            page.draw_bezier((20, 20), (60, 19.94), (100, 19.94), (140, 20), width=0.6)
        page.set_rotation(rotation)
        (ring,) = audit._inspect(page, CLIP, Polygon(OUTER), [])
        _check(ring)
        before, after = ring["before"], ring["after"]
        assert isinstance(before, dict) and not before["supported"]
        assert isinstance(after, dict) and after["supported"]
        assert after["stable"] == pytest.approx(1)
        gains = ring["gains"]
        assert isinstance(gains, list) and {g["kind"] for g in gains} == {kind}


@pytest.mark.parametrize(
    "case",
    [
        "unpainted",
        "crossing",
        "outside",
        "dashed",
        "red",
        "bow",
        "hidden",
        "duplicate",
        "before",
        "short",
        "narrow_clip",
    ],
)
def test_refuse_substitution(case: str) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=130)
        command = b"q 20 1 120 125 re W n 0 G .6 w 1 110 m 159 110 l S Q"
        if case == "before":
            _raw(page, command)
        _base(page)
        if case == "outside":
            _raw(page, command.replace(b"20 1 120 125", b"20 1 120 70"))
        if case == "narrow_clip":
            _raw(page, command.replace(b"20 1 120 125", b"20 109.99 120 .02"))
        if case == "short":
            page.draw_line((20, 20), (20.5, 20), width=0.6)
        if case == "bow":
            page.draw_bezier((20, 20), (55, 40), (100, 0), (140, 20), width=0.6)
        if case == "red":
            _raw(page, command.replace(b"0 G", b"1 0 0 RG"))
        if case == "dashed":
            _raw(page, command.replace(b"0 G", b"[3 3] 0 d 0 G"))
        if case == "crossing":
            page.draw_line((80, 10), (80, 40), width=0.6)
        if case in {"hidden", "duplicate"}:
            _raw(page, command)
            if case == "hidden":
                page.draw_rect((19, 19, 141, 21), color=None, fill=(0, 0, 0))
            else:
                _raw(page, command)
        (ring,) = audit._inspect(page, CLIP, Polygon(OUTER), [])
        _check(ring)
        assert not ring["gains"]
        if case == "unpainted":
            assert (
                isinstance(ring["causes"], dict) and "material_only" in ring["causes"]
            )


def test_partial_clip_does_not_extend_to_end() -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=130)
        _base(page)
        _raw(page, b"q 20 1 60 125 re W n 0 G .6 w 1 110 m 159 110 l S Q")
        (ring,) = audit._inspect(page, CLIP, Polygon(OUTER), [])
        _check(ring)
        after = ring["after"]
        assert isinstance(after, dict) and not after["supported"]
        assert after["max_gap_pt"] == pytest.approx(60)


def test_one_stroke_across_two_distinct_cuts() -> None:
    holes = [
        [(30, 40), (70, 40), (70, 70), (30, 70)],
        [(72, 40), (112, 40), (112, 70), (72, 70)],
    ]
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=130)
        shape = page.new_shape()
        for loop in [OUTER, *holes]:
            shape.draw_polyline([*loop, loop[0]])
        shape.finish(color=None, fill=GRAY, even_odd=True)
        shape.commit()
        page.draw_line((30, 40), (112, 40), width=0.6)
        rings = audit._inspect(page, CLIP, Polygon(OUTER, holes), [])
        for ring in rings[1:]:
            _check(ring)
            gains = ring["gains"]
            assert isinstance(gains, list) and gains[0]["kind"] == "combined"
            assert sum(b - a for a, b in gains[0]["runs_pt"]) == pytest.approx(40)


def test_cubic_bound_and_tangent() -> None:
    curve: audit.Cubic = ((20, 20), (20, 75), (65, 120), (120, 120))
    pieces = list(audit._split(curve))
    assert len(pieces) > 1
    for sub in pieces:
        a, b, c, d = np.asarray(sub)
        for t in np.linspace(0, 1, 21):
            point = (
                (1 - t) ** 3 * a
                + 3 * t * (1 - t) ** 2 * b
                + 3 * t * t * (1 - t) * c
                + t**3 * d
            )
            assert math.dist(point, (1 - t) * a + t * d) <= audit.MAX_ERROR
    assert not audit._prove(
        ((0, 0), (1, 0.1), (2, 0.1), (3, 0)), np.zeros(2), np.array([1.0, 0.0])
    )


def test_snapshot_must_be_trusted(tmp_path: Path) -> None:
    snapshot = tmp_path / "archive.json"
    snapshot.write_text("{}")
    with pytest.raises(ValueError, match="snapshot_sha256"):
        audit.audit(
            tmp_path / "source.pdf",
            tmp_path / "result.json",
            snapshot,
            expected_snapshot_sha256="bad",
        )


def test_quarter_arc_has_independent_cubic() -> None:
    curve: audit.Cubic = ((20, 80), (20, 47), (47, 20), (80, 20))
    vertices = [
        curve[0],
        *[part[-1] for part in audit._split(curve)],
        (140, 20),
        (140, 110),
        (20, 110),
    ]
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=130)
        page.draw_polyline(vertices, color=None, fill=GRAY)
        page.draw_bezier(*curve, width=0.6)
        (ring,) = audit._inspect(page, CLIP, Polygon(vertices), [])
        _check(ring)
        gains = ring["gains"]
        assert isinstance(gains, list) and gains[0]["kind"] == "bezier"
        assert sum(b - a for g in gains for a, b in g["runs_pt"]) > 90
