from kr_section_windows import cut_for, local_geometry, window


def test_cuts():
    d = {
        "titles": [("A", 20, 10), ("B", 60, 10)],
        "rows": [
            {"marks": {"a": 10, "b": 30}, "y": 45},
            {"marks": {"a": 50, "b": 70}, "y": 60},
        ],
    }
    assert window(d, 0, 80, 80) == ("A", (0, 10, 40, 45))
    assert window(d, 1, 80, 80) == ("B", (40, 10, 80, 60))
    d["titles"].append(("C", 15, 10))
    assert window(d, 0, 80, 80) is None
    assert cut_for(None, None, {"unique": False}, "C") is None
    assert local_geometry(
        (0, 10, 40, 45), [(1, 12, 22), (1, 41, 20)], [(10, 11, 45, 11)]
    ) == ([(1, 12, 22)], [])
