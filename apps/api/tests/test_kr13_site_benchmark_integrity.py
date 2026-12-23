"""КР13-24: совпадение рёбер в мм ещё не доказывает валидность."""

import json

import pytest
from pydantic import ValidationError

from app.cad_worker.site_benchmark_score import Ring, Snapshot, Truth, ratio, score
from tests.test_site_benchmark_score import _run, _truth


def _remote(height: float) -> Ring:
    x = 5_000_000.0
    return [(x, x), (x + 3, x), (x + 3, x + height), (x, x + height)]


def test_remote_json_net_area() -> None:
    truth = _truth()
    truth.levels[0].slabs_m = [[_remote(0.021)]]
    run = _run(truth)
    run.levels[0].slabs_m = [[_remote(0.0214)]]
    result = score(
        Truth.model_validate_json(truth.model_dump_json()),
        Snapshot.model_validate_json(run.model_dump_json()),
    )
    net = result["net_area"]
    assert isinstance(net, list)
    assert net[0]["abs_relative_error"] == pytest.approx(0.0004 / 0.021, abs=1e-7)
    assert result["false_accepts"] == 1
    assert result["minutes_per_accepted"] is None
    assert result["proven_volume_m3"] == ratio(2.8, 5.6)
    json.dumps(result, allow_nan=False)


def test_thin_border_after_hole_subtraction() -> None:
    def square(inset: float) -> Ring:
        end = 1e9 - inset
        return [(inset, inset), (end, inset), (end, end), (inset, end)]

    truth = _truth()
    truth.levels[0].slabs_m = [[square(0), square(1e-7)]]
    run = _run(truth)
    run.levels[0].slabs_m = [[square(0), square(1.1e-7)]]
    result = score(truth, run)
    assert result["residual_counts"] == {"net_area": 1}
    assert result["false_accepts"] == 1
    assert score(truth, _run(truth))["minutes_per_accepted"] == 3


@pytest.mark.parametrize("kind", ["volume", "scale", "ratio", "area"])
def test_no_nonfinite_metrics(kind: str) -> None:
    truth = _truth()
    run = _run(truth)
    if kind == "volume":
        for row in truth.levels:
            row.volume_m3 = 1e308
    elif kind == "scale":
        truth.scales_mm_per_pt = {"k": 1e-308}
        run.scales_mm_per_pt = {"k": 1e308}
    elif kind == "area":
        ring: Ring = [(0, 0), (1e154, 0), (1e154, 1e154), (0, 1e154)]
        truth.levels[0].slabs_m = [[ring], [ring]]
    with pytest.raises(ValueError, match="numeric_range"):
        if kind == "ratio":
            ratio(1e308, 1e-308)
        else:
            score(truth, run)


@pytest.mark.parametrize("field", ["floor", "accepted", "point"])
def test_revalidate_instances(field: str) -> None:
    truth = _truth()
    run = _run(truth)
    if field == "floor":
        truth.levels[0].floor = False
    elif field == "accepted":
        run.levels[0] = run.levels[0].model_copy(update={"accepted": "yes"})
    else:
        parts = run.levels[0].slabs_m
        assert parts
        parts[0][0][0] = (False, 0)
    with pytest.raises(ValidationError):
        score(truth, run)


def _hole(x: float) -> Ring:
    return [(x, 1), (1, 1), (1, 2), (x, 2)]


@pytest.mark.parametrize("x", [-0.0003, 0.0, 1e-14])
def test_before_rounding(x: float) -> None:
    truth = _truth()
    slabs = truth.levels[0].slabs_m
    assert slabs
    slabs[0][1] = _hole(0.0003)
    run = _run(truth)
    observed = run.levels[0].slabs_m
    assert observed
    observed[0][1] = _hole(x)
    if x > 0:
        for ring in observed[0]:
            ring.reverse()
            ring.append(ring.pop(0))
            ring.append(ring[0])
        assert score(truth, run)["minutes_per_accepted"] == 3
        assert Truth.model_validate_json(truth.model_dump_json()) == truth
        assert Snapshot.model_validate(json.loads(run.model_dump_json())) == run
        return
    result = score(truth, run, 0.5)
    assert result["accepted"] == result["geometry_and_z"] == ratio(1, 2)
    assert result["false_accepts"] == 1
    assert result["proven_volume_m3"] == ratio(2.8, 5.6)
    assert result["minutes_per_accepted"] is None
    assert "ring_intersection" in str(result["residuals"])
    metrics = result["metrics"]
    assert isinstance(metrics, dict)
    assert metrics["holes"] == {"matched": 1, "missed": 1, "extra": 1, "unknown": 0}
    slabs[0][1] = _hole(x)
    with pytest.raises(ValueError, match="ring_intersection"):
        score(truth, run)


@pytest.mark.parametrize(
    ("rings", "reason"),
    [
        ([[(0, 0), (3, 3), (3, 0), (0, 2)]], "self_intersection"),
        ([[(0, 0), (1, 0)]], "too_few_vertices"),
        ([[(0, 0), (1, 0), (2, 0)]], "degenerate_ring"),
        ([[(0, 0), (1, 0), (1, 1), (0, 0), (0, 0)]], "duplicate_vertex"),
        ([_hole(0), [(2, 1), (3, 1), (3, 2)]], "hole_outside_outer"),
        ([[(0, 0), (0.0001, 0), (0, 0.0001)]], "degenerate_mm"),
        ([_hole(0)] * 1001, "too_complex"),
        ([_hole(0) * 25_001], "too_complex"),
    ],
)
def test_invalid_vertical(rings: list[Ring], reason: str) -> None:
    truth = _truth()
    run = _run(truth)
    run.levels[0].verticals_m = [rings]
    result = score(truth, run)
    assert reason in str(result["residual_counts"])
    assert result["false_accepts"] == 1
    assert result["minutes_per_accepted"] is None
    truth.levels[0].verticals_m = [rings]
    with pytest.raises(ValidationError, match=reason):
        Truth.model_validate(truth.model_dump())


def test_invalid_vertical_identical_mm_and_duplicate() -> None:
    truth = _truth()
    truth.levels[0].verticals_m = [[_hole(0), [(0.0003, 1.1), (0.4, 1.1), (0.4, 1.4)]]]
    run = _run(truth)
    parts = run.levels[0].verticals_m
    assert parts
    parts[0][1][0] = (0, 1.1)
    result = score(truth, run)
    assert result["accepted"] == ratio(1, 2)
    assert result["proven_volume_m3"] == ratio(2.8, 5.6)
    assert result["false_accepts"] == 1
    run.levels.append(run.levels[0])
    duplicate = score(truth, run)
    assert duplicate["false_accepts"] == 2
    assert "invalid_verticals:ring_intersection" in str(duplicate["residual_counts"])


@pytest.mark.parametrize("nested", [False, True])
def test_conflicting_holes(nested: bool) -> None:
    truth = _truth()
    slabs = truth.levels[0].slabs_m
    assert slabs
    x = 1.9 if nested else 2.1
    slabs[0].append([(1.1, 1.1), (x, 1.1), (1.1, 1.9)])
    result = score(_truth(), _run(truth))
    reason = "hole_inside_hole" if nested else "ring_intersection"
    assert reason in str(result["residuals"])
    with pytest.raises(ValidationError, match=reason):
        Truth.model_validate_json(truth.model_dump_json())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("floor", False),
        ("top_mm", 0.0),
        ("thickness_mm", "200"),
        ("link", [True, 2800]),
        ("sources", [b"section:0"]),
        ("view", b"1.1"),
        ("slabs_m", [[[[False, 0], [1, 0], [0, 1]]]]),
        ("verticals_m", [[[["0", 0], [1, 0], [0, 1]]]]),
    ],
)
def test_level_types(field: str, value: object) -> None:
    truth = _truth()
    for model in (truth, _run(truth)):
        data = model.model_dump()
        data["levels"][0][field] = value
        with pytest.raises(ValidationError):
            model.model_validate(data)


def test_flags_keys_and_numbers() -> None:
    truth = _truth()
    run = _run(truth)
    value: object
    for model, field, value in (
        (run, "accepted", "yes"),
        (run, "residual_mm", "5"),
        (truth, "link_checked", 1),
        (truth, "volume_m3", True),
    ):
        data = model.model_dump()
        data["levels"][0][field] = value
        with pytest.raises(ValidationError):
            model.model_validate(data)
    for model, field, value in (
        (truth, "blind", 0),
        (truth, "scales_mm_per_pt", {"a": "35"}),
        (run, "manual_minutes", True),
        (run, "no_model", [["B", False]]),
        (run, "inputs", b"a" * 64),
    ):
        with pytest.raises(ValidationError):
            model.model_validate({**model.model_dump(), field: value})
