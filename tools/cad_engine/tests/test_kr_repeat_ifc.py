"""Повтор только в пределах исходной системы координат."""

import json
from types import SimpleNamespace

import kr_frame_order as order
import kr_recovery as recovery
import kr_repeat_ifc as repeat
import pytest


def _page(number):
    return {
        "page": number,
        "diagnostics": {
            "region_candidates": [
                {"roi": 1, "bounds_norm": [0, 0, 0.4, 1]},
                {"roi": 2, "bounds_norm": [0.6, 0, 1, 1]},
            ],
            "plan_views": {"views": [{"roi": 1}, {"roi": 2}]},
        },
        "elements": [{"id": "1-slab", "height": 10}, {"id": "2-slab", "height": 12}],
    }


def _doc(*pages):
    return json.dumps({"source": {"pdf_sha256": "b" * 64}, "pages": pages}).encode()


def _views(data):
    return {
        f"{p['page']}.{v['roi']}": (
            f"{p['page']}.{v['roi']}",
            {"1": [1, 0, 1], "2": [1, 0, 5], "A": [0, 1, 1], "B": [0, 1, 10]},
        )
        for p in data["pages"]
        for v in p["diagnostics"]["plan_views"]["views"]
    }


def test_new_labels_and_geometry_survive(monkeypatch):
    monkeypatch.setattr(order, "_views", _views)
    new = _page(1)
    new["diagnostics"]["region_candidates"][0]["roi"] = 2
    new["diagnostics"]["region_candidates"][1]["roi"] = 1
    new["elements"][1]["height"] = 30
    raw, log = order.restore_order(_doc(_page(1), _page(2)), _doc(_page(2), new))
    page = json.loads(raw)["pages"][0]
    assert page["page"] == 1
    assert page["elements"][0] == {"id": "2-slab", "height": 30}
    assert page["diagnostics"]["plan_views"]["views"][0]["roi"] == 2
    assert log["views"]["1.2"]["previous"] == "1.1"
    assert log["accepted"] is False


def test_block_axis_change(monkeypatch):
    def moved(d):
        views = _views(d)
        views["1.1"][1]["1"][2] = d["pages"][0]["offset"]
        return views

    monkeypatch.setattr(order, "_views", moved)
    with pytest.raises(ValueError, match="axis_changed"):
        order.restore_order(
            _doc(dict(_page(1), offset=1)), _doc(dict(_page(1), offset=2))
        )


def test_ambiguous_frames_and_foreign_source():
    old = _doc(_page(1))
    with pytest.raises(ValueError, match="different_pdf"):
        order.restore_order(old, old.replace(b"b" * 64, b"a" * 64))
    new = _page(1)
    regions = new["diagnostics"]["region_candidates"]
    regions[0]["bounds_norm"] = regions[1]["bounds_norm"]
    with pytest.raises(ValueError, match="ambiguous_frame"):
        order.restore_order(old, _doc(new))
    with pytest.raises(ValueError, match="pages_changed"):
        order.restore_order(old, _doc(_page(2)))


def test_simultaneous_replacement():
    assert repeat._replace({"a": ["b", "a.1"], "b": "a"}, {"a": "b", "b": "a"}) == {
        "b": ["a", "a.1"],
        "a": "b",
    }
    with pytest.raises(ValueError, match="collision"):
        repeat._replace({"a": 1, "b": 2}, {"a": "b"})


def test_protect_prior_export(tmp_path):
    with pytest.raises(FileExistsError):
        repeat.publish(tmp_path, tmp_path, tmp_path)


def test_recovery_orders_sheets_as_assembly(monkeypatch):
    def page(number):
        plans = SimpleNamespace(views=[SimpleNamespace(roi=None)])
        return SimpleNamespace(
            page=number, diagnostics=SimpleNamespace(plan_views=plans)
        )

    model = SimpleNamespace(
        reference="1",
        views=[
            SimpleNamespace(
                view=str(i), frame="volume", common_axes=(0, 0), residual_mm=0
            )
            for i in [1, 2]
        ],
    )
    seat = SimpleNamespace(common=(0, 0), residual=0)
    monkeypatch.setattr(recovery.axes, "sheet_view", lambda p, plan, k: k)
    monkeypatch.setattr(
        recovery.building,
        "_seat",
        lambda views, grid: ({k: (seat, "volume", None) for k in views}, {}, views[0]),
    )
    views, _ = recovery._position(model, SimpleNamespace(pages=[page(2), page(1)]))
    assert list(views) == ["1", "2"]
