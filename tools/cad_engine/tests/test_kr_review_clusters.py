from copy import deepcopy
from itertools import permutations

import pytest
from kr_review_clusters import LINKED, SAME_ELEMENT, SINGLE, clusters


def row(i, gid="", **extra):
    return {
        "id": i,
        "group": "frame",
        "gid": gid,
        "view": "1",
        "type": "clearance",
        "tag": "t",
        "key": "plan",
        "sha": "a",
        "masks": "m",
        **extra,
    }


def fact(*related):
    return {"reason": "gap", "note": "", "accepted": False, "related": list(related)}


def ids(rows, facts):
    return [c["ids"] for c in clusters(rows, facts)]


def test_same_element_and_single():
    rows = [row("c", "slab"), row("b", "wall", side="top"), row("a", "wall")]
    assert clusters(rows, {}) == [
        {"ids": ["a", "b"], "accepted": False, "reason": SAME_ELEMENT},
        {"ids": ["c"], "accepted": False, "reason": SINGLE},
    ]
    assert clusters([], {}) == []


@pytest.mark.parametrize(
    "facts",
    [
        {"a": fact("slab")},
        {"b": fact("wall")},
        {"a": fact("slab", "slab", "wall"), "b": fact("wall")},
    ],
)
def test_direct_link_in_either_direction(facts):
    assert clusters([row("a", "wall"), row("b", "slab")], facts) == [
        {"ids": ["a", "b"], "accepted": False, "reason": LINKED}
    ]


@pytest.mark.parametrize("field", ["group", "sha", "masks", "revision"])
def test_other_group_or_version_is_never_joined(field):
    other = {field: "other"}
    assert ids([row("a", "wall"), row("b", "wall", **other)], {}) == [["a"], ["b"]]
    rows = [row("a", "wall"), row("b", "slab", **other)]
    assert ids(rows, {"a": fact("slab")}) == [["a"], ["b"]]


@pytest.mark.parametrize("gid", ["", " ", None])
def test_empty_gid_is_not_evidence(gid):
    rows = [row("a", gid), row("b", gid), row("c", "slab")]
    facts = {"a": fact("slab"), "b": fact("", " "), "c": fact("", " ")}
    assert ids(rows, facts) == [["a"], ["b"], ["c"]]


def test_shared_support_without_open_card_is_indirect():
    rows = [row("a", "w1"), row("b", "w2")]
    facts = {"a": fact("slab"), "b": fact("slab"), "closed": fact("w1")}
    assert ids(rows, facts) == [["a"], ["b"]]


def test_wide_slab_and_chain_do_not_merge():
    rows = [row("a", "w1"), row("b", "w2"), row("s", "slab"), row("t", "slab")]
    assert ids(rows, {"a": fact("slab"), "b": fact("slab")}) == [
        ["a"],
        ["b"],
        ["s", "t"],
    ]
    chain = [row("a", "w1"), row("b", "w2"), row("c", "w3")]
    assert ids(chain, {"a": fact("w2"), "b": fact("w3")}) == [["a"], ["b"], ["c"]]


def test_mutually_linked_elements_form_one_node():
    rows = [row("a", "w1"), row("b", "w2"), row("c", "w3")]
    assert ids(rows, {"a": fact("w2", "w3"), "b": fact("w3")}) == [["a", "b", "c"]]


def test_unrelated_card_of_element_is_not_pulled_to_support():
    rows = [row("a", "wall"), row("b", "wall", side="top"), row("s", "slab")]
    assert ids(rows, {"a": fact("slab")}) == [["a", "b"], ["s"]]
    assert ids(rows, {"a": fact("slab"), "b": fact("slab")}) == [["a", "b", "s"]]


def test_natural_order_keeps_every_card_and_inputs():
    rows = [
        row("z", "w1", view="2"),
        row("a", "w1", view="10"),
        row("m", "w2", view="10"),
        row("k", "w3", view="вид 1"),
        row("y", "w4", group="annex", view="9"),
    ]
    facts = {"a": fact("missing"), "m": fact("w2")}
    saved = deepcopy((rows, facts))
    expected = [["y"], ["z", "a"], ["m"], ["k"]]
    for order in permutations(rows):
        assert ids(list(order), facts) == expected
    assert (rows, facts) == saved


def test_invalid_input_is_rejected():
    with pytest.raises(ValueError, match="duplicate_id"):
        clusters([row("a", "w1"), row("a", "w2")], {})
    with pytest.raises(ValueError, match="accepted_fact"):
        clusters([row("a", "w1")], {"a": {**fact(), "accepted": True}})
    with pytest.raises(ValueError, match="invalid_related"):
        clusters([row("a", "w1")], {"a": {**fact(), "related": "w1"}})
