"""Узлы замечаний по стыкам. Все тела и виды синтетические."""

import json
from copy import deepcopy
from itertools import permutations

import pytest
from kr_contact_components import components


def issue(number, gid, *neighbors, group="g1", code="gap", view="v1"):
    return {
        "id": number,
        "group": group,
        "gid": gid,
        "neighbors": list(neighbors),
        "code": code,
        "view": view,
    }


def ids(items):
    return [node["ids"] for node in components(items)]


def test_full_node():
    items = [
        issue("n2", "B", "C", code="overlap", view="v2"),
        issue("n1", "A", "B"),
        issue("n3", "D", "B", view="v2"),
    ]
    assert components(items) == [
        {
            "group": "g1",
            "ids": ["n1", "n2", "n3"],
            "gids": ["A", "B", "C", "D"],
            "views": ["v1", "v2"],
            "hub": "B",
            "counts": {"gap": 2, "overlap": 1},
            "accepted": False,
        }
    ]


@pytest.mark.parametrize(
    "items",
    [
        [issue("n1", "A"), issue("n2", "A")],
        [issue("n1", "A", "B"), issue("n2", "B")],
        [issue("n1", "A", "X"), issue("n2", "B", "X")],
        [issue("n1", "A", "B"), issue("n2", "C", "D"), issue("n3", "B", "C")],
    ],
    ids=["same_body", "body_is_neighbor", "same_neighbor", "late_bridge"],
)
def test_joined(items):
    assert ids(items) == [[item["id"] for item in items]]


def test_view_and_code_do_not_join():
    assert ids([issue("n1", "A", "B"), issue("n2", "C", "D")]) == [["n1"], ["n2"]]


def test_groups_never_join():
    nodes = components(
        [issue("n1", "A", "B", group="g2"), issue("n2", "A", "B", group="g1")]
    )
    assert [(node["group"], node["ids"]) for node in nodes] == [
        ("g1", ["n2"]),
        ("g2", ["n1"]),
    ]


def test_repeated_edges_count_once():
    nodes = components([issue("n1", "A", "Z", "Z", "Z", "A"), issue("n2", "A", "Y")])
    assert nodes[0]["hub"] == "A"
    assert nodes[0]["gids"] == ["A", "Y", "Z"]
    assert nodes[0]["counts"] == {"gap": 2}


def test_hub_tie_is_lexicographic():
    assert components([issue("n1", "C", "B", "A")])[0]["hub"] == "A"
    assert (
        components([issue("n1", "A", "C", "B"), issue("n2", "D", "C", "B")])[0]["hub"]
        == "B"
    )


def test_no_neighbors_and_empty_input():
    node = components([issue("n1", "A")])[0]
    assert (node["gids"], node["hub"], node["accepted"]) == (["A"], "A", False)
    assert components([]) == []


def test_order_does_not_matter_and_input_kept():
    items = [
        issue("n1", "A", "B", code="overlap"),
        issue("n2", "C", "B", view="v2"),
        issue("n3", "E", "F"),
        issue("n4", "A", group="g0"),
    ]
    before = deepcopy(items)
    results = {json.dumps(components(list(order))) for order in permutations(items)}
    assert len(results) == 1
    assert items == before


def test_long_chain_and_wide_star():
    count = 20_000
    chain = [issue(f"c{i:05}", f"b{i:05}", f"b{i + 1:05}") for i in range(count)]
    star = [issue(f"s{i:05}", f"t{i:05}", "hub", group="g2") for i in range(count)]
    nodes = components(chain + star)
    assert [len(node["ids"]) for node in nodes] == [count, count]
    assert nodes[0]["hub"] == "b00001"
    assert nodes[1]["hub"] == "hub"


@pytest.mark.parametrize("field", ["id", "group", "gid", "code", "view"])
@pytest.mark.parametrize("value", [None, 1, "", " "])
def test_bad_text(field, value):
    with pytest.raises(ValueError, match=f"bad_{field}"):
        components([issue("n1", "A") | {field: value}])


@pytest.mark.parametrize("value", [None, "AB", {"A": 1}, [None], [""], [["A"]]])
def test_bad_neighbors(value):
    with pytest.raises(ValueError, match="bad_neighbors"):
        components([issue("n1", "A") | {"neighbors": value}])


@pytest.mark.parametrize("field", ["id", "group", "gid", "neighbors", "code", "view"])
def test_missing_field(field):
    item = issue("n1", "A")
    del item[field]
    with pytest.raises(ValueError, match=f"bad_{field}"):
        components([item])


@pytest.mark.parametrize("items", [None, "n1", 5, {"id": "n1"}, [None], ["n1"]])
def test_bad_container(items):
    with pytest.raises(ValueError, match="bad_item"):
        components(items)


def test_duplicate_id():
    with pytest.raises(ValueError, match="duplicate_id"):
        components([issue("n1", "A"), issue("n1", "B", group="g2")])
