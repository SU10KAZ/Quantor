import pytest
from kr_height_options import selection


def sample():
    return {
        "group": "g",
        "revision_id": "r",
        "masks_sha256": "a",
        "source_sha256": "b",
        "accepted": False,
        "checks": {
            "a": {"ok": True, "accepted": False, "to_mm": 1000},
            "b": {"ok": False},
        },
    }


def test_rejected_entries_cannot_change_height():
    assert selection(sample(), "g", "r", "a", "b") == {"a": 1000}


@pytest.mark.parametrize(
    "key", ["group", "revision_id", "source_sha256", "masks_sha256", "accepted"]
)
def test_other_group_or_document(key):
    with pytest.raises(ValueError, match="different_revision"):
        selection({**sample(), key: "wrong"}, "g", "r", "a", "b")


def test_empty_selection_refused():
    with pytest.raises(ValueError, match="no_candidates"):
        selection({**sample(), "checks": {}}, "g", "r", "a", "b")
