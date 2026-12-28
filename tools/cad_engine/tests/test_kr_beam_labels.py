"""Подпись балки: пропускается только одно постоянное и точно совпавшее сечение."""

import json

import pytest
from kr_beam_labels import classify


@pytest.mark.parametrize(
    "label",
    [
        "400x600",
        "400х600(h)",
        "400Х600 (Н)",
        " 400 × 600 ( h ) ",
        "400*600",
        "400\u00a0х\u202f600 мм",
        "400ммх600мм(h)",
        "400х600 mm (h)",
        "Бм-1 400х600(h)",
        "Балка Б2.1: 400х600",
    ],
)
def test_exact(label):
    result = classify(label, 400, 600)
    assert result["code"] == "exact"
    assert result["ok"] is True
    assert result["evidence"]["label"] == label
    assert result["evidence"]["width"]["values"] == [400]
    assert result["evidence"]["height"]["values"] == [600]


def test_units_and_height_mark_are_reported():
    bare = classify("400х600", 400.0, 600)["evidence"]
    assert (bare["units"], bare["height_marked"]) == ("assumed_mm", False)
    full = classify("80х200(h) мм", 80, 200)
    assert full["ok"]
    assert full["evidence"]["units"] == "mm"
    assert full["evidence"]["height_marked"] is True


@pytest.mark.parametrize(
    ("label", "width", "height", "part", "kind", "bounds", "inside"),
    [
        ("200...400х600(h)", 300, 600, "width", "range", (200, 400), True),
        ("200…400х600(h)", 200, 600, "width", "range", (200, 400), True),
        ("400 – 200 х 600", 450, 600, "width", "range", (200, 400), False),
        ("200÷400х600", 300, 650, "width", "range", (200, 400), False),
        ("400х500..700(h)", 400, 600, "height", "range", (500, 700), True),
        ("400х500/700(h)", 400, 700, "height", "steps", (500, 700), True),
        ("400х500/700(h)", 400, 600, "height", "steps", (500, 700), False),
        ("400...400х600", 400, 600, "width", "range", (400, 400), True),
    ],
)
def test_variable_is_never_ok(label, width, height, part, kind, bounds, inside):
    result = classify(label, width, height)
    assert (result["code"], result["ok"]) == ("variable", False)
    span = result["evidence"][part]
    assert span["kind"] == kind
    assert (span["min"], span["max"]) == bounds
    assert result["evidence"]["inside"] is inside


@pytest.mark.parametrize(
    ("code", "label"),
    [
        ("unknown_units", "40х60"),
        ("unknown_units", "40х60 см"),
        ("unknown_units", "400х600 см"),
        ("unknown_units", "40смх60см"),
        ("unknown_units", "0,4х0,6 м"),
        ("unknown_units", "0.4х0.6"),
        ("unknown_units", '16"х24"'),
        ("implicit_section", "Б1"),
        ("implicit_section", "400"),
        ("implicit_section", "h=600"),
        ("implicit_section", "700х900х40"),
        ("implicit_section", "400(h)х600"),
        ("implicit_section", "1 200х600"),
        ("implicit_section", "Балка 1 200х600"),
        ("implicit_section", "200...400/500х600"),
        ("implicit_section", "400х600²"),
        ("implicit_section", "Б1 400х600(h) В25"),
        ("multiple_labels", "400х600; 300х500"),
        ("multiple_labels", "400х600\n400х600"),
        ("multiple_labels", "400х600(h)/300х500(h)"),
    ],
)
def test_refusals(code, label):
    result = classify(label, 400, 600)
    assert (result["code"], result["ok"]) == (code, False)


@pytest.mark.parametrize(
    ("width", "height", "mismatch"),
    [
        (600, 400, ["width", "height"]),
        (400, 601, ["height"]),
        (400.5, 600, ["width"]),
    ],
)
def test_conflict(width, height, mismatch):
    result = classify("400х600(h)", width, height)
    assert (result["code"], result["ok"]) == ("conflict", False)
    assert result["evidence"]["mismatch"] == mismatch


@pytest.mark.parametrize("label", [None, "", " \n", 400, ["400х600"]])
def test_bad_label(label):
    result = classify(label, 400, 600)
    assert (result["code"], result["ok"]) == ("invalid_data", False)
    assert result["evidence"] == {"fields": ["label"]}


@pytest.mark.parametrize(
    "value", [None, "400", True, 0, -400, float("nan"), float("inf"), 10**400]
)
def test_bad_size(value):
    assert classify("400х600", value, 600)["evidence"] == {"fields": ["width_mm"]}
    result = classify("400х600", 400, value)
    assert (result["code"], result["ok"]) == ("invalid_data", False)
    json.dumps(result, allow_nan=False)
