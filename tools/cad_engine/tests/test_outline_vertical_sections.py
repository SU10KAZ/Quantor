"""Synthetic plan with a stepped slab and a displaced cutting line."""

from dataclasses import replace

import pytest
from outline_vertical_sections import (
    Contact,
    Footprint,
    Interval,
    Label,
    Review,
    Tick,
    adjacent,
    cuts,
    inspect_cut,
    proposals,
)

TITLE = Label("Сечение 2.1- 2.1", 500, 300)
BARS = [Tick(40, 120, 14, 2), Tick(160, 120, 14, 2)]
STROKES = [
    Tick(500, 400, 200, 0),
    Tick(425, 410, 50, 0),
    Tick(575, 410, 50, 0),
    Tick(450, 415, 0, 10),
    Tick(550, 415, 0, 10),
    Tick(500, 420, 100, 0),
    Tick(485, 440, 0, 40),
    Tick(515, 440, 0, 40),
]
WORDS = [
    Label("2.1", 25, 130),
    Label("2.1", 175, 130),
    Label("3/1", 500, 480),
    Label("h=400мм", 100, 125),
    Label("600", 500, 450),
    Label("400", 440, 415),
    Label("200", 410, 410),
    Label("+3.000", 570, 388),
    Label("+2.800", 570, 422),
    Label("+2.600", 540, 432),
]
FOOT = Footprint("v", 90, 90, 110, 110)


def example(
    words: list[Label] = WORDS,
    strokes: list[Tick] = STROKES,
    feet: tuple[Footprint, ...] = (FOOT,),
    scale: float = 30,
) -> Review:
    (cut,) = cuts([TITLE], words, BARS, strokes)
    return inspect_cut(cut, words, {"3/1": 100}, list(feet), scale, 3000, 200)


def test_offset_is_held_even_when_all_three_faces_agree() -> None:
    review = example()
    assert review.holds == ("cut_offset",)
    assert proposals([review]) == {"v": review}
    assert not proposals([review, review])
    assert not cuts([TITLE, TITLE], WORDS, BARS, STROKES)
    assert not cuts([TITLE], WORDS[1:], BARS, STROKES)
    assert not cuts([TITLE], WORDS, BARS[:1], STROKES)


@pytest.mark.parametrize("index", range(len(STROKES)))
def test_each_profile_line_is_required(index: int) -> None:
    review = example(strokes=STROKES[:index] + STROKES[index + 1 :])
    assert "profile_missing" in review.holds
    assert not proposals([review])


@pytest.mark.parametrize(
    "words",
    [
        WORDS[:-1],
        [*WORDS, Label("+2.500", 560, 432)],
        [*WORDS, Label("h=500мм", 101, 123)],
        [*WORDS, Label("4/1", 502, 490)],
        [*WORDS[:-1], Label("+2.600", 540, 440)],
        [*WORDS[:-1], Label("+2.600", 540, 410)],
        [*WORDS[:2], Label("3/2", 500, 480), *WORDS[3:]],
    ],
)
def test_ambiguous_or_foreign_labels(words: list[Label]) -> None:
    assert not proposals([example(words)])


def test_ambiguous_column_or_scale() -> None:
    assert not proposals([example(feet=(FOOT, replace(FOOT, key="peer")))])
    assert not proposals([example(scale=31.26)])
    with pytest.raises(ValueError, match="invalid_scale"):
        example(scale=float("nan"))


def test_chain_dedup_and_local_rejections() -> None:
    a, b, c, d = [Contact(page, 1, "v", (page, 1, "plate")) for page in range(1, 5)]
    ab, bc, bd = Interval(a, b), Interval(b, c), Interval(b, d)
    review = example()
    evidence = {a: (1, review), b: (2, review), c: (3, review), d: (5, review)}
    assert adjacent([ab, ab, bc], evidence) == {ab: (), bc: ()}
    assert adjacent([ab, bc, bd], evidence) == {
        ab: (),
        bc: ("branch",),
        bd: ("branch", "not_adjacent"),
    }
    other = Interval(a, b._replace(plate=(5, 1, "plate")))
    assert adjacent([other], evidence)[other] == ("upper_section_missing",)
    assert "competing_plate" in adjacent([other, bc], evidence)[bc]
    evidence[c] = (3, replace(review, axis=Label("3/2", 500, 480)))
    assert adjacent([bc], evidence)[bc] == ("axis_conflict",)
