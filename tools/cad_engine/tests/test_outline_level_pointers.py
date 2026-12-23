from dataclasses import replace
from itertools import pairwise

import pytest
from outline_level_pointers import Mark, Point, Scope, Segment, Trace, pair_hold, trace

SCOPE: Scope = ("digest", 1, "detail", "area")
TOP = Mark("u", (2, 1, 16, 7))
LOW = Mark("l", (2, 39, 16, 45))
MARKS = (TOP, LOW)


def _arrow(name: str, y: float, sign: int) -> tuple[Segment, ...]:
    tip = (18.0, y)
    elbow = (18.0, y + sign * 10)
    return (
        Segment(name + "s", (0, elbow[1]), elbow, 1),
        Segment(name + "v", elbow, tip, 1),
        Segment(name + "a", tip, (15, y + sign * 3), 1),
        Segment(name + "b", tip, (21, y + sign * 3), 1),
        Segment(name + "bar", (14, y), (22, y), 1),
        Segment(name + "run", tip, (34, y), 1),
        Segment(name + "edge", (30, y), (36, y), 3),
    )


def _body(points: list[Point]) -> tuple[Segment, ...]:
    return tuple(
        Segment(str(i), a, b, 0, "body") for i, (a, b) in enumerate(pairwise(points + points[:1]))
    )


BODY = _body([(30, 18), (70, 18), (70, 30), (30, 30)])
LINES = _arrow("t", 18, -1) + _arrow("b", 30, 1) + BODY


def _read(label: Mark = TOP, lines: tuple[Segment, ...] = LINES) -> Trace:
    return trace(SCOPE, (-5, -5, 80, 55), label, MARKS, lines)


def test_geometry_does_not_authorize_visibility() -> None:
    a, b = _read(), _read(LOW)
    assert not pair_hold(a, b)
    assert b.faces[0].role == "local_bottom"
    assert a.visibility_hold == "visibility:unknown"
    assert _read(lines=LINES[::-1]) == a
    for reason in ("occluded", "clipped"):
        result = trace(SCOPE, (-5, -5, 80, 55), TOP, MARKS, LINES, visibility=reason)
        assert result.faces == a.faces and result.visibility_hold
    assert pair_hold(a, replace(b, path=a.path)) == "pair:shared"
    foreign = b.faces[0]._replace(body="other")
    assert pair_hold(a, replace(b, faces=(foreign,))) == "pair:foreign_body"


@pytest.mark.parametrize("index", range(4))
def test_other_scope(index: int) -> None:
    other: Scope = ("other", 2, "second", "zone")
    b = _read(LOW)
    scope: Scope = (
        other[0] if index == 0 else SCOPE[0],
        other[1] if index == 1 else SCOPE[1],
        other[2] if index == 2 else SCOPE[2],
        other[3] if index == 3 else SCOPE[3],
    )
    assert pair_hold(_read(), replace(b, scope=scope)) == "pair:scope"


@pytest.mark.parametrize("index", range(7))
def test_every_link_required(index: int) -> None:
    partial = LINES[:index] + LINES[index + 1 :]
    assert pair_hold(_read(lines=partial), _read(LOW, partial))


def test_exact_contact_and_branch() -> None:
    run = LINES[5]._replace(a=(18.001, 18))
    result = _read(lines=(*LINES[:5], run, *LINES[6:]))
    assert result.pointer_hold == "line:overlap" and not result.faces
    for s in (
        Segment("extra", (18, 12), (21, 12), 1),
        LINES[0]._replace(address="second"),
        LINES[4]._replace(address="duplicate"),
        Segment("foreign", (23, 18), (26, 18), 1),
    ):
        assert _read(lines=(*LINES, s)).pointer_hold
    assert _read(lines=(*LINES, LINES[6]._replace(address="over"))).face_hold
    assert trace(SCOPE, (-5, -5, 80, 55), TOP, (*MARKS, TOP), LINES).pointer_hold
    assert trace(SCOPE, (-5, -5, 45, 55), TOP, MARKS, LINES).face_hold == "face:clipped"
    assert _read(lines=LINES * 2000).pointer_hold == "input:budget"


def test_step_is_not_the_regular_soffit() -> None:
    shape = _body([(30, 18), (70, 18), (70, 30), (60, 30), (60, 34), (45, 34), (45, 30), (30, 30)])
    slab = LINES[:-4] + shape
    assert _read(LOW, slab).faces[0].role == "regular"
    drop = tuple(
        s._replace(a=(s.a[0] + 15, s.a[1]), b=(s.b[0] + 15, s.b[1])) for s in _arrow("d", 34, 1)
    )
    label = Mark("d", (17, 44, 31, 50))
    b = trace(SCOPE, (-5, -5, 80, 55), label, (TOP, label), (*shape, *drop))
    assert b.faces[0].role == "thickening"
    assert pair_hold(_read(lines=slab), b) == "pair:wrong_face"


@pytest.mark.parametrize("rotation", range(4))
def test_display_coordinates(rotation: int) -> None:
    def display(point: Point) -> Point:
        x, y = point
        for _ in range(rotation):
            x, y = y, -x
        # Native points on a rotated page; adapter applies the page matrix once.
        for _ in range(rotation):
            x, y = -y, x
        return x + 120, y - 70

    def move(mark: Mark) -> Mark:
        return Mark(mark.address, (*display(mark.box[:2]), *display(mark.box[2:])))

    lines = tuple(s._replace(a=display(s.b), b=display(s.a)) for s in LINES)
    marks = tuple(map(move, MARKS))
    a, b = [trace(SCOPE, (115, -75, 200, -15), m, marks, lines) for m in marks]
    assert not pair_hold(a, b)
