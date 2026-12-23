from dataclasses import replace

import pytest
from outline_level_branches import Budget, Claim, Ink, Trial, conflicts, investigate
from outline_level_pointers import Mark, Scope, Segment

SCOPE: Scope = ("pdf", 2, "section", "area")
LABEL = Mark("u", (2, 1, 16, 7))
BAR = Segment("bar", (14, 18), (22, 18), 1)
BASE = (
    Segment("shelf", (0, 8), (18, 8), 1),
    Segment("stem", (18, 8), (18, 18), 1),
    Segment("left", (18, 18), (15, 15), 1),
    Segment("right", (18, 18), (21, 15), 1),
    BAR,
    Segment("run", (18, 18), (34, 18), 1),
    Segment("outline", (30, 18), (36, 18), 3),
    Segment("1", (30, 18), (60, 18), 0, "body"),
    Segment("2", (60, 18), (60, 30), 0, "body"),
    Segment("3", (60, 30), (30, 30), 0, "body"),
    Segment("4", (30, 30), (30, 18), 0, "body"),
)


def _ink(line: Segment) -> Ink:
    return Ink(line, "s", "[] 0", 1)


def _trial(
    extra: tuple[Ink, ...] = (),
    *,
    lines: tuple[Segment, ...] = BASE,
    marks: tuple[Mark, ...] = (LABEL,),
    group: bool = True,
    strict: bool = True,
    budget: int = 300_000_000,
) -> Trial:
    def run(items: tuple[Ink, ...], labels: tuple[Mark, ...]) -> Trial:
        return investigate(
            SCOPE,
            (-10, -10, 80, 40),
            marks[0],
            labels,
            items,
            group=group,
            strict=strict,
            budget=Budget(budget),
        )

    data = (*map(_ink, lines), *extra)
    trial = run(data, marks)
    reverse = tuple(s._replace(line=s.line._replace(a=s.line.b, b=s.line.a)) for s in data[::-1])
    assert trial == run(reverse, marks[::-1])
    return trial


def test_grouping_is_not_a_vote() -> None:
    duplicate = _ink(BAR._replace(address="copy", a=BAR.b, b=BAR.a))
    for strict in (True, False):
        baseline = _trial((duplicate,), group=False, strict=strict)
        assert baseline.raw.pointer_hold == "line:multiple"
        trial = _trial((duplicate,), strict=strict)
        assert trial.supported and trial.aliases == (("bar", "copy"),)
        assert trial.raw.visibility_hold == "visibility:unknown"
        assert trial.raw.faces == _trial().raw.faces


@pytest.mark.parametrize(
    "extra",
    [
        _ink(BAR._replace(address="copy", width=1.1)),
        _ink(BAR._replace(address="copy", a=(14.00001, 18))),
        Ink(BAR._replace(address="copy"), "fs", "[] 0", 1),
        Ink(BAR._replace(address="copy"), "s", "[2] 0", 1),
        Ink(BAR._replace(address="copy"), "s", "[] 0", 0.9),
        Ink(BAR._replace(address="copy"), "s", "", 1),
    ],
)
def test_styles_and_exactness(extra: Ink) -> None:
    trial = _trial((extra,))
    assert not trial.aliases and not trial.pointer


@pytest.mark.parametrize(
    ("line", "stage"),
    [
        (Segment("x", (26, 18), (26, 26), 1), "line:free_branch"),
        (Segment("x", (18, 18), (21, 21), 1), "tip:extra"),
        (Segment("x", (18, 18), (18, 21), 1), "tip:extra"),
        (Segment("x", (16, 16), (15, 12), 1), "wing:branch"),
        (BAR._replace(address="copy", width=1.1), "line:other_stroke"),
    ],
)
def test_additional_branches(line: Segment, stage: str) -> None:
    assert _trial((_ink(line),), strict=False).supported
    assert _trial((_ink(line),)).branches[0].reason == stage


def test_contact_is_not_a_free_branch() -> None:
    for x in (30, 31, 34):
        trial = _trial((_ink(Segment("extra", (x, 18), (x, 24), 1)),))
        assert trial.pointer and not trial.supported
        assert trial.contacts[0].reason == "contact:vertical"
    assert _trial((_ink(Segment("extra", (29.999, 18), (30, 24), 1)),)).branches
    assert _trial((_ink(Segment("extra", (29, 18.001), (29, 24), 1)),)).supported


@pytest.mark.parametrize("i", [2, 3])
def test_wing_asymmetry(i: int) -> None:
    lines = list(BASE)
    lines[i] = lines[i]._replace(b=(14.5 if i == 2 else 21.5, 14.5))
    t = _trial(lines=tuple(lines))
    assert not t.pointer and t.branches[0].reason == "tip:asymmetric"


def test_partial_competitor_and_invalid_box() -> None:
    for box in ((-8, 1, 1, 7), (17, 1, 27, 7)):
        assert not _trial(marks=(LABEL, Mark("other", box))).pointer
    with pytest.raises(ValueError, match="invalid_box"):
        _trial(marks=(Mark("flat", (2, 8, 16, 8)),))


def test_resource_ownership() -> None:
    a = Claim("window", "level", "upper", _trial())
    raw = a.trial.raw
    other_face = raw.faces[0]._replace(outline="another", edge="other")
    other = replace(raw, label=Mark("l", LABEL.box), path=("another",), faces=(other_face,))
    b = Claim("window", "level", "lower", replace(a.trial, raw=other))
    assert not conflicts((a, b), Budget())[a]
    for foreign in (b._replace(window="next"), b._replace(level="next")):
        assert conflicts((a, foreign), Budget())[a] == ("body:body",)
    foreign = a._replace(window="next")
    hits = conflicts((a, foreign), Budget())[a]
    assert "path:run" in hits and "label:u" in hits
    with pytest.raises(ValueError, match="unknown"):
        conflicts((a._replace(level=""),), Budget())


def test_budget_rejects_before_partial_results() -> None:
    with pytest.raises(ValueError, match="budget"):
        _trial(budget=1)
    with pytest.raises(ValueError, match="budget"):
        conflicts((Claim("w", "f", "upper", _trial()),), Budget(128))
