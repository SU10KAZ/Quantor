import pytest
from outline_level_branches import Budget, Ink
from outline_level_competition import Diagnosis, diagnose
from outline_level_pointers import Mark, Point, Segment

LABEL = Mark("u", (2, 1, 16, 7))
TIP = (18, 18)
STEM = Segment("stem", (18, 8), TIP, 1)
BAR = Segment("bar", (14, 18), (22, 18), 1)
BODY = (
    Segment("1", (30, 18), (60, 18), 0, "body"),
    Segment("2", (60, 18), (60, 30), 0, "body"),
    Segment("3", (60, 30), (30, 30), 0, "body"),
    Segment("4", (30, 30), (30, 18), 0, "body"),
)
BASE = (
    Segment("shelf", (0, 8), (18, 8), 1),
    STEM,
    Segment("left", TIP, (15, 15), 1),
    Segment("right", TIP, (21, 15), 1),
    BAR,
    Segment("run", TIP, (34, 18), 1),
    Segment("outline", (30, 18), (36, 18), 3),
    *BODY,
)


def _check(
    *extra: Segment, base: tuple[Segment, ...] = BASE, limit: int = 300_000_000
) -> Diagnosis:
    def run(lines: tuple[Segment, ...]) -> Diagnosis:
        return diagnose(
            ("pdf", 1, "section", "area"),
            (-10, -10, 80, 40),
            LABEL,
            (LABEL,),
            tuple(Ink(s, "s", "[] 0", 1) for s in lines),
            budget=Budget(limit),
        )

    data = base + extra
    result = run(data)
    assert result == run(tuple(s._replace(a=s.b, b=s.a) for s in data[::-1]))
    assert result.control.raw.visibility_hold == "visibility:unknown"
    return result


def test_covered_stem_regression() -> None:
    d = _check(Segment("long", (18, 7), (18, 19), 1))
    assert d.control.pointer and d.control.supported
    assert not d.pointer and not d.supported
    assert [(h.target, h.aliases) for h in d.hits if h.kind == "overlap"] == [
        ("stem", ("long",))
    ]


@pytest.mark.parametrize(
    ("target", "a", "b"),
    [
        ("stem", (18, 9), (18, 20)),
        ("shelf", (-2, 8), (28, 8)),
        ("shelf", (-1, 8), (1, 8)),
        ("left", (14, 14), (19, 19)),
        ("left", (14, 14), (16, 16)),
        ("right", (22, 14), (17, 19)),
        ("right", (20, 16), (22, 14)),
        ("bar", (10, 18), (25, 18)),
        ("bar", (12, 18), (15, 18)),
        ("run", (25, 18), (36, 18)),
    ],
)
def test_positive_overlap(target: str, a: Point, b: Point) -> None:
    d = _check(Segment("x", a, b, 1.1))
    assert not d.pointer and not d.supported
    assert any(h.kind == "overlap" and h.target == target for h in d.hits)


def test_only_exact_aliases_and_no_designed_overlap() -> None:
    d = _check(BAR._replace(address="copy", a=BAR.b, b=BAR.a))
    assert d.supported and not d.hits and d.control.aliases == (("bar", "copy"),)
    d = _check(BAR._replace(address="copy", width=1.1))
    assert not d.control.aliases and not d.pointer
    d = _check(BAR._replace(address="copy", a=(14.000000001, 18)))
    assert d.control.raw.pointer_hold == "line:multiple"
    assert any(h.role == "bar" and h.kind == "overlap" for h in d.hits)


def test_cross_touch_and_gap_are_distinct() -> None:
    cross = _check(Segment("x", (17, 11), (19, 11), 1))
    assert cross.supported and [h.kind for h in cross.hits] == ["cross"]
    touch = _check(Segment("x", (14, 14), (15, 15), 1))
    assert not touch.pointer and [h.kind for h in touch.hits] == ["touch"]
    gap = _check(Segment("x", (14, 14), (14.999999999, 14.999999999), 1))
    assert gap.supported and not gap.hits


def test_tip_is_also_contact_and_unknown_branch() -> None:
    shifted = tuple(
        s._replace(a=(18, 18)) if s.address in ("outline", "1") else s for s in BASE
    )
    shifted = (*shifted[:-2], BODY[2]._replace(b=(18, 30)), BODY[3]._replace(a=(18, 30), b=TIP))
    d = _check(Segment("x", TIP, (19, 21), 1), base=shifted)
    assert not d.pointer and not d.supported and d.control.branches
    assert d.endpoints() == {(("x",), TIP)} and not d.endpoints(include_tip=False)
    assert all(h.possible_branch and h.at_tip and h.zones and h.owner == "unknown" for h in d.hits)


def test_two_faces_two_strokes_one_point_and_alias() -> None:
    second = tuple(s._replace(address="b" + s.address, fill="b") for s in BODY)
    a = Segment("a", (30, 18), (30, 25), 1)
    d = _check(*second, a, a._replace(address="copy"), a._replace(address="c", width=2))
    assert d.control.raw.face_hold == "face:ambiguous" and not d.supported
    assert d.pointer and all(len(h.zones) == 2 for h in d.hits)
    assert d.endpoints() == {(("a", "copy"), (30, 18)), (("c",), (30, 18))}


def test_two_ends_one_overlap() -> None:
    d = _check(Segment("a", (30, 18), (34, 18), 1.1))
    assert not d.pointer
    assert d.endpoints() == {(("a",), (30, 18)), (("a",), (34, 18))}


def test_budget_includes_additional_scan() -> None:
    n = len(BASE)
    old_cost = 1024 * (n + 2) + 32 * n**2 + 1280 * n**2 + n * 264 + 64
    with pytest.raises(ValueError, match="search:budget"):
        _check(limit=old_cost)
