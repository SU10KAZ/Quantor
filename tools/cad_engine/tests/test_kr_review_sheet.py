import pytest
from kr_review_sheet import outline


def test_mask():
    e = {
        "id": "v2",
        "polygons_pt": [
            [[(0, 0), (2, 0), (2, 2), (0, 2)], [(0.5, 0.5), (1, 0.5), (1, 1)]]
        ],
    }
    p = {"page": 1, "elements": [e]}
    rot = (0, 1, -1, 0, 20, 0)

    def get(tag="1.2:v2:1", size=(20, 15)):
        return outline(tag, p, rot, size)

    assert get()["bounds"] == [18, 0, 20, 2]
    assert len(get()["rings"]) == 2
    assert get("1:v2:0") is None
    with pytest.raises(ValueError):
        get("2:v2:1")
    with pytest.raises(ValueError):
        get(size=(10, 15))
    p["elements"].append(e)
    assert get() is None
