from __future__ import annotations

import pymupdf
import pytest
from monolith_axis_spans import axis_spans, shared_axis_lines
from monolith_view_masks import Grid, _check_protected_scales


def test_protected_scale_requires_original_grid_and_controls() -> None:
    scale: dict[str, object] = {
        "status": "confirmed",
        "engine_status": "dimension_checks_passed",
        "mm_per_pt": 35.2,
        "source": "axis_grid",
        "dimensions": [{"value": 5000}],
    }
    saved = {"1.2": scale}
    _check_protected_scales({"1.2": {**scale, "tick_check": {}}}, saved)
    for changed in (
        {"1.1": scale},
        {"1.2": {**scale, "dimensions": [{"value": 4999}]}},
        {"1.2": {**scale, "mm_per_pt": 35.21}},
        {"1.2": {**scale, "status": "unconfirmed"}},
    ):
        with pytest.raises(ValueError, match="different_protected_scale"):
            _check_protected_scales(dict(changed), saved)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "defect", ["", "one_end", "broken", "conflict", "foreign", "double_pen"]
)
def test_common_grid_spans(rotation: int, defect: str) -> None:
    grids: dict[str, Grid] = {
        key: {"x_pt": {f"1/{key}": pos}, "y_pt": {}, "rotation_deg": 0}
        for key, pos in (("4", 50.0), ("6", 240.0))
    }
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=320, height=440)
        for x, label in [(50, "1/4"), (100, "1"), (170, "2"), (240, "1/6")]:
            for y in (20, 420):
                if label == "1" and y == 420 and defect == "one_end":
                    continue
                cx = x + (
                    4 if label == "1" and y == 420 and defect == "conflict" else 0
                )
                page.draw_circle((cx, y), 10)
                w = pymupdf.get_text_length(label, fontsize=8)
                page.insert_text((cx - w / 2, y + 3), label, fontsize=8)
            for y in range(30, 400, 25):
                if label == "1" and y == 230 and defect == "broken":
                    continue
                page.draw_line((x, y), (x, y + 12), width=0.25)
                if label == "1" and defect == "double_pen":
                    page.draw_line((x, y), (x, y + 12), width=0.5)
        page.set_rotation(rotation)
        win = (0.0, 0.0, 320.0, 405.0 if defect == "foreign" else 440.0)
        lines = axis_spans(page, 3, win, grids)
        plain = {line["label"]: line for line in lines if "/" not in str(line["label"])}
        if defect:
            assert not plain
            assert shared_axis_lines(page, lines) is None
        else:
            assert set(plain) == {"1", "2"}
            assert all(line["paired"] and line["roi"] == 3 for line in lines)
            shared = shared_axis_lines(page, lines)
            assert shared is not None
            # Координаты листа до поворота; оси корпусов сюда не входят.
            assert shared[0] == pytest.approx([100, 170], abs=0.01)
            assert shared[1] == []
            assert shared_axis_lines(page, [plain["1"]]) is None
            start = pymupdf.Point(100, 20) * page.rotation_matrix
            assert plain["1"]["start"] == pytest.approx(
                (start.x / page.rect.width, start.y / page.rect.height)
            )
            assert axis_spans(page, 3, win, grids, ((280, 310, 340, 450),)) == lines
            blocked = axis_spans(page, 3, win, grids, ((95, 190, 105, 230),))
            assert {s["label"] for s in blocked} == {"1/4", "1/6"}
        assert axis_spans(page, 3, win, {"4": grids["4"]}) == []
