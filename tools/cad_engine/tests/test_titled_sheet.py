"""Лист с несколькими планами: тип вида — по заголовку, вид без заголовка — отказ."""

from dataclasses import dataclass, field

import cad_monolith.plan_masks as plans
import monolith_view_masks as masks
import pymupdf
import pytest
from cad_monolith import titled_views
from cad_monolith.edge_bridges import Twin
from cad_monolith.params import load_params
from cad_monolith.plan_masks import Layers
from cad_monolith.scale import ScaleInfo
from monolith_view_masks import Grid, SheetMasks, View, by_view_titles, process
from shapely import box

LEFT, RIGHT = [0.0, 0.0, 0.5, 1.0], [0.5, 0.0, 1.0, 1.0]


@dataclass
class Sheet:
    """Вместо разбора листа — заголовки видов и готовые слои, по вызовам."""

    kinds: dict[float, str | None]
    notes: dict[tuple[str, bool], list[str]] = field(default_factory=dict)
    calls: list[dict[str, object]] = field(default_factory=list)

    def view_kind(
        self, _page: pymupdf.Page, win: tuple[float, float, float, float]
    ) -> str | None:
        return self.kinds[win[0]]

    def extract(self, *args: object, **kwargs: object) -> Layers:
        kind, titled = str(args[6]), bool(kwargs.get("titled"))
        win = args[2]
        assert isinstance(win, tuple)
        self.calls.append(
            {"x0": win[0], "kind": kind, "titled": titled, "twin": kwargs.get("twin")}
        )
        result = Layers(source="vector_fill")
        result.notes = list(self.notes.get((kind, titled), []))
        shape = box(win[0] + 120, 120, win[0] + 180, 180)
        (result.vertical if kind == "vertical" else result.slab).append(shape)
        return result


def _view(roi: int, bounds: list[float], *, axes: bool = True) -> View:
    x = 1000 * bounds[0]
    grid: Grid = {
        "x_pt": {"1": x + 100, "2": x + 200, "3": x + 320},
        "y_pt": {"А": 400.0, "Б": 250.0},
        "rotation_deg": 0,
    }
    return {
        "roi": roi,
        "bounds_norm": bounds,
        "building_axes": {},
        "axes": grid if axes else None,
        "line_confirmed_marks": ["1", "2", "3", "А", "Б"],
        "mark_grid": {"loose_marks": []},
    }


def _run(
    monkeypatch: pytest.MonkeyPatch,
    sheet: Sheet,
    *views: View,
    kind: str,
    by_titles: bool = False,
) -> dict[str, object]:
    def scale(*_: object, **__: object) -> tuple[ScaleInfo, dict[str, object]]:
        found = ScaleInfo("confirmed", 70.55, "axis_grid", None, None)
        return found, {"confirmed": True}

    monkeypatch.setattr(titled_views, "view_kind", sheet.view_kind)
    monkeypatch.setattr(plans, "extract", sheet.extract)
    monkeypatch.setattr(masks, "_plan_scale", scale)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=1000, height=600)
        result, _, _ = process(
            pdf,
            page,
            load_params(None),
            list(views),
            [],
            kind,
            empty_sheet=False,
            by_titles=by_titles,
        )
    return result


def _skipped(result: dict[str, object]) -> object:
    diagnostics = result["diagnostics"]
    assert isinstance(diagnostics, dict)
    return diagnostics.get("view_skipped")


def test_view_without_a_title_is_refused_when_titles_name_the_kinds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sheet = Sheet({0.0: None, 500.0: "horizontal"})
    views = _view(1, LEFT), _view(2, RIGHT)
    result = _run(monkeypatch, sheet, *views, kind="vertical", by_titles=True)
    # Штамп называет вертикали, но заголовок второго вида точнее; первый не угадывается.
    assert [(c["x0"], c["kind"], c["titled"]) for c in sheet.calls] == [
        (500.0, "horizontal", True)
    ]
    assert _skipped(result) == {"1": "untitled_view"}


@pytest.mark.parametrize("second", [None, "horizontal"])
def test_first_pass_reads_a_sheet_with_one_title_by_the_stamp(
    monkeypatch: pytest.MonkeyPatch, second: str | None
) -> None:
    sheet = Sheet({0.0: None, 500.0: second})
    result = _run(monkeypatch, sheet, _view(1, LEFT), _view(2, RIGHT), kind="vertical")
    assert [(c["kind"], c["titled"]) for c in sheet.calls] == [("vertical", False)] * 2
    assert _skipped(result) is None


def test_two_titles_name_the_kinds_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    sheet = Sheet({0.0: "vertical", 500.0: "horizontal"})
    _run(monkeypatch, sheet, _view(1, LEFT), _view(2, RIGHT), kind="combined")
    assert [(c["kind"], c["titled"]) for c in sheet.calls] == [
        ("vertical", True),
        ("horizontal", True),
    ]


def test_second_pass_without_titles_is_a_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sheet = Sheet({0.0: None})
    with pytest.raises(ValueError, match="untitled_view"):
        _run(
            monkeypatch, sheet, _view(1, [0, 0, 1, 1]), kind="combined", by_titles=True
        )


def test_second_pass_is_taken_only_with_masks() -> None:
    def ready(*classes: str) -> SheetMasks:
        return {"elements": [{"class": name} for name in classes]}, None, {}

    def refuse() -> SheetMasks:
        raise ValueError("incomplete_layers:missing_slab")

    full = ready("slab", "review")
    assert by_view_titles(lambda: full) is full
    assert by_view_titles(lambda: ready("review")) is None
    assert by_view_titles(refuse) is None


def test_vertical_plan_of_the_sheet_helps_the_plate_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sheet = Sheet({0.0: "horizontal", 500.0: "vertical"})
    _run(monkeypatch, sheet, _view(1, LEFT), _view(2, RIGHT), kind="combined")
    first, second = (c["twin"] for c in sheet.calls)
    assert isinstance(first, Twin) and second is None
    assert first.window == (500.0, 0.0, 1000.0, 600.0)
    assert (first.dx, first.dy) == pytest.approx((-500.0, 0.0))


def test_plan_with_other_axis_steps_is_not_a_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sheet = Sheet({0.0: "horizontal", 500.0: "vertical"})
    other = _view(2, RIGHT)
    assert other["axes"] is not None
    other["axes"]["x_pt"] = {"1": 600.0, "2": 710.0, "3": 820.0}
    _run(monkeypatch, sheet, _view(1, LEFT), other, kind="combined")
    assert [c["twin"] for c in sheet.calls] == [None, None]
