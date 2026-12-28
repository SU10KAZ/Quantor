import pytest
from kr_plan_level import heading


@pytest.mark.parametrize(
    ("title", "value"),
    [
        ("План на отм. + 12,300", 12300),
        ("План этажа на отм.−2.050", -2050),
        ("План этажа на отм. 0.000", 0),
        ("План этажа на отм.+1.200 - +1.500", None),
        ("План этажа на отм.+1.200 -", None),
        ("План 27 этажа 1:150", None),
        ("План этажа на отм. 1.500", None),
        ("План этажа на отм. +1.500 и 2.000", None),
    ],
)
def test_elevation(title, value):
    assert heading([title]) == value


def test_two_plans_cannot_be_attributed_by_a_title():
    assert heading(["План на отм. +1,000", "План на отм. +2,000"]) is None
