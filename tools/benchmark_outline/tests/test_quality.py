import json
from pathlib import Path

import pytest

from benchmark_outline.cli import main
from benchmark_outline.quality import CHECKS, METRIC, Panel, quality_plan


def panel_file(tmp_path: Path) -> Path:
    path = tmp_path / "panel.json"
    cases = [
        {"id": k, "view": k, "source_sha256": "a" * 64, "project": "small" if k == "a" else "big"}
        for k in "abcd"
    ]
    path.write_text(json.dumps({"metric": METRIC, "scope": "manual", "cases": cases}))
    return path


def run_file(path: Path, version: str, *issues: tuple[str, str, str]) -> Path:
    run = Panel.load(path).template()
    rows = {k: dict.fromkeys(CHECKS, "pass") for k in "abcd"}
    for k, check, status in issues:
        rows[k][check] = status
    run.update(version=version, reviewer="engineer", snapshot_sha256="b" * 64, results=rows)
    target = path.parent / f"{version}.json"
    target.write_text(json.dumps(run))
    return target


def test_macro_and_pairs(tmp_path: Path) -> None:
    path = panel_file(tmp_path)
    a = run_file(path, "v1", ("a", "slabs", "no_model"))
    b = run_file(path, "v2", ("b", "stairs", "extra"))
    c = run_file(path, "v3")
    d = run_file(path, "v4", ("d", "axes", "critical"))
    out = tmp_path / "report"
    quality_plan(path, [a, b, c, d], out)
    first, second, third, last = json.loads((out / "quality.json").read_bytes())["runs"]
    assert first["passed"] == 3 and first["score"] == 50 and first["worst"] == 0
    assert second["score"] == pytest.approx(83.3333)
    assert second["delta_pp"] == pytest.approx(33.3333)
    assert second["trend"] == "MIXED" and second["regressed"] == ["b"]
    assert second["fixed"] == ["a"] and second["checks_regressed"] == [["b", "stairs"]]
    assert third["trend"] == "UP" and third["score"] == 100
    assert last["trend"] == "CRITICAL" and last["critical"] == ["d"]
    assert "MIXED" in (out / "quality.md").read_text(encoding="utf-8")


def test_incomplete_review_not_counted_as_failure_or_growth(tmp_path: Path) -> None:
    path = panel_file(tmp_path)
    a = run_file(path, "v1", ("a", "slabs", "unknown"))
    b = run_file(path, "v2")
    out = tmp_path / "out"
    quality_plan(path, [a, b], out)
    old, new = json.loads((out / "quality.json").read_bytes())["runs"]
    assert old["checked"] == 3 and old["unknown"] == ["a"]
    assert old["score"] is old["median"] is old["worst"] is None
    assert old["trend"] == "BLOCKED" and new["trend"] == "UNPAIRED"
    assert new["delta_pp"] is new["fixed"] is new["regressed"] is None


def test_partial_regression_and_decrease(tmp_path: Path) -> None:
    path = panel_file(tmp_path)
    a = run_file(path, "v1", ("a", "axes", "missing"))
    b = run_file(path, "v2", ("a", "axes", "missing"), ("a", "slabs", "wrong"))
    c = run_file(path, "v3", ("a", "axes", "missing"), ("b", "stairs", "extra"))
    quality_plan(path, [a, b, c], tmp_path / "out")
    _, mixed, down = json.loads((tmp_path / "out/quality.json").read_bytes())["runs"]
    assert mixed["trend"] == "MIXED" and mixed["regressed"] == []
    assert mixed["scores_by_check"]["slabs"] == 50
    assert down["trend"] == "DOWN" and down["delta_pp"] < 0
    summary = (tmp_path / "out/quality.md").read_text(encoding="utf-8")
    assert "a · Плиты и вырезы" in summary
    assert "v3 | Лестницы и спорные места | 83.3333 | 3 | 0 | 1 |" in summary


@pytest.mark.parametrize(
    "change", ["version", "missing", "invalid", "digest", "subset", "duplicate"]
)
def test_reject_incomparable(tmp_path: Path, change: str) -> None:
    path = panel_file(tmp_path)
    run = run_file(path, "v1")
    data = json.loads(run.read_bytes())
    if change == "missing":
        del data["results"]["d"]
    elif change == "invalid":
        data["results"]["a"]["axes"] = True
    elif change == "digest":
        data["snapshot_sha256"] = "x"
    elif change == "subset":
        path.write_text(path.read_text() + " ")
    run.write_text(json.dumps(data))
    if change == "duplicate":
        run.write_text('{"version":"v2",' + run.read_text()[1:])
    with pytest.raises(ValueError):
        quality_plan(path, [run, run] if change == "version" else [run], tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_cli_template_and_duplicate_view(tmp_path: Path) -> None:
    path = panel_file(tmp_path)
    out = tmp_path / "out"
    args = ["quality", "--set", str(path), "--out", str(out)]
    assert main(args) == 0
    html = (out / "review.html").read_text(encoding="utf-8")
    assert "__PANEL_JSON__" not in html and Panel.load(path).digest in html
    assert json.loads((out / "template.json").read_bytes())["results"]["a"]["slabs"] == "unknown"
    assert main(args) == 2
    data = json.loads(path.read_bytes())
    data["cases"][1]["view"] = "a"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Повтор вида"):
        Panel.load(path)


def test_synthetic_separate_scope(tmp_path: Path) -> None:
    path = panel_file(tmp_path)
    data = json.loads(path.read_bytes())
    data["scope"] = "synthetic"
    path.write_text(json.dumps(data))
    panel = Panel.load(path)
    assert panel.checks == ("decision",)
    with pytest.raises(ValueError):
        quality_plan(path, [run_file(path, "v1")], tmp_path / "out")


def test_offline_form_escapes_case_names(tmp_path: Path) -> None:
    path = panel_file(tmp_path)
    data = json.loads(path.read_bytes())
    data["cases"][0]["id"] = "</script><b>example"
    path.write_text(json.dumps(data))
    quality_plan(path, [], tmp_path / "out")
    html = (tmp_path / "out/review.html").read_text(encoding="utf-8")
    assert "</script><b>example" not in html
    assert r"\u003c/script>\u003cb>example" in html
