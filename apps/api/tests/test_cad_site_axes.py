"""Проверка цикла не даёт разрешения на перенос между сетками."""

from uuid import uuid4

from app.services import cad_mask_site, cad_site_auto, cad_site_axes
from tests.test_cad_site_auto import _SNAPSHOT, _doc, _plan


def _axes(grid: str, deltas: list[int]) -> cad_mask_site._Axes:
    return (
        {(grid, str(i)): i * 1000 + d for i, d in enumerate(deltas)},
        {(grid, str(i)): i * 1000 for i in range(3)},
    )


def test_control_axis_and_incompatible_spans() -> None:
    ref = _axes("7", [0] * 5)
    a = _axes("7", [20, 20, 0, 0, -20])
    b = _axes("7", [-20, -20, 0, 20, 0])
    assert cad_mask_site._align(a, ref) == cad_mask_site._align(b, ref) == (0, 0, 20)
    network = cad_site_axes.audit(
        "7", {"r": ref, "a": a, "b": b}, dict.fromkeys(["r", "a", "b"], (0, 0))
    )
    edge = network.edges[-1]
    assert edge.via_reference_mm == (0.0, 0.0)
    assert edge.directions["x"].residuals_mm["4"] == 20
    assert "несовместимые пролёты" in edge.issues[0]
    assert edge.closure_mm == (0.0, 0.0)
    assert network.edges[0].directions["x"].control_mm == -30


def test_span_vetoes_direct_and_indirect_alignment_on_either_axis() -> None:
    ref = _axes("7", [0] * 4)
    bad = _axes("7", [0, -20, 20, 0])
    for name, base, shifted in (("x", ref, bad), ("y", ref[::-1], bad[::-1])):
        assert cad_site_axes.candidate_anchor("7", shifted, base)
        graph = cad_site_axes.audit(
            "7", {"r": base, "bad": shifted, "p": shifted}, {"r": (0, 0), "bad": (0, 0)}
        )
        assert graph.edges[0].issues == [f"{name}: разность шагов осей превышает допуск"]
        assert not graph.allows("r", "bad") and not graph.complete(3)
        assert not graph.alternatives_mm


def test_cycle_can_fail_even_when_all_three_edges_fit() -> None:
    ref = _axes("7", [0] * 11)
    a = _axes("7", [20] * 3 + [0] * 4)
    b = _axes("7", [-20] * 3 + [0] * 8)
    for i in range(3, 7):
        del b[0]["7", str(i)]
    assert cad_mask_site._align(a, b) == (-40, 0, 0)
    assert cad_mask_site._align(a, ref) == cad_mask_site._align(b, ref) == (0, 0, 20)
    network = cad_site_axes.audit(
        "7", {"r": ref, "a": a, "b": b}, dict.fromkeys(["r", "a", "b"], (0, 0))
    )
    edge = network.edges[-1]
    assert edge.closure_mm == (-40.0, 0.0)
    assert edge.issues == ["Не замкнут цикл через опору"]


def test_no_cross_grid_correspondence_or_guess_by_span() -> None:
    a, b = _axes("7", [0] * 3), _axes("8", [0] * 3)
    graph = cad_site_axes.audit("7", {"r": a, "b": b}, {"r": (0, 0)})
    assert not graph.edges and graph.isolated == ["b"]


def test_indirect_alignment_compares_two_paths_without_promoting_isolated_view() -> None:
    ref = _axes("7", [0] * 3)
    left = _axes("7", [10] * 6)
    right = _axes("7", [-20] * 3 + [20] * 3)
    part = _axes("7", [50] * 6)
    for i in range(3):
        del part[0]["7", str(i)]
    offsets = {"r": (0.0, 0.0), "l": (-10.0, 0.0), "b": (20.0, 0.0)}
    for axes in (
        {"r": ref, "l": left, "p": part, "b": right},
        {"p": part, "r": ref, "l": left, "b": right},
    ):
        graph = cad_site_axes.audit("7", axes, offsets)
        assert graph.alternatives_mm == {"p": {"l": (-50, 0), "b": (-10, 0)}}
        assert graph.conflicting_alternatives == graph.isolated == ["p"]
        assert "p" not in offsets


def test_disconnected_view_remains_excluded_and_roof_blocks_link() -> None:
    doc = _doc()
    extra = _plan(5, "тех.", ["+17.000"], "+17.000")
    extra.sheet.title = "План покрытия на отм. +17,000"
    doc.pages.append(extra)
    region = doc.pages[0].diagnostics.region_candidates[0]
    assert region.axes
    region.axes.x_pt["1"] += 1
    region.building_axes["7"] = region.axes
    draft = cad_site_auto.build(doc, uuid4(), uuid4(), "b" * 64, snapshot=_SNAPSHOT)
    graph = draft.passport.axis_networks["7"]
    assert graph.isolated == ["3.1"] and graph.edges[0].issues
    assert draft.excluded[3] == "Не согласованы общие оси"
    assert draft.passport.blocked_links == {"7:5": [5]}
    assert draft.scenes["7"].levels[1].vertical_top_mm is None
