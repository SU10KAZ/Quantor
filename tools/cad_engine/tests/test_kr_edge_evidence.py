import pytest
from kr_edge_evidence import coverage, strokes
from shapely import LineString


def test_count_overlapping_segments_once_and_ignore_crossings():
    parts = [[[[0, 0], [10, 0], [10, 10], [0, 10]], [[1, 1], [1, 2], [2, 2], [2, 1]]]]
    lines = list(
        strokes(
            [
                {
                    "type": "s",
                    "items": [
                        ("l", (0, 0), (7, 0)),
                        ("l", (10, 0), (3, 0)),
                        ("l", (6, -4), (6, 3)),
                        ("re", (1, 1, 2, 2)),
                    ],
                }
            ]
        )
    )
    result = coverage(parts, lines)
    shell, hole = result["rings"]
    assert shell["length_pt"] == 40
    assert shell["supported_pt"] == 10
    assert hole["supported_pt"] == 4
    assert not result["accepted"]


def test_no_extension_of_nearby_lines():
    parts = [[[[0, 0], [10, 0], [10, 10], [0, 10]]]]
    assert (
        coverage(parts, [LineString([(0, 0.2), (10, 0.2)])])["rings"][0]["supported_pt"]
        == 0
    )
    with pytest.raises(ValueError):
        coverage([], [])
